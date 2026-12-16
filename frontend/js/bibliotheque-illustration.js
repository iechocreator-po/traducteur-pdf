/**
 * Bibliothèque — panneau « Illustrer » (épopée E16, flag `illustration_recit`).
 *
 *  1. Chapitres TRADUITS cochés → POST /illustration : job en file qui extrait les scènes (une scène = un instant
 *     filmable, avec une description visuelle en anglais). Le suivi interroge GET /illustration/statut.
 *  2. Scènes affichées par chapitre ; POST /illustration/prompts compose un prompt Midjourney par scène (aucun appel au
 *     modèle) selon le style, le ratio et les références choisis. « Copier » met le prompt dans le presse-papiers.
 *  3. Image générée (#618) : glissée sur la scène ou choisie avec « Ajouter l'image » (PNG, JPEG, WebP), elle s'affiche en
 *     vignette ; une par scène, remplaçable, retirable. toledo ne génère rien : l'image vient de Midjourney (ou d'ailleurs).
 *  4. « Exporter » : POST /illustration/export → fichier .md téléchargé par le navigateur.
 *
 * Rien n'est envoyé à Midjourney : l'utilisateur colle lui-même le prompt. Le document actif arrive par "doc-actif".
 */
(function () {
  const SUIVI_MS = 2000;
  const STATUTS_FINIS = new Set(["termine", "erreur", "annule", "en_pause"]);
  const CLE_OPTIONS = "illustrationOptions";   // ratio, références, version : mémorisés pour ce navigateur
  let fiche = { style: "", personnages: [], lieux: [] };   // fiche visuelle du document (#616), en cours d'édition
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
    const avaitOptions = !$("illu-options").hidden;
    $("illu-options").hidden = avec.length === 0;
    zone.textContent = "";
    if (avec.length === 0) return;
    if (!avaitOptions) await chargerFiche();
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
  }

  async function generer(carte, zone, id, bouton) {
    const moteur = $("illu-moteur").value;
    if (!moteur) return;
    bouton.disabled = true;
    const avant = bouton.textContent;
    bouton.textContent = "Génération…";
    statut(`Génération de l'image de la scène ${id} (${moteur})…`);
    try {
      const r = await apiPost("/illustration/generer", { chemin_md: doc.chemin_sortie, scene: id, moteur, options: options() }, API_TIMEOUT_LONG_MS);
      for (;;) {
        await new Promise((ok) => setTimeout(ok, 1500));
        const g = await apiGet(`/illustration/generer/statut?job_id=${encodeURIComponent(r.job_id)}`);
        if (g.statut === "termine") break;
        if (g.statut === "erreur" || g.statut === "annule") throw new Error(g.erreur || "Génération annulée.");
      }
      statut(`✓ Image générée pour la scène ${id}.`);
      rendreImage(carte, zone, id, { version: Date.now() });
    } catch (e) {
      statut(`⚠ ${e.message}`);
      bouton.disabled = false;
      bouton.textContent = avant;
    }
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
    gen.addEventListener("click", () => generer(carte, zone, id, gen));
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

  function rendreFiche() {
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
    return { style: $("illu-fiche-style").value.trim(), personnages: lignes("illu-fiche-personnages"), lieux: lignes("illu-fiche-lieux") };
  }

  async function chargerFiche() {
    const courant = doc;
    try {
      const r = await apiGet(`/illustration/fiche?chemin_md=${encodeURIComponent(doc.chemin_sortie)}`);
      if (courant !== doc) return;
      fiche = r.fiche;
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
    try {
      await apiPut("/illustration/fiche", { chemin_md: doc.chemin_sortie, fiche: lireFiche() });
      statut("✓ Fiche enregistrée : les prompts sont à jour.");
      await rendreScenes();
    } catch (e) { statut(`⚠ ${e.message}`); }
  }

  async function ouvrir(nouveau) {
    arreterSuivi();
    doc = nouveau;
    chapitres = []; coches = new Set(); etat = null;
    $("illu-scenes").textContent = "";
    $("illu-options").hidden = true;
    statut("");
    $("illu-panneau").hidden = !(doc && actif());
    majBouton();
    if ($("illu-panneau").hidden) return;
    const courant = doc;
    await lireMoteurs();
    try {
      const data = await apiPost("/chapitres", { chemin_md: doc.chemin_sortie }, API_TIMEOUT_LONG_MS);
      if (courant !== doc) return;
      chapitres = data.chapitres;
    } catch { if (courant !== doc) return; }
    await lireEtat();
    if (courant !== doc) return;
    if (etat && !STATUTS_FINIS.has(etat.statut)) suivre();
    else if (etat) await rendreScenes();
    rendreChapitres();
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
  document.addEventListener("doc-actif", (e) => ouvrir(e.detail));
  document.addEventListener("flags-charges", () => { if (doc) ouvrir(doc); });
})();
