/*
 * Vue « Document » de l'habillage planche (lot 2) : un document ouvert, sa feuille sur la planche, et les tâches qui
 * le reprennent sans qu'on le rechoisisse. Onglet et pastille d'en-tête sont créés ici : hors planche, l'interface
 * classique n'a rien de plus (les repères d'onglets ne bougent pas).
 */
(function () {
  "use strict";
  const CLE = "toledo-document";
  const racine = document.documentElement;
  const PAS_ZOOM = [0.5, 0.75, 1, 1.25, 1.5, 2, 3];

  let courant = null;        // { chemin, nom, registre } — registre : entrée de la Bibliothèque, ou null
  let tailles = [];          // [largeur, hauteur] en points, une par page (PDF)
  let page = 1;
  let zoom = null;           // null = ajusté à la place disponible
  let recu = {};             // module -> chemin déjà transmis : on ne recharge pas un travail en cours
  let demande = 0;           // ouverture la plus récente, les réponses plus anciennes sont ignorées
  let parBouton = null;      // module demandé par un bouton du panneau, le seul cas où l'on remplace un travail
  let onglet = null;
  let pastille = null;

  const estPdf = (c) => c.toLowerCase().endsWith(".pdf");
  const nomDe = (c) => c.split(/[\\/]/).pop();
  const image = (n, largeur) =>
    `${API_BASE}/edition-pdf/vignette?${new URLSearchParams({ chemin_pdf: courant.chemin, page: n, largeur })}`;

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
      courant.registre = registre;
      return rendre();
    }
    let infos = [];
    if (estPdf(source)) {
      dire("Lecture du document…");
      try {
        infos = (await apiGet(`/edition-pdf/info?${new URLSearchParams({ chemin_pdf: source })}`, API_TIMEOUT_LONG_MS)).tailles;
      } catch (e) {
        if (moi !== demande) return;
        // Au rechargement, un fichier disparu ne doit pas rester « ouvert ».
        if (options.restauration) return fermer();
        return dire(e.message, true);
      }
      if (moi !== demande) return;
    }
    courant = { chemin: source, nom: nomDe(source), registre };
    tailles = infos;
    page = 1;
    zoom = null;
    recu = { ...options.dejaRecu };
    memoire({ chemin: source });
    dire("");
    rendre();
  }

  function fermer() {
    demande += 1;
    courant = null;
    tailles = [];
    recu = {};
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
    $("doc-pages").textContent = tailles.length ? String(tailles.length) : "—";
    $("doc-etat").textContent = !d ? "Pas encore traduit"
      : `${d.statut === "termine" ? "Traduit" : d.statut.replace("_", " ")} · ${d.langue_source} → ${d.langue_cible}`;
    $("doc-lire").disabled = !d;
    $("doc-lire").title = d ? "" : "Disponible une fois le document traduit";
    $("doc-illustrer").hidden = document.querySelector('.onglet-module[data-module="illustrations"]').hidden;
    $("doc-illustrer").disabled = !d || d.statut !== "termine";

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
    if (!courant) return;
    if (!tailles.length) return afficherTexte();
    const [largeurPt, hauteurPt] = tailles[page - 1];
    const place = $("doc-scene").clientWidth - 72;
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
    $("doc-legende").textContent = `Page ${page} · ${courant.nom}`;
    $("doc-position").textContent = `${page} / ${tailles.length}`;
    $("doc-precedente").disabled = page <= 1;
    $("doc-suivante").disabled = page >= tailles.length;
    $("doc-zoom").textContent = zoom === null ? "Ajusté" : `${Math.round(zoom * 100)} %`;
    [...$("doc-vignettes").children].forEach((b, i) => b.setAttribute("aria-current", i + 1 === page ? "page" : "false"));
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
    if (localStorage.getItem("module") === "document") activerModule("document");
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
    if (e.detail === "document") { if (courant) afficherPage(); else if (onglet) chargerRecents(); }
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

  $("doc-precedente").addEventListener("click", () => allerA(page - 1));
  $("doc-suivante").addEventListener("click", () => allerA(page + 1));
  $("doc-moins").addEventListener("click", () => zoomer(-1));
  $("doc-plus").addEventListener("click", () => zoomer(1));
  $("doc-zoom").addEventListener("click", () => { zoom = null; afficherPage(); });
  $("doc-traduire").addEventListener("click", () => tache("flux"));
  $("doc-lire").addEventListener("click", () => tache("bibliotheque"));
  $("doc-glossaire-ouvrir").addEventListener("click", () => tache("glossaire"));
  $("doc-illustrer").addEventListener("click", () => tache("illustrations"));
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
    if ((e.target.closest && e.target.closest("input, textarea, select")) || !$("reglages-overlay").hidden) return;
    if (e.key === "ArrowLeft" || e.key === "PageUp") { e.preventDefault(); allerA(page - 1); }
    if (e.key === "ArrowRight" || e.key === "PageDown") { e.preventDefault(); allerA(page + 1); }
  });
  let redessin = null;
  window.addEventListener("resize", () => {
    clearTimeout(redessin);
    redessin = setTimeout(() => { if (courant && zoom === null) afficherPage(); }, 150);
  });
})();
