/*
 * Onglet « PDF » : un établi où l'on pose un ou plusieurs PDF, on choisit, pivote, retire et réordonne leurs pages,
 * puis on écrit un NOUVEAU fichier, compressé, protégé ou annoté de métadonnées au besoin (services/edition_pages.py).
 * Rien n'est jamais modifié sur place. « Retirer » agit sur l'établi seulement, aucun fichier n'est supprimé.
 */
(() => {
  "use strict";
  const DELAI_ECRITURE_MS = 5 * 60 * 1000;
  const CHAMPS_META = ["titre", "auteur", "sujet", "mots_cles"];

  let fichiers = [];      // { id, chemin, nom, nbPages, octets, metadonnees }
  let pages = [];         // { id, fichier, page, rotation, retiree, choisie }
  let resultats = [];     // réponses du serveur, la plus récente en premier
  let dernierId = 0;
  let ancre = null;       // dernière page cliquée, pour la sélection avec Maj
  let glissee = null;     // id de la page qu'on déplace à la souris
  let occupe = false;
  let generation = 0;     // « Tout retirer » pendant un envoi : les réponses en retard sont ignorées
  let metaSaisie = false;
  const cartes = new Map();   // id de page -> élément, pour ne pas recharger les vignettes à chaque geste

  const fichierDe = (p) => fichiers.find((f) => f.id === p.fichier);
  const gardees = () => pages.filter((p) => !p.retiree);
  const choisies = () => pages.filter((p) => p.choisie);
  const pluriel = (n, mot) => `${n} ${mot}${n > 1 ? "s" : ""}`;
  const poids = (octets) => octets == null ? "—"
    : octets < 1e6 ? `${Math.max(1, Math.round(octets / 1e3))} Ko` : `${(octets / 1e6).toFixed(1).replace(".", ",")} Mo`;

  function dire(texte, erreur) {
    const zone = $("pdf-statut");
    zone.textContent = texte || "";
    zone.classList.toggle("est-erreur", !!erreur);
  }

  function bouton(texte, faire, classes = "") {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `ds-btn ds-btn--sm ${classes}`.trim();
    b.textContent = texte;
    b.addEventListener("click", faire);
    return b;
  }

  // ── Fichiers ──────────────────────────────────────────────────────────────

  async function poser(chemin) {
    const moi = generation;
    const info = await apiGet(`/edition-pdf/info?${new URLSearchParams({ chemin_pdf: chemin })}`, API_TIMEOUT_LONG_MS);
    if (moi !== generation) return;
    const fichier = { id: ++dernierId, chemin: info.chemin, nom: info.nom, nbPages: info.nb_pages,
                      octets: info.taille_octets, metadonnees: info.metadonnees };
    const premier = fichiers.length === 0;
    fichiers.push(fichier);
    for (let i = 0; i < info.nb_pages; i++) {
      pages.push({ id: ++dernierId, fichier: fichier.id, page: i + 1, rotation: 0, retiree: false, choisie: false });
    }
    if (premier) {
      $("pdf-nom").value = `${info.nom.replace(/\.pdf$/i, "")}_modifie`;
      // Les métadonnées du premier fichier sont proposées : visibles, donc jamais reprises à l'insu.
      if (!metaSaisie) for (const c of CHAMPS_META) $(`pdf-meta-${c}`).value = (info.metadonnees || {})[c] || "";
    }
    rendre();
  }

  async function envoyer(liste) {
    const moi = generation;
    const echecs = [];
    for (const fichier of liste) {
      if (moi !== generation) return;
      dire(`Envoi de ${fichier.name}…`);
      try {
        if (!/\.pdf$/i.test(fichier.name)) throw new Error("ce n'est pas un PDF");
        const form = new FormData();
        form.append("fichier", fichier);
        const rep = await fetch(`${API_BASE}/upload`, { method: "POST", body: form });
        const data = await rep.json().catch(() => ({}));
        if (!rep.ok) throw new Error(data.detail || `Erreur HTTP ${rep.status}`);
        await poser(data.chemin);
      } catch (e) {
        echecs.push(`${fichier.name} : ${e.message}`);
      }
    }
    if (moi === generation) dire(echecs.join(" · "), echecs.length > 0);
  }

  async function poserChemin(chemin) {
    dire("Lecture du fichier…");
    try {
      await poser(chemin);
      dire("");
    } catch (e) { dire(e.message, true); }
  }

  function retirerFichier(id) {
    fichiers = fichiers.filter((f) => f.id !== id);
    pages = pages.filter((p) => p.fichier !== id);
    if (!fichiers.length) return vider();
    rendre();
  }

  function vider() {
    generation += 1;
    fichiers = [];
    pages = [];
    ancre = null;
    metaSaisie = false;
    for (const id of ["pdf-nom", "pdf-mdp", "pdf-mdp2", ...CHAMPS_META.map((c) => `pdf-meta-${c}`)]) $(id).value = "";
    dire("");
    rendre();
  }

  // ── Pages ─────────────────────────────────────────────────────────────────

  function choisir(page, evenement) {
    const i = pages.indexOf(page);
    const j = pages.findIndex((p) => p.id === ancre);
    if (evenement.shiftKey && j >= 0) {
      for (let k = Math.min(i, j); k <= Math.max(i, j); k++) pages[k].choisie = true;
    } else {
      page.choisie = !page.choisie;
      ancre = page.id;
    }
    rendre();
  }

  function pivoter(angle) {
    for (const p of choisies()) p.rotation = (p.rotation + angle + 360) % 360;
    rendre();
  }

  function retirer(retiree) {
    for (const p of choisies()) p.retiree = retiree;
    rendre();
  }

  // Décale chaque page choisie d'un rang ; un bloc arrivé au bord ne se chevauche pas.
  function decaler(sens) {
    const ordre = sens < 0 ? pages.keys() : [...pages.keys()].reverse();
    for (const i of ordre) {
      const k = i + sens;
      if (pages[i].choisie && pages[k] && !pages[k].choisie) [pages[i], pages[k]] = [pages[k], pages[i]];
    }
    rendre();
  }

  // Déposer une page sur une autre : elle prend sa place. Une page choisie emmène toute la sélection.
  function deposerSur(cible) {
    const source = pages.find((p) => p.id === glissee);
    if (!source || source === cible) return;
    const lot = source.choisie ? choisies() : [source];
    if (lot.includes(cible)) return;
    const versLaFin = pages.indexOf(source) < pages.indexOf(cible);
    pages = pages.filter((p) => !lot.includes(p));
    pages.splice(pages.indexOf(cible) + (versLaFin ? 1 : 0), 0, ...lot);
    rendre();
  }

  function creerCarte(page) {
    const fichier = fichierDe(page);
    const carte = document.createElement("button");
    carte.type = "button";
    carte.className = "pdf-page";
    carte.draggable = true;
    const cadre = document.createElement("span");
    cadre.className = "pdf-vignette";
    const img = document.createElement("img");
    img.loading = "lazy";
    img.alt = "";
    img.draggable = false;
    img.src = `${API_BASE}/edition-pdf/vignette?${new URLSearchParams({ chemin_pdf: fichier.chemin, page: page.page })}`;
    cadre.append(img);
    const legende = document.createElement("span");
    legende.className = "pdf-legende";
    const etat = document.createElement("span");
    etat.className = "pdf-etat";
    carte.append(cadre, legende, etat);
    carte.addEventListener("click", (e) => choisir(page, e));
    carte.addEventListener("dragstart", (e) => { glissee = page.id; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(page.id)); });
    carte.addEventListener("dragend", () => { glissee = null; });
    carte.addEventListener("dragover", (e) => { if (glissee !== null) e.preventDefault(); });
    carte.addEventListener("drop", (e) => { e.preventDefault(); e.stopPropagation(); deposerSur(page); });
    return carte;
  }

  // ── Rendu ─────────────────────────────────────────────────────────────────

  function rendreFichiers() {
    $("pdf-fichiers").replaceChildren(...fichiers.map((f) => {
      const ligne = document.createElement("li");
      const nom = document.createElement("span");
      nom.className = "pdf-fichier-nom";
      nom.textContent = f.nom;
      nom.title = f.chemin;
      const infos = document.createElement("span");
      infos.className = "aide";
      infos.textContent = `${pluriel(f.nbPages, "page")} · ${poids(f.octets)}`;
      const oter = bouton("Retirer de l'établi", () => retirerFichier(f.id));
      oter.setAttribute("aria-label", `Retirer ${f.nom} de l'établi`);
      ligne.append(nom, infos, oter);
      return ligne;
    }));
  }

  function rendrePages() {
    const grille = $("pdf-grille");
    const focus = document.activeElement;
    for (const id of [...cartes.keys()]) if (!pages.some((p) => p.id === id)) cartes.delete(id);
    grille.replaceChildren(...pages.map((p, i) => {
      if (!cartes.has(p.id)) cartes.set(p.id, creerCarte(p));
      const carte = cartes.get(p.id);
      const nom = fichierDe(p).nom;
      carte.classList.toggle("est-choisie", p.choisie);
      carte.classList.toggle("est-retiree", p.retiree);
      carte.setAttribute("aria-pressed", String(p.choisie));
      carte.setAttribute("aria-label", `Position ${i + 1} : ${nom}, page ${p.page}`
        + (p.rotation ? `, pivotée de ${p.rotation} degrés` : "") + (p.retiree ? ", retirée" : ""));
      carte.title = `${nom} · page ${p.page}`;
      carte.querySelector("img").style.transform = p.rotation ? `rotate(${p.rotation}deg)` : "";
      carte.querySelector(".pdf-legende").textContent = `${i + 1}. ${nom} · p. ${p.page}`;
      carte.querySelector(".pdf-etat").textContent = p.retiree ? "Retirée" : "";
      return carte;
    }));
    if (focus && grille.contains(focus)) focus.focus({ preventScroll: true });
  }

  function majEtat() {
    const n = gardees().length;
    const s = choisies().length;
    const retirees = pages.length - n;
    $("pdf-vide").hidden = fichiers.length > 0;
    for (const id of ["pdf-carte-pages", "pdf-carte-sortie"]) $(id).hidden = fichiers.length === 0;
    $("pdf-vider").hidden = fichiers.length === 0;
    $("pdf-resume").textContent = `${pluriel(n, "page")} dans le nouveau PDF`
      + (retirees ? ` · ${pluriel(retirees, "retirée")}` : "") + (s ? ` · ${pluriel(s, "choisie")}` : "");
    for (const b of document.querySelectorAll("#pdf-outils [data-pdf-selection]")) b.disabled = s === 0;
    $("pdf-enregistrer").disabled = occupe || n === 0;
    $("pdf-extraire").disabled = occupe || !choisies().some((p) => !p.retiree);
  }

  function rendreResultats() {
    $("pdf-carte-resultats").hidden = resultats.length === 0;
    $("pdf-resultats").replaceChildren(...resultats.map((r) => {
      const ligne = document.createElement("li");
      const nom = document.createElement("span");
      nom.className = "pdf-fichier-nom";
      nom.textContent = r.nom;
      nom.title = r.chemin;
      const infos = document.createElement("span");
      infos.className = "aide";
      infos.textContent = [pluriel(r.nb_pages, "page"), poids(r.taille_octets),
        r.protege ? "protégé par mot de passe" : "",
        r.compression === "appliquee" ? "compressé" : "",
        r.compression === "sans_effet" ? "compression sans gain : version normale écrite" : ""].filter(Boolean).join(" · ");
      const actions = [bouton("Télécharger", () => telechargerFichier(r.chemin).catch((e) => dire(e.message, true)), "ds-btn--primary")];
      // Un PDF protégé ne se rouvre ni ne se traduit ici : inutile de le proposer.
      if (!r.protege) {
        actions.push(bouton("Reprendre sur l'établi", () => { vider(); poserChemin(r.chemin); }));
        actions.push(bouton("Traduire", () => {
          document.dispatchEvent(new CustomEvent("ajouter-au-lot", { detail: r.chemin }));
          activerModule("import");
        }));
      }
      ligne.append(nom, infos, ...actions);
      return ligne;
    }));
  }

  function rendre() {
    rendreFichiers();
    rendrePages();
    majEtat();
  }

  // ── Écriture ──────────────────────────────────────────────────────────────

  async function ecrire(liste, nom) {
    const motDePasse = $("pdf-mdp").value;
    if (motDePasse !== $("pdf-mdp2").value) return dire("Les deux mots de passe diffèrent.", true);
    occupe = true;
    majEtat();
    dire("Écriture du PDF…");
    try {
      const metadonnees = Object.fromEntries(CHAMPS_META.map((c) => [c, $(`pdf-meta-${c}`).value]));
      const r = await apiPost("/edition-pdf", {
        pages: liste.map((p) => ({ chemin: fichierDe(p).chemin, page: p.page, rotation: p.rotation })),
        nom, compresser: $("pdf-compresser").checked, mot_de_passe: motDePasse, metadonnees,
      }, DELAI_ECRITURE_MS);
      // Un serveur resté sur l'ancien code ignore les options sans rien dire : ne jamais annoncer une protection absente.
      if (!("protege" in r)) {
        return dire(`Le serveur n'est pas à jour : ${r.nom} a été écrit sans rotation, compression, mot de passe ni métadonnées. Relancez le serveur.`, true);
      }
      resultats.unshift(r);
      $("pdf-mdp").value = $("pdf-mdp2").value = "";
      rendreResultats();
      dire(`${r.nom} écrit à côté du fichier de sa première page. Les originaux sont intacts.`);
    } catch (e) {
      dire(e.message, true);
    } finally {
      occupe = false;
      majEtat();
    }
  }

  // ── Mise en place ─────────────────────────────────────────────────────────

  $("pdf-parcourir").addEventListener("click", () => $("pdf-entree").click());
  $("pdf-entree").addEventListener("change", (e) => { const f = [...e.target.files]; e.target.value = ""; envoyer(f); });
  const depot = $("pdf-depot");
  // Seuls des fichiers venus du Finder : une page déplacée dans la grille n'en est pas un.
  const porteDesFichiers = (e) => e.dataTransfer.types.includes("Files");
  depot.addEventListener("dragover", (e) => { if (porteDesFichiers(e)) { e.preventDefault(); depot.classList.add("is-survol"); } });
  depot.addEventListener("dragleave", () => depot.classList.remove("is-survol"));
  depot.addEventListener("drop", (e) => {
    e.preventDefault();
    e.stopPropagation();
    depot.classList.remove("is-survol");
    envoyer([...e.dataTransfer.files]);
  });
  $("pdf-chemin-ajouter").addEventListener("click", () => {
    const chemin = $("pdf-chemin").value.trim();
    if (chemin) poserChemin(chemin);
  });
  $("pdf-vider").addEventListener("click", vider);
  $("pdf-tout").addEventListener("click", () => { pages.forEach((p) => { p.choisie = true; }); rendre(); });
  $("pdf-rien").addEventListener("click", () => { pages.forEach((p) => { p.choisie = false; }); rendre(); });
  $("pdf-gauche").addEventListener("click", () => pivoter(-90));
  $("pdf-droite").addEventListener("click", () => pivoter(90));
  $("pdf-avant").addEventListener("click", () => decaler(-1));
  $("pdf-apres").addEventListener("click", () => decaler(1));
  $("pdf-retirer").addEventListener("click", () => retirer(true));
  $("pdf-retablir").addEventListener("click", () => retirer(false));
  $("pdf-enregistrer").addEventListener("click", () => ecrire(gardees(), $("pdf-nom").value));
  $("pdf-extraire").addEventListener("click", () => {
    const nom = $("pdf-nom").value.replace(/_modifie$/, "");
    ecrire(choisies().filter((p) => !p.retiree), nom ? `${nom}_extrait` : "");
  });
  $("pdf-meta-vider").addEventListener("click", () => {
    metaSaisie = true;
    for (const c of CHAMPS_META) $(`pdf-meta-${c}`).value = "";
  });
  for (const c of CHAMPS_META) $(`pdf-meta-${c}`).addEventListener("input", () => { metaSaisie = true; });
  // Habillage « planche » : le document ouvert arrive sur un établi vide, jamais au milieu d'un travail.
  document.addEventListener("planche-pdf", (e) => { if (!fichiers.length) poserChemin(e.detail); });
  rendre();
})();
