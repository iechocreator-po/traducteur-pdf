/**
 * Onglet « Parcours » (essai, maquette 5) : Déposer → Vérifier → Traduire → Utiliser, et « Mes documents ».
 *
 * Ne remplace ni ne modifie aucun autre onglet. Aucune règle ni moteur ici, mêmes routes que le reste :
 * /upload, /analyser, /chapitres, /labo/scan-colonnes, /glossaire-document, /translate, /bibliotheque,
 * /reconstruction, /calque. La lecture, le résumé et l'audio renvoient à la Bibliothèque ("ouvrir-document").
 */
(function () {
  const esc = (s) => echapperHtml(s);
  const vide = () => ({ chemin: null, origine: null, nom: "", analyse: null, chapitres: null, coches: null,
    jobId: null, sortie: null, doc: null, pages: 0, scan: false, durees: null,
    courante: "importer", atteint: "importer" });
  let etat = vide();
  let jeton = 0;          // change à chaque nouveau document : les réponses en retard sont ignorées
  let minuteur = null;
  let documents = [];

  const etapes = [1, 2, 3, 4].map((n) => $(`fx-e${n}`));
  function aller(n) {
    etapes.forEach((e, i) => {
      e.classList.toggle("fait", i + 1 < n);
      e.classList.toggle("cours", i + 1 === n);
    });
  }
  // Fil d'étapes en tête : un scan ajoute la lecture du texte avant la vérification.
  function fil(courante) {
    const pas = [["importer", "Importer"], ...(etat.scan ? [["scan", "Scan colonnes"]] : []),
      ["verifier", "Vérifier"], ["traduire", "Traduire"], ["utiliser", "Utiliser"]];
    const rang = (cle) => pas.findIndex(([c]) => c === cle);
    const i = rang(courante);
    etat.courante = courante;
    if (i >= rang(etat.atteint)) etat.atteint = courante;
    // La lecture du scan ne se rejoue que si l'on a encore le PDF (pas depuis « Mes documents »).
    const accessibles = pas.slice(0, rang(etat.atteint) + 1).map(([cle]) => cle)
      .filter((cle) => cle !== courante && (cle !== "scan" || !estMarkdown(etat.origine || "")));
    dessinerFil($("fx-fil"), pas.map((p, j) => [...p, j < i ? "fait" : j === i ? "cours" : ""]),
      { accessibles, surClic: allerA });
    // Axe vertical : mêmes étapes accessibles, au numéro ou au titre.
    [["importer"], ["verifier", "scan"], ["traduire"], ["utiliser"]].forEach((cles, n) => {
      const cible = cles.find((cle) => accessibles.includes(cle));
      for (const el of etapes[n].querySelectorAll(".se-num, h3")) {
        el.classList.toggle("cliquable", !!cible);
        el.onclick = cible ? () => allerA(cible) : null;
        el.onkeydown = cible ? (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); allerA(cible); } } : null;
        if (el.matches(".se-num")) {
          if (cible) { el.tabIndex = 0; el.setAttribute("role", "button"); el.setAttribute("aria-label", `Étape ${n + 1}`); }
          else { el.removeAttribute("tabindex"); el.removeAttribute("role"); el.removeAttribute("aria-label"); }
        }
      }
    });
  }

  // Revenir (ou retourner) à une étape déjà atteinte : on n'efface rien et on ne relance rien tout seul.
  function allerA(cle) {
    if (cle === "importer") { aller(1); fil(cle); return; }
    if (cle === "scan") {
      aller(2);
      $("fx-texte").hidden = true;
      $("fx-scan").hidden = false;
      $("fx-ocr-lancer").disabled = false;
      fil(cle);
    } else if (cle === "verifier") {
      if (!$("fx-faits").childElementCount) { verifier(etat.chemin); return; }   // document repris : pas encore lu ici
      aller(2);
      $("fx-scan").hidden = true;
      $("fx-texte").hidden = false;
      fil(cle);
    } else if (cle === "traduire") {
      aller(3);
      // En cours ou en pause, l'écran reste tel quel. Terminé : on peut relancer avec d'autres réglages.
      if (etat.doc?.statut === "termine") { $("fx-traduire").hidden = false; $("fx-traduire").disabled = false; }
      fil(cle);
      chargerGlossaire();
    } else if (etat.doc?.statut === "termine") {
      versUtiliser(etat.doc);
    } else {
      aller(3);
      fil("traduire");
    }
  }

  // Bandeau « traitement en cours » : l'icône animée dit ce que toledo fait ; `part` (0 à 1) seulement si mesurée.
  function traitement(nom, mode, titre, detail = "", part = null) {
    const place = $("fx-tr-icone");
    let image = place.firstElementChild;
    if (image?.dataset.ic !== nom) {     // recréée seulement si elle change : sinon l'animation repartirait à chaque suivi
      image = icone(nom);
      image.classList.add("ic-grande");
      place.replaceChildren(image);
    }
    image.dataset.etat = mode;
    $("fx-tr-titre").textContent = titre;
    $("fx-tr-detail").textContent = detail;
    $("fx-tr-barre").hidden = part == null;
    if (part != null) $("fx-tr-rempli").style.width = `${Math.round(part * 100)}%`;
    $("fx-traitement").hidden = false;
  }
  const finTraitement = () => { $("fx-traitement").hidden = true; };

  const resume = (n, texte) => { $(`fx-r${n}`).textContent = texte; };
  const dire = (id, texte, erreur = false) => { $(id).textContent = texte || ""; $(id).classList.toggle("erreur", erreur); };

  function vue(nom) {
    $("fx-nouveau").hidden = nom !== "nouveau";
    $("fx-documents").hidden = nom !== "documents";
    document.querySelectorAll("[data-fx-vue]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.fxVue === nom)));
    if (nom === "documents") chargerDocuments();
  }

  function recommencer() {
    clearTimeout(minuteur);
    jeton += 1;
    etat = vide();
    ["fx-info", "fx-ocr-etat", "fx-trad-etat", "fx-export-etat", "fx-gloss-etat"].forEach((i) => dire(i, ""));
    $("fx-chemin").value = "";
    $("fx-scan").hidden = true;
    $("fx-texte").hidden = true;
    $("fx-ocr-barre").hidden = true;
    $("fx-trad-barre").hidden = true;
    $("fx-pause").hidden = true;
    $("fx-reprendre").hidden = true;
    $("fx-traduire").hidden = false;
    $("fx-traduire").disabled = false;
    $("fx-redressement").replaceChildren();
    $("fx-durees").replaceChildren();
    delete $("fx-redressement").dataset.chemin;
    finTraitement();
    aller(1);
    fil("importer");
  }

  // ── 1. Déposer ────────────────────────────────────────────────────────────

  async function envoyerFichier(fichier) {
    if (!fichier) return;
    recommencer();
    const moi = jeton;
    dire("fx-info", `⏳ Envoi de ${fichier.name}…`);
    traitement("export", "actif", "Import du document", fichier.name);
    const form = new FormData();
    form.append("fichier", fichier);
    try {
      const rep = await fetch(`${API_BASE}/upload`, { method: "POST", body: form });
      const data = await rep.json().catch(() => ({}));
      if (!rep.ok) throw new Error(data.detail || `Erreur HTTP ${rep.status}`);
      if (moi === jeton) verifier(data.chemin);
    } catch (e) {
      if (moi === jeton) { finTraitement(); dire("fx-info", e.message, true); }
    }
  }

  // Les menus suivent ceux de l'Accueil (mêmes langues, mêmes modèles installés), lus sans les modifier.
  function copierMenus() {
    for (const [source, cible] of [["langue-source", "fx-langue-source"], ["langue-cible", "fx-langue-cible"], ["modele", "fx-modele"]]) {
      const c = $(cible);
      const choisi = c.value;
      c.innerHTML = $(source).innerHTML;
      c.value = [...c.options].some((o) => o.value === choisi) ? choisi : $(source).value;
    }
  }

  // ── 2. Vérifier ───────────────────────────────────────────────────────────

  async function verifier(chemin) {
    const moi = jeton;
    etat.chemin = chemin;
    etat.origine = etat.origine || chemin;
    document.dispatchEvent(new CustomEvent("document-choisi", { detail: { chemin: etat.origine } }));
    etat.nom = nomFichier(etat.origine);
    copierMenus();
    resume(1, etat.nom);
    aller(2);
    etat.atteint = "importer";   // nouvelle lecture : les étapes suivantes sont à refaire
    etat.estime = false;
    $("fx-continuer").disabled = true;
    $("fx-durees").replaceChildren();
    fil("verifier");
    traitement("redressement", "mesure", "Analyse du document", etat.nom);
    $("fx-scan").hidden = true;
    $("fx-texte").hidden = true;
    dire("fx-verif-etat", "⏳ Lecture du document…");
    // Sur le document d'origine : après la lecture d'un scan, `chemin` est le texte extrait.
    const redresse = $("fx-redressement");
    if (etat.origine.toLowerCase().endsWith(".pdf")) {
      if (redresse.dataset.chemin !== etat.origine) {
        redresse.dataset.chemin = etat.origine;
        redresse.replaceChildren(blocRedressement(etat.origine));
      }
    } else { redresse.replaceChildren(); delete redresse.dataset.chemin; }
    try {
      let faits;
      if (estMarkdown(chemin)) {
        const d = await apiPost("/chapitres", corpsSource(chemin), API_TIMEOUT_LONG_MS);
        if (moi !== jeton) return;
        etat.analyse = null;
        etat.chapitres = d.chapitres;
        faits = ["Texte Markdown", d.chapitres.length ? `${d.chapitres.length} chapitre(s)` : "Aucun titre : document entier"];
      } else {
        const d = await apiPost("/analyser", { chemin_pdf: chemin, modele_ollama: $("fx-modele").value || "llama3.1" }, API_TIMEOUT_LONG_MS);
        if (moi !== jeton) return;
        etat.analyse = d;
        etat.chapitres = null;   // PDF : liste lue à l'ouverture du sélecteur (extraction parfois longue)
        if (!d.texte_extractible) { await proposerOcr(); return; }
        faits = [d.nature_source ? `Source : ${d.nature_source.libelle.toLowerCase()}` : "Texte lisible",
          `${d.nb_chapitres} chapitre(s)`, ...d.avertissements];
      }
      dire("fx-verif-etat", "");
      finTraitement();
      $("fx-faits").innerHTML = faits.map((f) => `<li>${esc(f)}</li>`).join("");
      $("fx-texte").hidden = false;
      chargerDurees(chemin);
    } catch (e) {
      if (moi === jeton) { finTraitement(); dire("fx-verif-etat", e.message, true); }
    }
  }

  // Temps estimé par modèle (Chronique) : choisir une ligne choisit le modèle de la traduction.
  async function chargerDurees(chemin) {
    const moi = jeton;
    etat.durees = null;
    etat.estime = false;
    $("fx-continuer").disabled = true;
    $("fx-durees").innerHTML = '<p class="se-note">⏳ Estimation du temps de traduction…</p>';
    try {
      const r = await apiGet(`/stats/durees?${new URLSearchParams({ chemin_source: chemin })}`, API_TIMEOUT_LONG_MS);
      if (moi !== jeton) return;
      etat.durees = r.durees;
    } catch { if (moi !== jeton) return; /* inconnu : annoncé « indisponible » */ }
    etat.estime = true;
    $("fx-continuer").disabled = false;
    $("fx-continuer").focus({ preventScroll: true });
    majDurees();
  }

  function majDurees() {
    $("fx-durees").replaceChildren(rendreDurees(etat.durees, $("fx-modele").value, (modele) => {
      $("fx-modele").value = modele;
      majDurees();
    }));
    const sec = dureeDuModele(etat.durees, $("fx-modele").value) ?? etat.analyse?.estimation_temps_secondes;
    $("fx-traduire").textContent = sec ? `Traduire (≈ ${formaterEstimation(sec)})` : "Traduire";
    if (etat.estime && !etat.durees?.length) {
      $("fx-durees").innerHTML = `<p class="se-note">Temps de traduction estimé : ${sec ? `≈ ${formaterEstimation(sec)}` : "indisponible"}</p>`;
    }
  }

  async function proposerOcr() {
    const moi = jeton;
    dire("fx-verif-etat", "");
    finTraitement();
    etat.scan = true;
    fil("scan");
    $("fx-scan").hidden = false;
    $("fx-scan-message").textContent = "Ce PDF est un scan : ses pages sont des images. Il faut d'abord lire le texte (OCR).";
    $("fx-ocr-lancer").disabled = true;
    if (featureFlags.extraction_scan_colonnes === false) {
      dire("fx-ocr-etat", "La lecture des scans est désactivée sur cette installation.", true);
      return;
    }
    const d = await apiGet(`/labo/scan-colonnes/info?chemin_pdf=${encodeURIComponent(etat.origine)}`, API_TIMEOUT_LONG_MS);
    if (moi !== jeton) return;
    if (!d.tesseract) { dire("fx-ocr-etat", "Tesseract n'est pas installé : brew install tesseract.", true); return; }
    const noms = { eng: "Anglais", fra: "Français", spa: "Espagnol", deu: "Allemand", ita: "Italien", por: "Portugais" };
    const utiles = d.langues.filter((l) => !["osd", "snum"].includes(l));
    $("fx-ocr-langue").innerHTML = utiles.map((l) => `<option value="${esc(l)}">${esc(noms[l] || l)}</option>`).join("");
    if (utiles.includes("eng")) $("fx-ocr-langue").value = "eng";
    etat.pages = d.pages;
    $("fx-ocr-lancer").disabled = false;
  }

  async function lancerOcr() {
    const moi = jeton;
    $("fx-ocr-lancer").disabled = true;
    traitement("miseenpage", "actif", "Lecture du scan", "En attente dans la file…");
    try {
      await apiPost("/labo/scan-colonnes", { chemin_pdf: etat.origine, langue_ocr: $("fx-ocr-langue").value || "eng",
        double_page: $("fx-ocr-double").value, page_debut: 1, page_fin: etat.pages }, API_TIMEOUT_LONG_MS);
      suivreOcr(moi);
    } catch (e) {
      $("fx-ocr-lancer").disabled = false;
      finTraitement();
      dire("fx-ocr-etat", e.message, true);
    }
  }

  async function suivreOcr(moi) {
    if (moi !== jeton) return;
    let s = null;
    try { s = await apiGet(`/labo/scan-colonnes/statut?chemin_pdf=${encodeURIComponent(etat.origine)}`); } catch { /* réessai */ }
    if (moi !== jeton) return;
    if (!s || ["en_attente", "en_cours"].includes(s.statut)) {
      $("fx-ocr-barre").hidden = false;
      const pct = s && s.pages_total ? Math.round((s.pages_faites / s.pages_total) * 100) : 0;
      $("fx-ocr-rempli").style.width = `${pct}%`;
      const ou = s && s.statut === "en_cours" ? `Page ${s.pages_faites} sur ${s.pages_total}` : "En attente dans la file…";
      dire("fx-ocr-etat", ou);
      traitement("miseenpage", "actif", "Lecture du scan", ou, s && s.pages_total ? s.pages_faites / s.pages_total : null);
      minuteur = setTimeout(() => suivreOcr(moi), 2000);
      return;
    }
    if (s.statut !== "termine" || s.erreur || (s.pages_en_erreur || []).length) {
      $("fx-ocr-lancer").disabled = false;
      finTraitement();
      dire("fx-ocr-etat", s.erreur || `Lecture incomplète (${(s.pages_en_erreur || []).length} page(s) en erreur) : relancez.`, true);
      return;
    }
    verifier(s.chemin_sortie);   // le Markdown nettoyé devient la source à traduire
  }

  // ── 3. Traduire ───────────────────────────────────────────────────────────

  function versTraduire() {
    resume(2, $("fx-faits").firstElementChild?.textContent || "vérifié");
    $("fx-chap").open = false;
    $("fx-chap-liste").innerHTML = "";
    $("fx-chap").hidden = !(etat.chapitres ? etat.chapitres.length : etat.analyse?.nb_chapitres);
    etat.coches = null;
    majDurees();
    aller(3);
    fil("traduire");
    chargerGlossaire();
  }

  async function chargerGlossaire() {
    const moi = jeton;
    const q = new URLSearchParams({ chemin_source: etat.chemin });
    try {
      const [g, r, enAttente] = await Promise.all([apiGet(`/glossaire-document?${q}`, API_TIMEOUT_LONG_MS),
        apiGet(`/glossaire-document/reutilisables?${q}`), glossairesAValider(etat.chemin)]);
      if (moi !== jeton) return;
      const attente = g.termes.filter((t) => t.statut === "a_valider").length;
      $("fx-gloss-icone").dataset.etat = etatGlossaire(g.termes.length - attente, attente);
      $("fx-gloss-resume").textContent = libelleGlossairesRepris(etat.chemin, g.termes.length - attente)
        + `${g.termes.length - attente} terme(s) propre(s)`
        + (attente ? `, ${attente} à valider` : "") + ` · ${g.herites.length} du général`;
      const sources = r.sources.filter((s) => s.genre !== "general");
      // Toujours les deux : réutiliser un glossaire existant, ou créer celui du document (dans l'onglet Glossaire).
      $("fx-gloss-choix").hidden = false;
      remplirChoixGlossaire($("fx-gloss-choix"), sources, enAttente);
      $("fx-gloss-modifier").textContent = g.termes.length ? "Modifier le glossaire" : "Créer un glossaire";
    } catch (e) {
      if (moi !== jeton) return;
      $("fx-gloss-resume").textContent = "—";
      $("fx-gloss-icone").dataset.etat = "repos";
      dire("fx-gloss-etat", e.message, true);
    }
  }

  const ouvrirGlossaireDe = (chemin) => document.dispatchEvent(new CustomEvent("ouvrir-glossaire", { detail: {
    chemin, langueSource: $("fx-langue-source").value, langueCible: $("fx-langue-cible").value, modele: $("fx-modele").value,
  } }));

  async function ouvrirChapitres() {
    if (!$("fx-chap").open || $("fx-chap-liste").childElementCount) return;
    const moi = jeton;
    $("fx-chap-liste").textContent = "Lecture des chapitres…";
    try {
      if (!etat.chapitres) {
        const d = await apiPost("/chapitres", corpsSource(etat.chemin), API_TIMEOUT_LONG_MS);
        if (moi !== jeton) return;
        etat.chapitres = d.chapitres;
      }
      etat.coches = new Set(etat.chapitres.map((c) => c.index));
      $("fx-chap-liste").innerHTML = etat.chapitres.map((c) =>
        `<label><input type="checkbox" value="${c.index}" checked> ${esc(c.titre)}</label>`).join("");
    } catch (e) {
      if (moi === jeton) $("fx-chap-liste").textContent = e.message;
    }
  }

  async function traduire(reprise = false) {
    const partielle = etat.coches && etat.coches.size < etat.chapitres.length;
    if (etat.coches && !etat.coches.size) { dire("fx-trad-etat", "Cochez au moins un chapitre.", true); return; }
    const moi = jeton;
    $("fx-traduire").disabled = true;
    $("fx-reprendre").hidden = true;
    dire("fx-trad-etat", "⏳ Lancement…");
    traitement("glossaire", "propose", "Traduction", "Lancement…");
    try {
      // Une reprise suit le DOCUMENT (langues, modèle), jamais les menus : sinon elle repart sur une autre sortie.
      const doc = reprise ? etat.doc : null;
      const d = await apiPost("/translate", corpsSource(etat.chemin, {
        langue_source: doc?.langue_source || $("fx-langue-source").value,
        langue_cible: doc?.langue_cible || $("fx-langue-cible").value,
        modele_ollama: doc?.modele || $("fx-modele").value, resume: reprise,
        estimation_temps_total: dureeDuModele(etat.durees, doc?.modele || $("fx-modele").value)
          ?? etat.analyse?.estimation_temps_secondes ?? null,
        ...(partielle ? { chapitres_selectionnes: [...etat.coches].sort((a, b) => a - b) } : {}),
      }), API_TIMEOUT_LONG_MS);
      if (moi !== jeton) return;
      etat.jobId = d.job_id;
      etat.sortie = d.chemin_sortie;
      document.dispatchEvent(new CustomEvent("traductions-relancer"));
      suivreTraduction(moi);
    } catch (e) {
      if (moi !== jeton) return;
      $("fx-traduire").disabled = false;
      $("fx-reprendre").hidden = !reprise;
      finTraitement();
      dire("fx-trad-etat", e.message, true);
    }
  }

  async function suivreTraduction(moi) {
    if (moi !== jeton) return;
    clearTimeout(minuteur);
    let doc = null;
    try {
      doc = (await apiGet("/bibliotheque")).documents.find((d) => d.chemin_sortie === etat.sortie) || null;
    } catch { /* serveur injoignable : on réessaie, jamais de faux « terminé » */ }
    if (moi !== jeton) return;
    if (!doc) { minuteur = setTimeout(() => suivreTraduction(moi), 2000); return; }
    etat.doc = doc;
    etat.jobId = doc.job_id;
    const actif = ["en_attente", "en_cours"].includes(doc.statut);
    const pct = doc.total_sections ? Math.round((doc.sections_completees / doc.total_sections) * 100) : 0;
    $("fx-trad-barre").hidden = false;
    $("fx-trad-rempli").style.width = `${pct}%`;
    $("fx-traduire").hidden = true;
    $("fx-pause").hidden = !actif;
    $("fx-reprendre").hidden = actif || doc.statut === "termine";
    dire("fx-trad-etat", doc.statut === "en_attente" ? "En attente dans la file…"
      : [`${doc.statut.replace("_", " ")} · ${doc.sections_completees}/${doc.total_sections || "—"} morceaux`,
        texteMinutage(doc)].filter(Boolean).join("   ·   "),
      doc.statut === "erreur");
    if (actif) {
      traitement("glossaire", doc.statut === "en_cours" ? "propose" : "repos", "Traduction", $("fx-trad-etat").textContent,
        doc.total_sections ? doc.sections_completees / doc.total_sections : null);
      minuteur = setTimeout(() => suivreTraduction(moi), 2000);
      return;
    }
    finTraitement();
    if (doc.statut === "termine") versUtiliser(doc);
  }

  async function pause() {
    try {
      await apiPost(`/job/${etat.jobId}/pause?chemin_sortie=${encodeURIComponent(etat.sortie)}`, {});
    } catch (e) {
      dire("fx-trad-etat", e.message, true);
    }
  }

  // ── 4. Utiliser ───────────────────────────────────────────────────────────

  // Après la lecture OCR d'un scan, la source traduite est le texte : le calque repart du PDF déposé.
  const pdfOrigine = (doc) => [etat.origine, doc.chemin_source].find((c) => c && !estMarkdown(c));

  function versUtiliser(doc) {
    resume(3, `${doc.langue_source || "—"} → ${doc.langue_cible || "—"} · ${doc.modele || "—"}`);
    const pdf = !!pdfOrigine(doc);
    const calque = $("fx-calque");
    calque.hidden = featureFlags.export_calque !== true;
    calque.disabled = !pdf;
    calque.querySelector("small").textContent = pdf ? "Mise en page d'origine, texte remplacé" : "Indisponible : la source n'est pas un PDF";
    $("fx-calque-zones").hidden = calque.hidden || !pdf;
    document.querySelectorAll("[data-fx-export]").forEach((b) => { b.hidden = featureFlags.reconstruction_scan !== true; });
    $("fx-etude").hidden = !document.documentElement.classList.contains("avance");   // fiches : mode avancé
    dire("fx-export-etat", "");
    finTraitement();
    aller(4);
    fil("utiliser");
  }

  function ouvrirBibliotheque(vueDocument) {
    activerModule("bibliotheque");
    document.dispatchEvent(new CustomEvent("ouvrir-document", { detail: { chemin_sortie: etat.sortie, vue: vueDocument } }));
  }

  async function exporter(format, bouton) {
    const sortie = etat.sortie;
    const moi = jeton;
    bouton.disabled = true;
    dire("fx-export-etat", "⏳ Préparation…");
    traitement(format, "actif", format === "pdf" ? "PDF mis en page" : "HTML interactif", "Préparation…");
    try {
      const titre = etat.nom.replace(/\.[^.]+$/, "");
      const r = await apiPost(`/reconstruction/${format}?chemin_sortie=${encodeURIComponent(sortie)}&titre=${encodeURIComponent(titre)}`,
        {}, 5 * 60 * 1000);
      await telechargerFichier(r.chemin);
      if (moi === jeton) dire("fx-export-etat", `✅ ${nomFichier(r.chemin)}, aussi enregistré à côté de la traduction.`);
    } catch (e) {
      if (moi === jeton) dire("fx-export-etat", e.message, true);
    } finally {
      bouton.disabled = false;
      if (moi === jeton) finTraitement();
    }
  }

  async function calque() {
    const d = etat.doc;
    const moi = jeton;
    $("fx-calque").disabled = true;
    const image = $("fx-calque").querySelector(".ic");
    image.dataset.etat = "efface";
    try {
      dire("fx-export-etat", "⏳ Calque : analyse du PDF…");
      traitement("calque", "efface", "PDF calque", "Analyse du PDF…");
      const r = await apiPost("/calque", { chemin_pdf: pdfOrigine(d), langue_source: d.langue_source,
        langue_cible: d.langue_cible, modele_ollama: d.modele }, 60000);
      const { alertes } = await suivreCalque(r.chemin_sortie, (s) => {
        image.dataset.etat = s.total_sections ? "pose" : "efface";
        if (moi !== jeton) return;
        const ou = `Paragraphe ${s.derniere_section_completee}/${s.total_sections || "—"}`;
        dire("fx-export-etat", `⏳ Calque : ${ou.toLowerCase()}`);
        traitement("calque", image.dataset.etat, "PDF calque", ou,
          s.total_sections ? s.derniere_section_completee / s.total_sections : null);
      });
      await telechargerFichier(r.chemin_sortie);
      if (moi === jeton) dire("fx-export-etat", `✅ ${[nomFichier(r.chemin_sortie), ...alertes].join(" · ")}`);
    } catch (e) {
      if (moi === jeton) dire("fx-export-etat", e.message, true);
    } finally {
      image.dataset.etat = "repos";
      if (moi === jeton) { $("fx-calque").disabled = false; finTraitement(); }
    }
  }

  // ── Mes documents ─────────────────────────────────────────────────────────

  async function chargerDocuments() {
    try {
      documents = (await apiGet("/bibliotheque")).documents;
      dire("fx-docs-etat", "");
    } catch (e) {
      dire("fx-docs-etat", e.message, true);
      return;
    }
    rendreDocuments();
  }

  function rendreDocuments() {
    const q = $("fx-recherche").value.trim().toLowerCase();
    const liste = documents.filter((d) => (d.nom || nomFichier(d.chemin_source)).toLowerCase().includes(q))
      .sort((a, b) => String(b.maj_a || "").localeCompare(String(a.maj_a || "")));
    $("fx-liste").innerHTML = liste.map((d) => {
      const pct = d.total_sections ? Math.round((d.sections_completees / d.total_sections) * 100) : 0;
      const fini = d.statut === "termine";
      return `<div class="ds-card carte flux-doc">
        <strong>${esc(d.nom || nomFichier(d.chemin_source))}</strong>
        <button type="button" class="ds-btn ds-btn--sm ${fini ? "ds-btn--primary" : ""}" data-fx-ouvrir="${esc(d.chemin_sortie)}">${fini ? "Utiliser" : "Suivre"}</button>
        <span class="aide">${esc(d.langue_source || "—")} → ${esc(d.langue_cible || "—")} · ${esc(d.modele || "—")} · ${esc((d.statut || "—").replace("_", " "))}</span>
        ${fini ? "" : `<div class="barre-conteneur barre-fine"><div class="barre-progression" style="width:${pct}%"></div></div>`}
      </div>`;
    }).join("") || '<p class="aide">Aucun document.</p>';
  }

  function ouvrirDocument(sortie) {
    const d = documents.find((x) => x.chemin_sortie === sortie);
    if (!d) return;
    recommencer();
    etat = { ...vide(), chemin: d.chemin_source, origine: d.chemin_source, nom: d.nom || nomFichier(d.chemin_source),
      sortie: d.chemin_sortie, doc: d, jobId: d.job_id, scan: /_scan_colonnes\.md$/i.test(d.chemin_source || "") };
    copierMenus();
    // Les réglages suivent le DOCUMENT, jamais les menus.
    for (const [id, v] of [["fx-langue-source", d.langue_source], ["fx-langue-cible", d.langue_cible], ["fx-modele", d.modele]]) {
      if ([...$(id).options].some((o) => o.value === v)) $(id).value = v;
    }
    resume(1, etat.nom);
    resume(2, "déjà vérifié");
    $("fx-chap").hidden = true;
    vue("nouveau");
    if (d.statut === "termine") { versUtiliser(d); return; }
    aller(3);
    fil("traduire");
    chargerGlossaire();
    suivreTraduction(jeton);
  }

  // Document ouvert dans l'habillage « planche » (js/planche-document.js). Un travail déjà sur ce document n'est pas repris,
  // et consulter un autre document ailleurs ne remplace pas le travail en cours : seul le bouton « Traduire » le fait.
  document.addEventListener("planche-traduire", async (e) => {
    const { chemin, sortie, remplacer } = e.detail;
    if (etat.origine === chemin || (etat.origine && !remplacer)) return;
    if (sortie) {
      await chargerDocuments();
      if (documents.some((d) => d.chemin_sortie === sortie)) return ouvrirDocument(sortie);
    }
    recommencer();
    vue("nouveau");
    verifier(chemin);
  });

  // ── Écouteurs ─────────────────────────────────────────────────────────────

  fil("importer");

  document.querySelectorAll("[data-fx-vue]").forEach((b) => b.addEventListener("click", () => vue(b.dataset.fxVue)));
  $("fx-parcourir").addEventListener("click", () => $("fx-fichier").click());
  $("fx-fichier").addEventListener("change", (e) => { const f = e.target.files[0]; e.target.value = ""; envoyerFichier(f); });
  $("fx-depot").addEventListener("dragover", (e) => { e.preventDefault(); $("fx-depot").classList.add("is-survol"); });
  $("fx-depot").addEventListener("dragleave", () => $("fx-depot").classList.remove("is-survol"));
  $("fx-depot").addEventListener("drop", (e) => {
    e.preventDefault();
    e.stopPropagation();   // ne pas ajouter aussi au lot de l'Accueil
    $("fx-depot").classList.remove("is-survol");
    envoyerFichier(e.dataTransfer.files[0]);
  });
  $("fx-chemin").addEventListener("change", () => {
    const chemin = $("fx-chemin").value.trim();
    if (!chemin) return;
    recommencer();
    verifier(chemin);
  });
  $("fx-continuer").addEventListener("click", versTraduire);
  $("fx-modele").addEventListener("change", majDurees);
  $("fx-ocr-lancer").addEventListener("click", lancerOcr);
  $("fx-chap").addEventListener("toggle", ouvrirChapitres);
  $("fx-chap-liste").addEventListener("change", () => {
    etat.coches = new Set([...$("fx-chap-liste").querySelectorAll("input:checked")].map((i) => Number(i.value)));
  });
  $("fx-gloss-choix").addEventListener("change", async () => {
    try {
      const nom = $("fx-gloss-choix").selectedOptions[0]?.dataset.nom;
      const depuis = await sourceGlossaireChoisie($("fx-gloss-choix"));
      if (!depuis) return;
      const r = await apiPost("/glossaire-document/import", { chemin_source: etat.chemin, mode: "ajouter", depuis,
        langue_source: $("fx-langue-source").value, langue_cible: $("fx-langue-cible").value });
      noterGlossaireRepris(etat.chemin, nom);
      dire("fx-gloss-etat", `« ${nom} » : ${r.ajoutes} terme(s) repris`
        + (["en_cours", "en_pause"].includes(etat.doc?.statut) ? ", appliqués aux morceaux restants" : ""));
    } catch (e) {
      dire("fx-gloss-etat", e.message, true);
    }
    chargerGlossaire();
  });
  $("fx-gloss-modifier").addEventListener("click", () => ouvrirGlossaireDe(etat.chemin));
  $("fx-traduire").addEventListener("click", () => traduire(false));
  $("fx-reprendre").addEventListener("click", () => traduire(true));
  $("fx-pause").addEventListener("click", pause);
  $("fx-lire").addEventListener("click", () => ouvrirBibliotheque());
  $("fx-etude").addEventListener("click", () => ouvrirBibliotheque("fiche"));
  $("fx-audio").addEventListener("click", () => ouvrirBibliotheque());
  document.querySelectorAll("[data-fx-export]").forEach((b) => b.addEventListener("click", () => exporter(b.dataset.fxExport, b)));
  $("fx-calque").addEventListener("click", calque);
  $("fx-calque-zones").addEventListener("click", () => ouvrirZonesCalque(pdfOrigine(etat.doc), () => {
    if ($("fx-calque").disabled) dire("fx-export-etat", "Un calque est déjà en cours : refaites-le quand il aura fini.");
    else $("fx-calque").click();
  }));
  $("fx-autre").addEventListener("click", recommencer);
  $("fx-recherche").addEventListener("input", rendreDocuments);
  $("fx-liste").addEventListener("click", (e) => {
    const b = e.target.closest("[data-fx-ouvrir]");
    if (b) ouvrirDocument(b.dataset.fxOuvrir);
  });
  document.addEventListener("module-affiche", (e) => {
    if (e.detail !== "flux") return;
    copierMenus();
    if (!$("fx-documents").hidden) chargerDocuments();
    else if (etat.chemin && $("fx-e3").classList.contains("cours")) chargerGlossaire();   // retour du Glossaire
  });
})();
