/**
 * Bibliothèque — panneau « Illustrer » (épopée E16, flag `illustration_recit`).
 *
 *  1. Chapitres TRADUITS cochés → POST /illustration : job en file qui extrait les scènes (une scène = un instant
 *     filmable, avec une description visuelle en anglais). Le suivi interroge GET /illustration/statut.
 *  2. Scènes affichées par chapitre ; POST /illustration/prompts compose un prompt Midjourney par scène (aucun appel au
 *     modèle) selon le style, le ratio et les références choisis. « Copier » met le prompt dans le presse-papiers.
 *  3. « Exporter » : POST /illustration/export → fichier .md téléchargé par le navigateur.
 *
 * Rien n'est envoyé à Midjourney : l'utilisateur colle lui-même le prompt. Le document actif arrive par "doc-actif".
 */
(function () {
  const SUIVI_MS = 2000;
  const STATUTS_FINIS = new Set(["termine", "erreur", "annule", "en_pause"]);
  const CLE_OPTIONS = "illustrationOptions";   // style, ratio, références, version : mémorisés pour ce navigateur
  let doc = null;
  let chapitres = [];
  let coches = new Set();
  let suivi = null;
  let etat = null;

  const statut = (t) => { $("illu-statut").textContent = t || ""; };
  const actif = () => featureFlags.illustration_recit === true;

  function arreterSuivi() { if (suivi) { clearInterval(suivi); suivi = null; } }

  function options() {
    const urls = (id) => $(id).value.split(/\s+/).filter(Boolean);
    return {
      style: $("illu-style").value.trim(),
      ratio: $("illu-ratio").value,
      sref: urls("illu-sref"),
      cref: urls("illu-cref"),
      version: $("illu-version").value.trim(),
    };
  }

  function memoriserOptions() {
    const o = options();
    localStorage.setItem(CLE_OPTIONS, JSON.stringify({ ...o, sref: $("illu-sref").value, cref: $("illu-cref").value }));
  }

  function restaurerOptions() {
    try {
      const o = JSON.parse(localStorage.getItem(CLE_OPTIONS) || "{}");
      $("illu-style").value = o.style || "";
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
        carte.append(titre, reperes, prompt, bouton);
        zone.append(carte);
      }
    }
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
  $("illu-exporter").addEventListener("click", exporter);
  for (const id of ["illu-style", "illu-ratio", "illu-sref", "illu-cref", "illu-version"]) {
    $(id).addEventListener("change", () => { memoriserOptions(); if (etat) rendreScenes(); });
  }
  document.addEventListener("doc-actif", (e) => ouvrir(e.detail));
  document.addEventListener("flags-charges", () => { if (doc) ouvrir(doc); });
})();
