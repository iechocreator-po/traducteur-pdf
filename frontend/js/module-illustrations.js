/**
 * Onglet « Illustrations » (épopée E16, flag `illustration_recit`), pour un document TRADUIT choisi en haut.
 *
 *  1. Chapitres cochés → POST /illustration : job en file qui extrait les scènes.
 *  2. UN style par document (préréglage + précisions), les apparences récurrentes et un tirage, enregistrés dans la fiche :
 *     toutes les scènes les reçoivent. C'est ce qui rend les images cohérentes.
 *  3. Images : générées par un moteur (scène par scène ou toutes à la suite), ou importées ; une par scène.
 *  4. Midjourney reste manuel : « Copier le prompt » ou « Exporter » (.md). Rien ne lui est envoyé.
 */
(function () {
  const SUIVI_MS = 2000;
  const STATUTS_FINIS = new Set(["termine", "erreur", "annule", "en_pause"]);
  const CLE_DOC = "illustrationDocument";
  const CLE_OPTIONS = "illustrationOptions";   // ratio, références, version : mémorisés pour ce navigateur
  let fiche = { style: "", style_id: "", graine: null, personnages: [], lieux: [] };   // fiche visuelle du document
  let ficheChargee = false;            // jamais enregistrer par-dessus une fiche qu'on n'a pas pu lire
  let styles = [];                     // préréglages du backend
  let styleDefaut = "";
  let lot = false;                     // génération à la suite en cours : style verrouillé
  let arretDemande = false;
  let doc = null;
  let chapitres = [];
  let coches = new Set();
  let suivi = null;
  let etat = null;
  let moteurs = [];                    // [{id, nom, local, disponible, raison}] : état réel, relu à l'ouverture

  const statut = (t) => { $("illu-statut").textContent = t || ""; };
  const actif = () => featureFlags.illustration_recit === true;

  function arreterSuivi() { if (suivi) { clearInterval(suivi); suivi = null; } }

  function options() {
    const urls = (id) => $(id).value.split(/\s+/).filter(Boolean);
    // Le style vient de la fiche du document (enregistrée) : pas de second champ qui la contredirait.
    return {
      style: "",
      ratio: $("illu-ratio").value,
      sref: urls("illu-sref"),
      cref: urls("illu-cref"),
      version: $("illu-version").value.trim(),
    };
  }

  function memoriserOptions() {
    const o = options();
    localStorage.setItem(CLE_OPTIONS, JSON.stringify({ ratio: o.ratio, version: o.version, sref: $("illu-sref").value, cref: $("illu-cref").value }));
  }

  function restaurerOptions() {
    try {
      const o = JSON.parse(localStorage.getItem(CLE_OPTIONS) || "{}");
      if (o.ratio) $("illu-ratio").value = o.ratio;
      $("illu-sref").value = o.sref || "";
      $("illu-cref").value = o.cref || "";
      $("illu-version").value = o.version || "";
    } catch { /* préférences illisibles : valeurs par défaut */ }
  }

  function majBouton() {
    $("illu-extraire").disabled = !doc || coches.size === 0 || (suivi !== null);
    $("illu-extraire").textContent = suivi ? "Extraction en cours…" : "Extraire les scènes";
  }

  function rendreChapitres() {
    const zone = $("illu-chapitres");
    zone.textContent = "";
    const faits = new Map((etat ? etat.chapitres : []).map((c) => [c.index, c]));
    for (const c of chapitres) {
      const l = document.createElement("label");
      l.className = "ia-choix-puce";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = coches.has(c.index);
      cb.addEventListener("change", () => { cb.checked ? coches.add(c.index) : coches.delete(c.index); majBouton(); });
      const fait = faits.get(c.index);
      const marque = !fait ? "" : fait.analyse ? ` · ${fait.scenes.length} scène(s)` : fait.etape === "erreur" ? " · ⚠ échec" : "";
      l.append(cb, document.createTextNode(` ${c.titre}${marque}`));
      zone.append(l);
    }
  }

  async function copier(texte, bouton) {
    const avant = bouton.textContent;
    try {
      await navigator.clipboard.writeText(texte);
      bouton.textContent = "✓ Copié";
    } catch {
      bouton.textContent = "Sélectionne et copie à la main";
    }
    setTimeout(() => { bouton.textContent = avant; }, 1500);
  }

  async function rendreScenes() {
    const zone = $("illu-scenes");
    const avec = etat ? etat.chapitres.filter((c) => c.scenes.length > 0) : [];
    $("illu-options").hidden = avec.length === 0;
    zone.textContent = "";
    majLot();
    if (avec.length === 0) return;
    const courant = doc;
    let prompts = [];
    try {
      prompts = (await apiPost("/illustration/prompts", { chemin_md: doc.chemin_sortie, options: options() })).prompts;
    } catch (e) {
      statut(`⚠ ${e.message}`);
      return;
    }
    if (courant !== doc) return;
    const parId = new Map(prompts.map((p) => [p.id, p.prompt]));
    let images = {};
    try { images = (await apiGet(`/illustration/images?chemin_md=${encodeURIComponent(doc.chemin_sortie)}`)).images; } catch { /* sans vignettes */ }
    if (courant !== doc) return;
    for (const c of avec) {
      const t = document.createElement("p");
      t.className = "illu-chap-titre";
      t.textContent = `Chapitre ${c.index} — ${c.titre}`;
      zone.append(t);
      for (const s of c.scenes) {
        const carte = document.createElement("div");
        carte.className = "illu-scene";
        carte.dataset.scene = s.id;
        const titre = document.createElement("div");
        titre.className = "illu-scene-titre";
        titre.textContent = `${s.id} · ${s.titre}`;
        const reperes = document.createElement("div");
        reperes.className = "illu-scene-reperes";
        reperes.textContent = [s.lieu, s.personnages.join(", "), s.ambiance].filter(Boolean).join(" · ");
        const prompt = document.createElement("pre");
        prompt.className = "illu-prompt";
        prompt.textContent = parId.get(s.id) || "—";
        const bouton = document.createElement("button");
        bouton.type = "button";
        bouton.className = "ds-btn ds-btn--sm";
        bouton.textContent = "Copier le prompt";
        bouton.addEventListener("click", () => copier(prompt.textContent, bouton));
        const zoneImage = document.createElement("div");
        zoneImage.className = "illu-image";
        carte.append(titre, reperes, prompt, bouton, zoneImage);
        rendreImage(carte, zoneImage, s.id, images[s.id]);
        zone.append(carte);
      }
    }
  }

  async function lireMoteurs() {
    try { moteurs = (await apiGet("/illustration/moteurs")).moteurs; } catch { moteurs = []; }
    const sel = $("illu-moteur");
    const choisi = sel.value;
    sel.textContent = "";
    const manuel = new Option("Midjourney / autre : prompt à copier (manuel)", "");
    sel.append(manuel);
    for (const m of moteurs) {
      const o = new Option(`${m.nom}${m.local ? "" : " ☁"}${m.disponible ? "" : " — indisponible"}`, m.id);
      o.disabled = !m.disponible;
      sel.append(o);
    }
    if ([...sel.options].some((o) => o.value === choisi && !o.disabled)) sel.value = choisi;
    majAideMoteur();
  }

  function majAideMoteur() {
    const m = moteurs.find((x) => x.id === $("illu-moteur").value);
    const indispo = moteurs.filter((x) => !x.disponible).map((x) => `${x.nom} : ${x.raison}`);
    $("illu-moteur-aide").textContent = m
      ? (m.local ? "Génération locale : le texte reste sur cet ordinateur."
                 : "⚠ API cloud : la description visuelle de la scène est envoyée au fournisseur (consentement donné dans ⚙ Réglages).")
      : indispo.join(" · ");
    document.querySelectorAll(".illu-generer").forEach((b) => { b.hidden = !m; });
    majLot();
  }

  async function generer(carte, zone, id, bouton, variation) {
    const moteur = $("illu-moteur").value;
    if (!moteur) return false;
    bouton.disabled = true;
    const avant = bouton.textContent;
    bouton.textContent = "Génération…";
    statut(`Génération de l'image de la scène ${id} (${moteur})…`);
    try {
      const r = await apiPost("/illustration/generer", { chemin_md: doc.chemin_sortie, scene: id, moteur, options: options(), variation }, API_TIMEOUT_LONG_MS);
      for (;;) {
        await new Promise((ok) => setTimeout(ok, 1500));
        const g = await apiGet(`/illustration/generer/statut?job_id=${encodeURIComponent(r.job_id)}`);
        if (g.statut === "termine") break;
        if (g.statut === "erreur" || g.statut === "annule") throw new Error(g.erreur || "Génération annulée.");
      }
      statut(`✓ Image générée pour la scène ${id}.`);
      rendreImage(carte, zone, id, { version: Date.now() });
      return true;
    } catch (e) {
      statut(`⚠ ${e.message}`);
      $("illu-lot-statut").textContent = `⚠ Scène ${id} : ${e.message}`;
      bouton.disabled = false;
      bouton.textContent = avant;
      return false;
    }
  }

  function majLot() {
    const pret = !!$("illu-moteur").value && !!document.querySelector("#illu-scenes .illu-scene");
    $("illu-lot-manquantes").hidden = !pret;
    $("illu-lot-toutes").hidden = !pret;
    $("illu-lot-manquantes").disabled = $("illu-lot-toutes").disabled = lot;
    $("illu-lot-arreter").hidden = !lot;
    document.querySelectorAll("#illu-styles button, #illu-fiche-enregistrer, #illu-graine-nouvelle, #illu-doc")
      .forEach((el) => { el.disabled = lot; });
  }

  // Une image à la fois (le moteur n'en traite qu'une). Arrêt à la première erreur : inutile de la répéter 14 fois.
  async function genererLot(toutes) {
    const cartes = [...document.querySelectorAll("#illu-scenes .illu-scene")]
      .filter((c) => toutes || !c.querySelector(".illu-vignette"));
    if (!cartes.length) { $("illu-lot-statut").textContent = "Toutes les scènes ont déjà une image."; return; }
    if (toutes && !confirm(`Refaire les ${cartes.length} images avec le style actuel ? Les images en place, y compris `
      + "celles que tu as importées, seront remplacées.")) return;
    const courant = doc;
    lot = true; arretDemande = false; majLot();
    let faites = 0;
    for (const carte of cartes) {
      if (arretDemande || courant !== doc) break;
      $("illu-lot-statut").textContent = `Image ${faites + 1}/${cartes.length}…`;
      const zone = carte.querySelector(".illu-image");
      const bouton = zone.querySelector(".illu-generer");
      if (!await generer(carte, zone, carte.dataset.scene, bouton, false)) break;
      faites += 1;
    }
    lot = false; majLot();
    if (faites === cartes.length) $("illu-lot-statut").textContent = `✓ ${faites} image(s) générée(s) dans le même style.`;
    else if (arretDemande) $("illu-lot-statut").textContent = `Arrêté : ${faites}/${cartes.length} image(s).`;
  }

  async function envoyerImage(carte, zone, id, fichier) {
    if (!fichier) return;
    const form = new FormData();
    form.append("chemin_md", doc.chemin_sortie);
    form.append("scene", id);
    form.append("fichier", fichier);
    statut(`Envoi de l'image de la scène ${id}…`);
    try {
      const rep = await fetch(`${API_BASE}/illustration/image`, { method: "POST", body: form });
      const data = await rep.json().catch(() => ({}));
      if (!rep.ok) throw new ErreurApi(rep.status, data);
      statut(`✓ Image rattachée à la scène ${id}.`);
      rendreImage(carte, zone, id, { version: Date.now() });
    } catch (e) { statut(`⚠ ${e.message}`); }
  }

  function rendreImage(carte, zone, id, info) {
    zone.textContent = "";
    if (info) {
      const img = document.createElement("img");
      img.className = "illu-vignette";
      img.alt = `Image de la scène ${id}`;
      img.src = `${API_BASE}/illustration/image?chemin_md=${encodeURIComponent(doc.chemin_sortie)}&scene=${encodeURIComponent(id)}&v=${info.version}`;
      zone.append(img);
    }
    const entree = document.createElement("input");
    entree.type = "file"; entree.accept = "image/png,image/jpeg,image/webp"; entree.hidden = true;
    entree.addEventListener("change", () => envoyerImage(carte, zone, id, entree.files[0]));
    const ajout = document.createElement("button");
    ajout.type = "button"; ajout.className = "ds-btn ds-btn--sm";
    ajout.textContent = info ? "Remplacer l'image" : "Ajouter l'image";
    ajout.addEventListener("click", () => entree.click());
    zone.append(entree, ajout);
    const gen = document.createElement("button");
    gen.type = "button"; gen.className = "ds-btn ds-btn--sm illu-generer";
    gen.textContent = info ? "Regénérer" : "Générer l'image";
    gen.hidden = !$("illu-moteur").value;
    gen.addEventListener("click", () => generer(carte, zone, id, gen, !!info));
    zone.append(gen);
    if (info) {
      const retrait = document.createElement("button");
      retrait.type = "button"; retrait.className = "bouton-lien"; retrait.textContent = "Retirer";
      retrait.addEventListener("click", async () => {
        try {
          const rep = await fetch(`${API_BASE}/illustration/image?chemin_md=${encodeURIComponent(doc.chemin_sortie)}&scene=${encodeURIComponent(id)}`, { method: "DELETE" });
          if (!rep.ok) throw new ErreurApi(rep.status, await rep.json().catch(() => ({})));
          rendreImage(carte, zone, id, null);
        } catch (e) { statut(`⚠ ${e.message}`); }
      });
      zone.append(retrait);
    }
    carte.ondragover = (ev) => { ev.preventDefault(); carte.classList.add("is-depot"); };
    carte.ondragleave = () => carte.classList.remove("is-depot");
    carte.ondrop = (ev) => {
      ev.preventDefault(); carte.classList.remove("is-depot");
      envoyerImage(carte, zone, id, ev.dataTransfer.files[0]);
    };
  }

  function texteProgression(e) {
    if (e.statut === "termine") {
      const n = e.chapitres.reduce((a, c) => a + c.scenes.length, 0);
      const ech = e.echecs_passage.length;
      return `✓ Extraction terminée : ${n} scène(s) au total${ech ? ` — ⚠ ${ech} chapitre(s) en échec (voir ci-dessous)` : ""}.`;
    }
    if (e.statut === "erreur") return `⚠ ${e.erreurs[e.erreurs.length - 1] || "L'extraction a échoué."}`;
    if (e.statut === "annule") return "Extraction annulée.";
    if (e.statut === "en_pause") return "Extraction en pause : relance-la pour reprendre.";
    return `Extraction : section ${e.etapes_completees}/${e.total_etapes}…`;
  }

  async function lireEtat() {
    const courant = doc;
    try {
      const e = await apiGet(`/illustration/statut?chemin_md=${encodeURIComponent(doc.chemin_sortie)}`, API_TIMEOUT_LONG_MS);
      if (courant !== doc) return;
      etat = e;
    } catch (err) {
      if (courant !== doc) return;
      statut(`⚠ ${err.message}`);
      arreterSuivi(); majBouton();
      return;
    }
    if (etat) statut(texteProgression(etat));
    rendreChapitres();
    if (etat && STATUTS_FINIS.has(etat.statut)) {
      arreterSuivi(); majBouton();
      await rendreScenes();
    }
  }

  function suivre() {
    arreterSuivi();
    suivi = setInterval(lireEtat, SUIVI_MS);
    majBouton();
  }

  async function extraire() {
    if (!doc || coches.size === 0) return;
    if ($("illu-regenerer").checked && !confirm("Refaire les scènes des chapitres cochés ? Leurs images en place, "
      + "y compris celles que tu as importées, seront mises de côté (fichiers « .ancienne » à côté du document).")) return;
    statut("Envoi…");
    try {
      const r = await apiPost("/illustration", {
        chemin_md: doc.chemin_sortie,
        chapitres_selectionnes: [...coches],
        regenerer: $("illu-regenerer").checked,
      }, API_TIMEOUT_LONG_MS);
      if (r.taches === 0) {
        statut("Rien à faire : ces chapitres sont déjà analysés (coche « Refaire » pour les relancer).");
        await lireEtat();
        return;
      }
      statut("Extraction mise en file d'attente…");
      suivre();
      lireEtat();
    } catch (e) {
      statut(`⚠ ${e.message}`);
    }
  }

  async function exporter() {
    try {
      const sel = coches.size ? [...coches] : null;
      const r = await apiPost("/illustration/export", { chemin_md: doc.chemin_sortie, chapitres: sel, options: options() });
      const lien = document.createElement("a");
      lien.href = URL.createObjectURL(new Blob([r.markdown], { type: "text/markdown;charset=utf-8" }));
      lien.download = r.nom;
      document.body.append(lien);
      lien.click();
      lien.remove();
      setTimeout(() => URL.revokeObjectURL(lien.href), 5000);
      statut(`✓ ${r.nom} téléchargé.`);
    } catch (e) {
      statut(`⚠ ${e.message}`);
    }
  }

  // ── Fiche visuelle (#616) ────────────────────────────────────────────────────────────────────────────────────
  function ligneFiche(liste, entree) {
    const ligne = document.createElement("div");
    ligne.className = "illu-fiche-ligne";
    const nom = document.createElement("input");
    nom.type = "text"; nom.className = "ds-input illu-fiche-nom"; nom.maxLength = 80;
    nom.value = entree.nom; nom.placeholder = "Nom"; nom.setAttribute("aria-label", "Nom");
    const desc = document.createElement("input");
    desc.type = "text"; desc.className = "ds-input illu-fiche-desc"; desc.maxLength = 300;
    desc.value = entree.description; desc.placeholder = "Apparence, en anglais"; desc.setAttribute("aria-label", "Apparence");
    const retirer = document.createElement("button");
    retirer.type = "button"; retirer.className = "bouton-lien"; retirer.textContent = "✕"; retirer.title = "Retirer";
    retirer.addEventListener("click", () => ligne.remove());
    ligne.append(nom, desc, retirer);
    liste.append(ligne);
  }

  function styleActif() {
    if (fiche.style_id) return fiche.style_id;
    return fiche.style.trim() ? "" : styleDefaut;   // fiche ancienne (texte libre seul) : aucun préréglage
  }

  function rendreStyles() {
    const zone = $("illu-styles");
    zone.textContent = "";
    const choisi = styleActif();
    for (const s of styles) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = `ds-btn ds-btn--sm${s.id === choisi ? " ds-btn--primary" : ""}`;
      b.setAttribute("role", "radio");
      b.setAttribute("aria-checked", String(s.id === choisi));
      b.textContent = s.nom;
      b.disabled = lot;
      b.addEventListener("click", async () => { fiche.style_id = s.id; rendreStyles(); await enregistrerFiche(); });
      zone.append(b);
    }
    $("illu-style-texte").textContent = styles.find((s) => s.id === choisi)?.prompt || "";
  }

  function rendreFiche() {
    rendreStyles();
    $("illu-graine").value = fiche.graine ?? "";
    $("illu-fiche-style").value = fiche.style;
    for (const [id, items] of [["illu-fiche-personnages", fiche.personnages], ["illu-fiche-lieux", fiche.lieux]]) {
      $(id).textContent = "";
      items.forEach((e) => ligneFiche($(id), e));
    }
  }

  function lireFiche() {
    const lignes = (id) => [...$(id).children]
      .map((l) => ({ nom: l.querySelector(".illu-fiche-nom").value.trim(), description: l.querySelector(".illu-fiche-desc").value.trim() }))
      .filter((e) => e.nom);
    const graine = $("illu-graine").value.trim();
    return { style: $("illu-fiche-style").value.trim(), style_id: fiche.style_id, graine: graine === "" ? null : Number(graine),
             personnages: lignes("illu-fiche-personnages"), lieux: lignes("illu-fiche-lieux") };
  }

  async function chargerFiche() {
    const courant = doc;
    try {
      const r = await apiGet(`/illustration/fiche?chemin_md=${encodeURIComponent(doc.chemin_sortie)}`);
      if (courant !== doc) return;
      fiche = r.fiche;
      ficheChargee = true;
      // Les noms des scènes pas encore décrits sont proposés en lignes vides : il ne reste qu'à écrire l'apparence.
      for (const n of r.suggestions.personnages) fiche.personnages.push({ nom: n, description: "" });
      for (const n of r.suggestions.lieux) fiche.lieux.push({ nom: n, description: "" });
      rendreFiche();
    } catch (e) { statut(`⚠ ${e.message}`); }
  }

  async function apiPut(route, corps) {
    const rep = await fetch(`${API_BASE}${route}`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps),
    });
    const data = await rep.json().catch(() => ({}));
    if (!rep.ok) throw new ErreurApi(rep.status, data);
    return data;
  }

  async function enregistrerFiche() {
    if (!doc || !ficheChargee) return;
    const retour = $("illu-fiche-statut");
    try {
      const corps = lireFiche();
      // Le préréglage affiché est enregistré tel quel : le document garde son style même si le défaut change un jour.
      corps.style_id = styleActif();
      fiche = (await apiPut("/illustration/fiche", { chemin_md: doc.chemin_sortie, fiche: corps })).fiche;
      rendreFiche();
      retour.textContent = "✓ Enregistré : toutes les scènes suivent ce style.";
      await rendreScenes();
    } catch (e) { retour.textContent = `⚠ ${e.message}`; }
  }

  async function ouvrir(nouveau) {
    arreterSuivi();
    doc = nouveau;
    chapitres = []; coches = new Set(); etat = null; ficheChargee = false; arretDemande = true;
    fiche = { style: "", style_id: "", graine: null, personnages: [], lieux: [] };
    rendreFiche();
    rendreChapitres();
    for (const id of ["illu-scenes"]) $(id).textContent = "";
    for (const id of ["illu-fiche-statut", "illu-lot-statut"]) $(id).textContent = "";
    $("illu-options").hidden = true;
    statut("");
    majBouton(); majLot();
    if (!doc || !actif()) return;
    const courant = doc;
    await lireMoteurs();
    await chargerFiche();
    try {
      const data = await apiPost("/chapitres", { chemin_md: courant.chemin_sortie }, API_TIMEOUT_LONG_MS);
      if (courant !== doc) return;
      chapitres = data.chapitres;
    } catch (e) { if (courant !== doc) return; statut(`⚠ ${e.message}`); }
    await lireEtat();
    if (courant !== doc) return;
    if (etat && !STATUTS_FINIS.has(etat.statut)) suivre();
    rendreChapitres();
  }

  // Liste des documents traduits ; garde la sélection, sinon reprend le document ouvert dans la Bibliothèque.
  async function lireDocuments(prefere) {
    let liste = [];
    try { liste = (await apiGet("/bibliotheque")).documents.filter((d) => d.chemin_sortie); }
    catch (e) { statut(`⚠ ${e.message}`); return; }
    const sel = $("illu-doc");
    sel.textContent = "";
    for (const d of liste) sel.append(new Option(d.nom, d.chemin_sortie));
    const voulu = [prefere, doc?.chemin_sortie, localStorage.getItem(CLE_DOC)]
      .find((c) => c && liste.some((d) => d.chemin_sortie === c)) || liste[0]?.chemin_sortie;
    if (voulu) sel.value = voulu;
    const choisi = liste.find((d) => d.chemin_sortie === voulu) || null;
    if (choisi?.chemin_sortie !== doc?.chemin_sortie || !ficheChargee) await ouvrir(choisi);
    else await lireMoteurs();
  }

  let docBibliotheque = null;          // dernier document ouvert dans la Bibliothèque : proposé en arrivant ici

  function afficher() {
    if (actif() && !$("module-illustrations").hidden) lireDocuments(docBibliotheque);
    docBibliotheque = null;
  }

  restaurerOptions();
  $("illu-extraire").addEventListener("click", extraire);
  $("illu-moteur").addEventListener("change", majAideMoteur);
  document.addEventListener("moteurs-image-changes", lireMoteurs);
  $("illu-exporter").addEventListener("click", exporter);
  $("illu-fiche-enregistrer").addEventListener("click", enregistrerFiche);
  $("illu-fiche-ajout-perso").addEventListener("click", () => ligneFiche($("illu-fiche-personnages"), { nom: "", description: "" }));
  $("illu-fiche-ajout-lieu").addEventListener("click", () => ligneFiche($("illu-fiche-lieux"), { nom: "", description: "" }));
  for (const id of ["illu-ratio", "illu-sref", "illu-cref", "illu-version"]) {
    $(id).addEventListener("change", () => { memoriserOptions(); if (etat) rendreScenes(); });
  }
  $("illu-doc").addEventListener("change", () => {
    const sel = $("illu-doc");
    localStorage.setItem(CLE_DOC, sel.value);
    ouvrir({ chemin_sortie: sel.value, nom: sel.selectedOptions[0]?.textContent });
  });
  $("illu-lot-manquantes").addEventListener("click", () => genererLot(false));
  $("illu-lot-toutes").addEventListener("click", () => genererLot(true));
  $("illu-lot-arreter").addEventListener("click", () => { arretDemande = true; });
  $("illu-graine-nouvelle").addEventListener("click", () => {
    $("illu-graine").value = Math.floor(Math.random() * 2 ** 32);
    enregistrerFiche();
  });
  document.addEventListener("doc-actif", (e) => { docBibliotheque = e.detail?.chemin_sortie || null; });
  // Vue Document (habillage « planche ») : le module est déjà affiché quand elle transmet son document.
  document.addEventListener("planche-illustrer", (e) => { docBibliotheque = e.detail.chemin_sortie; afficher(); });
  document.addEventListener("module-affiche", (e) => { if (e.detail === "illustrations") afficher(); });
  document.addEventListener("flags-charges", async () => {
    document.querySelector('.onglet-module[data-module="illustrations"]').hidden = !actif();
    if (!actif()) {
      if (localStorage.getItem("module") === "illustrations") activerModule("import");
      return;
    }
    try {
      const r = await apiGet("/illustration/styles");
      styles = r.styles; styleDefaut = r.defaut;
      rendreStyles();
    } catch (e) { statut(`⚠ ${e.message}`); }
    afficher();
  });
})();
