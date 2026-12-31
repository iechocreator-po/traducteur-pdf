/*
 * Vue « Document » de l'habillage planche (lot 2) : un document ouvert, sa feuille sur la planche, et les tâches qui
 * le reprennent sans qu'on le rechoisisse. Onglet et pastille d'en-tête sont créés ici : hors planche, l'interface
 * classique n'a rien de plus (les repères d'onglets ne bougent pas).
 *
 * Les actions du panneau (ACTIONS) sont la source unique : la recherche ⌘K (js/planche-recherche.js) les lit par
 * l'événement « planche-commandes ».
 */
(function () {
  "use strict";
  const CLE = "toledo-document";
  const racine = document.documentElement;
  const PAS_ZOOM = [0.5, 0.75, 1, 1.25, 1.5, 2, 3];
  // Une traduction n'a de texte lisible (lecture, export) que dans ces états ; en cours ou en pause, non.
  const LISIBLES = ["termine", "erreur", "annule"];
  const TIMEOUT_EXPORT_MS = 5 * 60 * 1000;
  // Lu avant que commun.js ne mémorise « import » : aucune vue choisie, on ouvrira sur Document.
  const sansVueMemorisee = lireCle("module") === null;

  let courant = null;        // { chemin, nom, registre } — registre : entrée de la Bibliothèque, ou null
  let tailles = [];          // [largeur, hauteur] en points, une par page (PDF)
  let page = 1;
  let zoom = null;           // null = ajusté à la place disponible
  let recu = {};             // module -> chemin déjà transmis : on ne recharge pas un travail en cours
  let demande = 0;           // ouverture la plus récente, les réponses plus anciennes sont ignorées
  let parBouton = null;      // module demandé par un bouton du panneau, le seul cas où l'on remplace un travail
  let comparer = false;      // original et calque côte à côte
  let superposer = false;
  let calque = null;         // chemin du PDF calque trouvé pour le document ouvert
  let nbPagesCalque = 0;
  let onglet = null;
  let pastille = null;

  const estPdf = (c) => c.toLowerCase().endsWith(".pdf");
  const nomDe = (c) => c.split(/[\\/]/).pop();
  const image = (n, largeur, chemin) =>
    `${API_BASE}/edition-pdf/vignette?${new URLSearchParams({ chemin_pdf: chemin || courant.chemin, page: n, largeur })}`;
  const avance = () => racine.classList.contains("avance");
  const lisible = () => !!(courant && courant.registre && LISIBLES.includes(courant.registre.statut));

  function lireCle(cle) {
    try { return localStorage.getItem(cle); } catch { return null; }
  }

  function memoire(valeur) {
    try {
      if (valeur === undefined) return JSON.parse(localStorage.getItem(CLE) || "null");
      if (valeur === null) localStorage.removeItem(CLE);
      else localStorage.setItem(CLE, JSON.stringify(valeur));
    } catch (e) { console.warn("planche : document non mémorisé", e); }
    return null;
  }

  function dire(texte, erreur) {
    const zone = $("doc-message");
    zone.textContent = texte || "";
    zone.classList.toggle("est-erreur", !!erreur);
  }

  // ── Document courant ──────────────────────────────────────────────────────

  async function registreDe(chemin) {
    try {
      const { documents } = await apiGet("/bibliotheque");
      const duDocument = documents.filter((d) => d.chemin_source === chemin || d.chemin_sortie === chemin);
      return duDocument.find((d) => d.statut === "termine") || duDocument[0] || null;
    } catch { return null; }
  }

  async function ouvrir(chemin, options = {}) {
    const moi = ++demande;
    // Choisi dans la Bibliothèque : c'est CETTE traduction que les autres tâches doivent suivre.
    const registre = options.registre || await registreDe(chemin);
    if (moi !== demande) return;
    const source = registre ? registre.chemin_source : chemin;
    if (courant && courant.chemin === source && (tailles.length || !estPdf(source))) {
      changerRegistre(registre, options.dejaRecu);
      return rendre();
    }
    let infos = [];
    if (estPdf(source)) {
      dire("Lecture du document…");
      try {
        infos = (await apiGet(`/edition-pdf/info?${new URLSearchParams({ chemin_pdf: source })}`, API_TIMEOUT_LONG_MS)).tailles;
      } catch (e) {
        if (moi !== demande) return;
        // Au rechargement, un fichier refusé par le serveur (disparu) ne reste pas « ouvert ». Sans réponse du
        // serveur (pas de statut), on garde la mémoire : « backend-connecte » réessaiera.
        if (options.restauration && e.statut) return fermer();
        return dire(e.statut ? e.message : "Serveur local injoignable : le document sera rouvert à la reconnexion.", true);
      }
      if (moi !== demande) return;
    }
    courant = { chemin: source, nom: nomDe(source), registre };
    tailles = infos;
    page = 1;
    zoom = null;
    quitterComparaison();
    recu = { ...options.dejaRecu };
    memoire({ chemin: source });
    dire("");
    rendre();
  }

  // Autre traduction du même document : le calque affiché et les envois aux modules ne sont plus les bons.
  function changerRegistre(registre, dejaRecu) {
    const avant = courant.registre && courant.registre.chemin_sortie;
    courant.registre = registre;
    if (avant === (registre && registre.chemin_sortie)) return;
    quitterComparaison();
    recu = { ...dejaRecu };
  }

  // Au retour sur la vue : la traduction a pu avancer ou finir ailleurs. On suit la même traduction si elle existe.
  async function rafraichirRegistre() {
    const chemin = courant.chemin;
    const sortie = courant.registre && courant.registre.chemin_sortie;
    let documents;
    try { ({ documents } = await apiGet("/bibliotheque")); } catch { return; }
    if (!courant || courant.chemin !== chemin) return;
    const registre = documents.find((d) => d.chemin_sortie === sortie) || await registreDe(chemin);
    if (!courant || courant.chemin !== chemin) return;
    changerRegistre(registre);
    rendre();
  }

  function fermer() {
    demande += 1;
    courant = null;
    tailles = [];
    recu = {};
    quitterComparaison();
    memoire(null);
    rendre();
  }

  // ── Rendu ─────────────────────────────────────────────────────────────────

  function rendre() {
    const ouvert = !!courant;
    $("doc-depart").hidden = ouvert;
    $("doc-ouvert").hidden = !ouvert;
    if (pastille) {
      pastille.hidden = !ouvert;
      if (ouvert) pastille.firstElementChild.textContent = courant.nom;
    }
    if (!ouvert) return chargerRecents();

    const d = courant.registre;
    $("doc-nom").textContent = courant.nom;
    $("doc-chemin").textContent = courant.chemin;
    $("doc-nb-pages").textContent = tailles.length ? String(tailles.length) : "—";
    $("doc-etat").textContent = !d ? "Pas encore traduit"
      : `${d.statut === "termine" ? "Traduit" : d.statut.replace("_", " ")} · ${d.langue_source} → ${d.langue_cible}`;
    rendreActions();

    const vignettes = $("doc-vignettes");
    vignettes.hidden = tailles.length === 0;
    $("doc-pied").hidden = tailles.length === 0;
    if (vignettes.dataset.chemin !== courant.chemin) {
      vignettes.dataset.chemin = courant.chemin;
      vignettes.replaceChildren(...tailles.map(([l, h], i) => {
        const bouton = document.createElement("button");
        bouton.type = "button";
        bouton.setAttribute("aria-label", `Page ${i + 1}`);
        const img = document.createElement("img");
        img.loading = "lazy";
        img.alt = "";
        img.style.aspectRatio = `${l} / ${h}`;
        img.src = image(i + 1, 180);
        const numero = document.createElement("span");
        numero.textContent = String(i + 1);
        bouton.append(img, numero);
        bouton.addEventListener("click", () => allerA(i + 1));
        return bouton;
      }));
    }
    afficherPage();
  }

  function afficherPage() {
    const texte = $("doc-texte");
    const feuille = $("doc-feuille");
    texte.hidden = tailles.length > 0;
    feuille.hidden = tailles.length === 0;
    if (!comparer || !calque || !tailles.length) $("doc-feuille-trad").hidden = true;
    if (!courant) return;
    if (!tailles.length) return afficherTexte();
    const [largeurPt, hauteurPt] = tailles[page - 1];
    // Côte à côte : la place se partage entre les deux feuilles.
    const aDeux = comparer && calque && !superposer;
    const place = aDeux ? ($("doc-scene").clientWidth - 92) / 2 : $("doc-scene").clientWidth - 72;
    // Module masqué : pas de largeur à mesurer, on redessinera à l'affichage.
    if (place <= 0) return;
    const pixelsParPoint = zoom === null ? Math.min(place / largeurPt, 1.6) : zoom * (96 / 72);
    const largeur = Math.round(largeurPt * pixelsParPoint);
    feuille.style.width = `${largeur}px`;
    feuille.style.setProperty("--cm", `${pixelsParPoint * (72 / 2.54)}px`);
    const img = $("doc-image");
    img.style.aspectRatio = `${largeurPt} / ${hauteurPt}`;
    // Paliers de rendu : zoomer d'un cran ne redemande pas toujours une image.
    const rendu = Math.min(2400, Math.ceil((largeur * (window.devicePixelRatio || 1)) / 400) * 400);
    const url = image(page, Math.max(80, rendu));
    if (img.getAttribute("src") !== url) img.src = url;
    img.alt = `Page ${page} de ${courant.nom}`;
    $("doc-legende").textContent = comparer && calque ? `Original · page ${page}` : `Page ${page} · ${courant.nom}`;
    afficherCalque(largeur, rendu, largeurPt, hauteurPt);
    $("doc-position").textContent = `${page} / ${tailles.length}`;
    $("doc-precedente").disabled = page <= 1;
    $("doc-suivante").disabled = page >= tailles.length;
    $("doc-zoom").textContent = zoom === null ? "Ajusté" : `${Math.round(zoom * 100)} %`;
    [...$("doc-vignettes").children].forEach((b, i) => b.setAttribute("aria-current", i + 1 === page ? "page" : "false"));
  }

  // ── Comparer : l'original et le PDF calque (même géométrie, page pour page) ──────────────────────────────

  function quitterComparaison() {
    comparer = false;
    calque = null;
    nbPagesCalque = 0;
    majComparaison();
  }

  function majComparaison() {
    const scene = $("doc-scene");
    scene.classList.toggle("est-comparaison", comparer && !!calque);
    scene.classList.toggle("est-superposee", comparer && !!calque && superposer);
    $("doc-comparer-vide").hidden = !(comparer && !calque);
    $("doc-calque-creer").hidden = featureFlags.export_calque !== true;
    $("doc-superposer").hidden = !(comparer && calque);
    $("doc-superposer").setAttribute("aria-pressed", String(superposer));
    $("doc-opacite").hidden = !(comparer && calque && superposer);
    if (!comparer || !calque) $("doc-feuille-trad").hidden = true;
  }

  function afficherCalque(largeur, rendu, largeurPt, hauteurPt) {
    if (!comparer || !calque) return;
    const feuille = $("doc-feuille-trad");
    feuille.hidden = false;
    feuille.style.width = `${largeur}px`;
    feuille.style.opacity = superposer ? String($("doc-opacite").value / 100) : "1";
    const img = $("doc-image-trad");
    img.style.aspectRatio = `${largeurPt} / ${hauteurPt}`;
    const n = Math.min(page, nbPagesCalque);
    const url = image(n, Math.max(80, rendu), calque);
    if (img.getAttribute("src") !== url) img.src = url;
    img.alt = `Traduction, page ${n}`;
    $("doc-legende-trad").textContent = `Traduction · page ${n}`;
  }

  async function basculerComparaison() {
    if (comparer) { quitterComparaison(); rendreActions(); return afficherPage(); }
    const d = courant && courant.registre;
    if (!d || !tailles.length) return;
    const chemin = courant.chemin;
    const attendu = d.chemin_sortie.replace(/\.md$/i, "_calque.pdf");
    let infos = null;
    try {
      infos = await apiGet(`/edition-pdf/info?${new URLSearchParams({ chemin_pdf: attendu })}`, API_TIMEOUT_LONG_MS);
    } catch (e) {
      if (!e.statut) return dire("Serveur local injoignable.", true);
    }
    if (!courant || courant.chemin !== chemin) return;
    if (courant.registre !== d) return;
    comparer = true;
    calque = infos ? infos.chemin : null;
    nbPagesCalque = infos ? infos.nb_pages : 0;
    majComparaison();
    rendreActions();
    afficherPage();
  }

  // ── Actions sur le document ──────────────────────────────────────────────

  const flag = (nom) => featureFlags[nom] === true;
  const ongletVisible = (module) => {
    const o = document.querySelector(`.onglet-module[data-module="${module}"]`);
    return !!o && !o.hidden;
  };
  const sansTraduction = () => lisible() ? "" : "Disponible une fois le document traduit";

  // groupe, id, nom, si(), bloque() → raison ou "", faire()
  const ACTIONS = [
    { groupe: "Travailler", id: "doc-traduire", nom: "Traduire", primaire: true, faire: () => tache("flux") },
    { groupe: "Travailler", id: "doc-lire", nom: "Lire la traduction", bloque: sansTraduction, faire: () => tache("bibliotheque") },
    { groupe: "Travailler", id: "doc-comparer-ouvrir", nom: "Comparer les pages", si: () => tailles.length > 0, bloque: sansTraduction,
      actif: () => comparer, faire: () => { activerModule("document"); basculerComparaison(); } },
    { groupe: "Travailler", id: "doc-lot", nom: "Ajouter au lot", faire: () => {
      document.dispatchEvent(new CustomEvent("ajouter-au-lot", { detail: courant.chemin }));
      activerModule("import");
    } },
    { groupe: "Travailler", id: "doc-glossaire-ouvrir", nom: "Glossaire", faire: () => tache("glossaire") },
    { groupe: "Travailler", id: "doc-illustrer", nom: "Illustrer", si: () => ongletVisible("illustrations"),
      bloque: () => courant.registre && courant.registre.statut === "termine" ? "" : "Disponible une fois le document traduit",
      faire: () => tache("illustrations") },
    { groupe: "Document", id: "doc-pages-ouvrir", nom: "Pages : pivoter, retirer, fusionner", si: () => tailles.length > 0,
      faire: () => document.dispatchEvent(new CustomEvent("modifier-pages", { detail: courant.chemin })) },
    { groupe: "Document", id: "doc-decouper", nom: "Découper", si: () => tailles.length > 0 && avance() && flag("decoupe_pdf"),
      faire: () => versLabo("decoupe-chemin") },
    { groupe: "Document", id: "doc-scan", nom: "Nettoyer un scan", si: () => tailles.length > 0, faire: () => {
      if (avance()) return versLabo("se-chemin");
      document.dispatchEvent(new CustomEvent("ajouter-au-lot", { detail: courant.chemin }));
      activerModule("import");
      choisirObjectif("nettoyer");
    } },
    // Un scan traduit ou un Markdown n'a pas de pages ici, mais sa traduction peut avoir un PDF à signer.
    { groupe: "Document", id: "doc-signer-ouvrir", nom: "Signer…",
      si: () => (tailles.length > 0 || !!courant.registre) && flag("signature_pdf"),
      faire: () => document.dispatchEvent(new CustomEvent("signer-pdf", { detail: {
        chemin_source: courant.chemin,
        chemin_sortie: courant.registre ? courant.registre.chemin_sortie : null,
        dire: (texte) => dire(texte),
      } })) },
    { groupe: "Exporter", id: "doc-export-pdf", nom: "PDF mis en page", si: () => flag("reconstruction_scan"),
      bloque: sansTraduction, faire: () => exporter("pdf") },
    { groupe: "Exporter", id: "doc-export-html", nom: "HTML interactif", si: () => flag("reconstruction_scan"),
      bloque: sansTraduction, faire: () => exporter("html") },
    { groupe: "Exporter", id: "doc-export-docx", nom: "Word (.docx)", si: () => flag("reconstruction_scan"),
      bloque: sansTraduction, faire: () => exporter("docx") },
    { groupe: "Exporter", id: "doc-export-calque", nom: "PDF calque", si: () => tailles.length > 0 && flag("export_calque"),
      bloque: sansTraduction, faire: () => versBibliotheque("calque") },
  ];

  const disponibles = () => courant ? ACTIONS.filter((a) => !a.si || a.si()) : [];

  function rendreActions() {
    const zone = $("doc-actions");
    const noeuds = [];
    let groupe = null;
    for (const action of disponibles()) {
      if (action.groupe !== groupe) {
        groupe = action.groupe;
        const titre = document.createElement("h3");
        titre.textContent = groupe;
        noeuds.push(titre);
      }
      const bouton = document.createElement("button");
      bouton.type = "button";
      bouton.id = action.id;
      bouton.className = "ds-btn ds-btn--sm" + (action.primaire ? " ds-btn--primary" : "");
      bouton.textContent = action.nom;
      const raison = action.bloque ? action.bloque() : "";
      bouton.disabled = !!raison;
      bouton.title = raison;
      if (action.actif) bouton.setAttribute("aria-pressed", String(action.actif()));
      bouton.addEventListener("click", action.faire);
      noeuds.push(bouton);
    }
    zone.replaceChildren(...noeuds);
  }

  function versBibliotheque(vue) {
    recu.bibliotheque = courant.chemin;   // envoyé ici, avec la vue voulue : pas deux fois
    activerModule("bibliotheque");
    document.dispatchEvent(new CustomEvent("ouvrir-document", { detail: { chemin_sortie: courant.registre.chemin_sortie, vue } }));
  }

  // Les champs « chemin » du Laboratoire reçoivent le document, sans écraser une saisie de l'utilisateur.
  function remplirLabo(force) {
    const pdf = estPdf(courant.chemin);
    for (const [id, pdfSeulement, prevenir] of [["outil-chemin", false, false], ["decoupe-chemin", true, true],
                                                ["se-chemin", true, true], ["segmentation-chemin", false, false]]) {
      const champ = $(id);
      if (!champ || (pdfSeulement && !pdf) || champ.value === courant.chemin) continue;
      if (id !== force && champ.value && champ.value !== champ.dataset.planche) continue;
      // Un nettoyage en cours garde son document : changer le champ arrêterait son suivi (et la traduction enchaînée).
      if (champ.dataset.occupe) { delete recu.laboratoire; continue; }
      champ.value = champ.dataset.planche = courant.chemin;
      // « change » relance une lecture du fichier : seulement là où l'écran en dépend.
      if (prevenir || id === force) champ.dispatchEvent(new Event("change"));
    }
  }

  function versLabo(id) {
    activerModule("laboratoire");
    remplirLabo(id);
    const carte = $(id).closest(".carte");
    if (carte) carte.scrollIntoView({ block: "start" });
  }

  async function exporter(format) {
    const d = courant.registre;
    const titre = courant.nom.replace(/\.(pdf|md)$/i, "");
    dire("Préparation de l'export…");
    try {
      const r = await apiPost(
        `/reconstruction/${format}?${new URLSearchParams({ chemin_sortie: d.chemin_sortie, titre })}`, {}, TIMEOUT_EXPORT_MS);
      await telechargerFichier(r.chemin);
      const suite = r.pages_suite && r.pages_suite.length
        ? ` · ⚠ texte trop long pour la page d'origine, continué sur une page « suite » : p. ${r.pages_suite.join(", ")}` : "";
      dire(`Enregistré à côté de la traduction : ${nomDe(r.chemin)}${suite}`);
    } catch (e) { dire(e.message, true); }
  }

  async function afficherTexte() {
    const chemin = courant.chemin;
    const texte = $("doc-texte");
    if (texte.dataset.chemin === chemin) return;
    texte.dataset.chemin = chemin;
    texte.textContent = "Chargement…";
    try {
      const rep = await fetch(`${API_BASE}/traduction?${new URLSearchParams({ chemin })}`);
      if (!rep.ok) throw new Error(`Erreur HTTP ${rep.status}`);
      const contenu = await rep.text();
      if (courant && courant.chemin === chemin) texte.textContent = contenu;
    } catch (e) {
      delete texte.dataset.chemin;
      texte.textContent = `Impossible d'afficher le texte : ${e.message}`;
    }
  }

  function allerA(n) {
    if (n < 1 || n > tailles.length) return;
    page = n;
    afficherPage();
    $("doc-vignettes").children[n - 1].scrollIntoView({ block: "nearest" });
  }

  function zoomer(sens) {
    const actuel = zoom !== null ? zoom : $("doc-feuille").clientWidth / (tailles[page - 1][0] * (96 / 72));
    const suivant = sens > 0 ? PAS_ZOOM.find((z) => z > actuel + 0.01) : [...PAS_ZOOM].reverse().find((z) => z < actuel - 0.01);
    if (suivant) { zoom = suivant; afficherPage(); }
  }

  // ── Écran de départ ───────────────────────────────────────────────────────

  async function chargerRecents() {
    const zone = $("doc-recents");
    try {
      const { documents } = await apiGet("/bibliotheque");
      const vus = new Set();
      const recents = documents.filter((d) => !vus.has(d.chemin_source) && vus.add(d.chemin_source)).slice(0, 6);   // l'API rend le plus récent en premier
      zone.replaceChildren(...recents.map((d) => {
        const bouton = document.createElement("button");
        bouton.type = "button";
        bouton.className = "ds-btn ds-btn--sm";
        bouton.textContent = d.nom;
        bouton.title = d.chemin_source;
        bouton.addEventListener("click", () => ouvrir(d.chemin_source));
        return bouton;
      }));
      $("doc-recents-titre").hidden = recents.length === 0;
    } catch { $("doc-recents-titre").hidden = true; }
  }

  async function deposer(fichier) {
    if (!fichier) return;
    dire(`Envoi de ${fichier.name}…`);
    const form = new FormData();
    form.append("fichier", fichier);
    try {
      const rep = await fetch(`${API_BASE}/upload`, { method: "POST", body: form });
      const data = await rep.json().catch(() => ({}));
      if (!rep.ok) throw new Error(data.detail || `Erreur HTTP ${rep.status}`);
      await ouvrir(data.chemin);
    } catch (e) { dire(e.message, true); }
  }

  // ── Le document suit la tâche ─────────────────────────────────────────────

  function transmettre(module) {
    if (!courant || !racine.classList.contains("planche") || recu[module] === courant.chemin) return;
    const d = courant.registre;
    const envoyer = (nom, detail) => document.dispatchEvent(new CustomEvent(nom, { detail }));
    // Noté AVANT d'envoyer : certains modules se réaffichent en recevant le document.
    recu[module] = courant.chemin;
    if (module === "flux") {
      envoyer("planche-traduire", { chemin: courant.chemin, sortie: d && d.chemin_sortie, remplacer: parBouton === module });
    }
    // La Bibliothèque refuse (avec une alerte) une traduction en cours : on ne la lui envoie pas.
    else if (module === "bibliotheque" && d && ["termine", "erreur", "annule"].includes(d.statut)) envoyer("ouvrir-document", { chemin_sortie: d.chemin_sortie });
    else if (module === "illustrations" && d) envoyer("planche-illustrer", { chemin_sortie: d.chemin_sortie });
    else if (module === "laboratoire" && avance()) remplirLabo(null);
    else if (module === "pdf" && estPdf(courant.chemin)) envoyer("planche-pdf", courant.chemin);
    else if (module === "glossaire") {
      envoyer("ouvrir-glossaire", { chemin: courant.chemin,
        langueSource: d ? d.langue_source : $("langue-source").value,
        langueCible: d ? d.langue_cible : $("langue-cible").value,
        modele: d ? d.modele : $("modele").value });
    } else delete recu[module];
  }

  function tache(module) {
    recu[module] = null;            // demandé par un bouton : toujours transmis
    parBouton = module;
    activerModule(module);
    parBouton = null;
  }

  // ── Mise en place ─────────────────────────────────────────────────────────

  function installer() {
    if (onglet) return;
    onglet = document.createElement("button");
    onglet.type = "button";
    onglet.className = "onglet-module onglet-document";
    onglet.dataset.module = "document";
    onglet.setAttribute("role", "tab");
    onglet.textContent = "Document";
    onglet.addEventListener("click", () => activerModule("document"));
    document.querySelector(".modules-nav").append(onglet);

    pastille = document.createElement("span");
    pastille.className = "doc-pastille";
    pastille.hidden = true;
    const nom = document.createElement("button");
    nom.type = "button";
    nom.title = "Voir le document";
    nom.addEventListener("click", () => activerModule("document"));
    const croix = document.createElement("button");
    croix.type = "button";
    croix.textContent = "×";
    croix.setAttribute("aria-label", "Fermer le document");
    croix.addEventListener("click", () => { fermer(); activerModule("document"); });
    pastille.append(nom, croix);
    document.querySelector(".barre-app .logo").after(pastille);

    const garde = memoire();
    if (garde && garde.chemin) ouvrir(garde.chemin, { restauration: true });
    else rendre();
    // Document est la vue d'ouverture : à la première utilisation de l'habillage, puis selon la dernière vue.
    if (sansVueMemorisee || !lireCle("toledo-planche-vue") || lireCle("module") === "document") activerModule("document");
    try { localStorage.setItem("toledo-planche-vue", "1"); } catch (e) { console.warn("planche : vue non mémorisée", e); }
  }

  function retirer() {
    if (!onglet) return;
    onglet.remove();
    pastille.remove();
    onglet = pastille = null;
    if (!$("module-document").hidden) activerModule("import");
  }

  document.addEventListener("flags-charges", () => {
    // planche.js, inscrit avant nous, vient de poser ou retirer la classe.
    if (racine.classList.contains("planche")) return installer();
    retirer();
    // Vue mémorisée d'une session avec l'habillage : sans lui elle n'affiche rien.
    if (!$("module-document").hidden) activerModule("import");
  });
  document.addEventListener("module-affiche", (e) => {
    if (onglet) {
      onglet.classList.toggle("is-active", e.detail === "document");
      onglet.setAttribute("aria-selected", String(e.detail === "document"));
    }
    // Au retour, le mode avancé ou les flags ont pu changer la liste des actions.
    if (e.detail === "document") {
      if (courant) { rendreActions(); afficherPage(); rafraichirRegistre(); }
      else if (onglet) chargerRecents();
    }
    else transmettre(e.detail);
  });
  // Un document choisi ailleurs devient le document ouvert ; le module d'où il vient l'a déjà.
  document.addEventListener("doc-actif", (e) => {
    if (onglet && e.detail) ouvrir(e.detail.chemin_source, { registre: e.detail, dejaRecu: { bibliotheque: e.detail.chemin_source } });
  });
  document.addEventListener("document-choisi", (e) => {
    if (onglet) ouvrir(e.detail.chemin, { dejaRecu: { flux: e.detail.chemin } });
  });
  document.addEventListener("traduction-terminee", async () => {
    if (!courant) return;
    const chemin = courant.chemin;
    const registre = await registreDe(chemin);
    if (courant && courant.chemin === chemin) { courant.registre = registre; rendre(); }
  });
  // Traduction retirée de la liste : son état ne doit pas rester affiché.
  document.addEventListener("document-supprime", async () => {
    if (!courant) return;
    const chemin = courant.chemin;
    const registre = await registreDe(chemin);
    if (!courant || courant.chemin !== chemin) return;
    courant.registre = registre;
    quitterComparaison();
    recu = {};
    rendre();
  });
  document.addEventListener("backend-connecte", () => {
    const garde = onglet && !courant && memoire();
    if (garde && garde.chemin) ouvrir(garde.chemin, { restauration: true });
  });
  // Synonymes de « Chercher un outil », par action.
  const MOTS = {
    "doc-traduire": "translate traduction", "doc-lire": "bibliotheque read", "doc-comparer-ouvrir": "compare original cote a cote",
    "doc-lot": "file import", "doc-glossaire-ouvrir": "termes vocabulaire", "doc-illustrer": "images scenes",
    "doc-pages-ouvrir": "pivoter reordonner inserer merge combiner", "doc-decouper": "separer sections split",
    "doc-scan": "ocr redresser nettoyer", "doc-signer-ouvrir": "signature sign", "doc-export-pdf": "convertir exporter",
    "doc-export-html": "convertir exporter web", "doc-export-docx": "convertir exporter word docx",
    "doc-export-calque": "convertir exporter superposition",
  };
  const SANS_DOCUMENT = ["doc-traduire", "doc-lire", "doc-comparer-ouvrir", "doc-signer-ouvrir"];
  window.__documentOuvert = () => (courant && estPdf(courant.chemin) ? courant.chemin : null);

  document.addEventListener("planche-commandes", (e) => {
    if (!onglet) return;
    if (!courant) {   // rien d'ouvert : l'outil reste trouvable et mène à l'écran où ouvrir un document
      for (const a of ACTIONS.filter((x) => SANS_DOCUMENT.includes(x.id))) {
        if (a.id === "doc-signer-ouvrir" && !flag("signature_pdf")) continue;
        const nom = a.nom.replace(/…$/, "");
        e.detail.push({ nom: a.nom, mots: MOTS[a.id], groupe: "Ouvrir d'abord un document",
          faire: () => { activerModule("document"); dire(`Ouvrez un document pour « ${nom} ».`); } });
      }
      return;
    }
    for (const a of disponibles()) {
      e.detail.push({ nom: a.nom, mots: MOTS[a.id], groupe: courant.nom, faire: a.faire, raison: (a.bloque && a.bloque()) || "" });
    }
    e.detail.push({ nom: "Fermer le document", groupe: courant.nom, faire: () => { fermer(); activerModule("document"); } });
  });

  $("doc-precedente").addEventListener("click", () => allerA(page - 1));
  $("doc-suivante").addEventListener("click", () => allerA(page + 1));
  $("doc-moins").addEventListener("click", () => zoomer(-1));
  $("doc-plus").addEventListener("click", () => zoomer(1));
  $("doc-zoom").addEventListener("click", () => { zoom = null; afficherPage(); });
  $("doc-superposer").addEventListener("click", () => { superposer = !superposer; majComparaison(); afficherPage(); });
  $("doc-opacite").addEventListener("input", () => { $("doc-feuille-trad").style.opacity = String($("doc-opacite").value / 100); });
  $("doc-calque-creer").addEventListener("click", () => { quitterComparaison(); versBibliotheque("calque"); });
  $("doc-par-chapitre").addEventListener("click", () => { quitterComparaison(); versBibliotheque("comparer"); });
  $("doc-parcourir").addEventListener("click", () => $("doc-fichier").click());
  $("doc-fichier").addEventListener("change", (e) => { const f = e.target.files[0]; e.target.value = ""; deposer(f); });
  $("doc-depot").addEventListener("dragover", (e) => { e.preventDefault(); $("doc-depot").classList.add("is-survol"); });
  $("doc-depot").addEventListener("dragleave", () => $("doc-depot").classList.remove("is-survol"));
  $("doc-depot").addEventListener("drop", (e) => {
    e.preventDefault();
    e.stopPropagation();   // ne pas ajouter aussi au lot de l'Accueil
    $("doc-depot").classList.remove("is-survol");
    deposer(e.dataTransfer.files[0]);
  });
  document.querySelectorAll("[data-doc-travail]").forEach((b) => b.addEventListener("click", () => {
    const travail = b.dataset.docTravail;
    if (travail === "nettoyer") { activerModule("import"); choisirObjectif("nettoyer"); }
    else activerModule(travail);
  }));
  document.addEventListener("keydown", (e) => {
    if ($("module-document").hidden || !tailles.length || e.altKey || e.ctrlKey || e.metaKey) return;
    if ((e.target.closest && e.target.closest("input, textarea, select, dialog")) || !$("reglages-overlay").hidden) return;
    if (e.key === "ArrowLeft" || e.key === "PageUp") { e.preventDefault(); allerA(page - 1); }
    if (e.key === "ArrowRight" || e.key === "PageDown") { e.preventDefault(); allerA(page + 1); }
  });
  let redessin = null;
  window.addEventListener("resize", () => {
    clearTimeout(redessin);
    redessin = setTimeout(() => { if (courant && zoom === null) afficherPage(); }, 150);
  });
})();
