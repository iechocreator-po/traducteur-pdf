/**
 * Gestion des glossaires (onglet « Glossaire », épopée E18) : la mécanique des listes de Castellana. Les glossaires à
 * gauche (général, « Mes glossaires », documents), le choisi à droite : renommer, dupliquer, supprimer, créer.
 * Le partage entre utilisateurs est à venir.
 *
 * Ce fichier ne fait que choisir et gérer ; les termes sont édités par glossaire-document.js (évènement
 * "glossaire-choisi"), le général compris. Aucune règle ici : /api/glossaires décide.
 */
(function () {
  const GENERAL = "general";
  let choisi = GENERAL;           // "general", "modele:<nom>" ou le chemin d'un document
  let listes = { nb_general: 0, modeles: [], documents: {} };
  let documents = new Map();      // chemin → {chemin, langueSource, langueCible, modele}
  let externe = null;             // document ouvert d'ailleurs, pas encore dans la Bibliothèque ni le lot

  const erreur = (t) => { $("gl-erreur").textContent = t || ""; };
  const modele = (id) => listes.modeles.find((m) => m.id === id);
  const pluriel = (n) => `${n} terme${n > 1 ? "s" : ""}`;

  // Documents proposés : la Bibliothèque (avec SES langues et son modèle), puis le lot (menus de l'Accueil).
  async function lireDocuments() {
    const liste = new Map();
    try {
      for (const d of (await apiGet("/bibliotheque")).documents) {
        if (d.chemin_source && !liste.has(d.chemin_source)) {
          liste.set(d.chemin_source, {
            chemin: d.chemin_source, langueSource: d.langue_source, langueCible: d.langue_cible, modele: d.modele,
          });
        }
      }
    } catch { /* backend absent : on garde ce qu'on a */ }
    for (const item of window.__lotItems?.() || []) {
      if (!liste.has(item.chemin)) {
        liste.set(item.chemin, {
          chemin: item.chemin, langueSource: $("langue-source").value, langueCible: $("langue-cible").value,
          modele: $("modele").value,
        });
      }
    }
    if (externe && !liste.has(externe.chemin)) liste.set(externe.chemin, externe);
    return liste;
  }

  async function rafraichir() {
    if ($("module-glossaire").hidden) return;
    documents = await lireDocuments();
    try {
      listes = await apiGet("/glossaires", API_TIMEOUT_LONG_MS);
      erreur("");
    } catch {
      erreur("Serveur local injoignable : la liste des glossaires n'a pas pu être lue.");
    }
    rendre();
    if (choisi === GENERAL) document.dispatchEvent(new CustomEvent("glossaire-choisi", { detail: cible() }));
  }

  // ── Rendu ───────────────────────────────────────────────────────────────────

  function ligneRail(id, nom, compte, titre, attente) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "gl-item";
    b.dataset.gl = id;
    b.title = titre || nom;
    if (id === choisi) b.setAttribute("aria-current", "true");
    const texte = document.createElement("span");
    texte.className = "gl-nom";
    texte.textContent = nom;
    const n = document.createElement("span");
    n.className = "gl-compte";
    n.textContent = compte;
    b.append(texte, n);
    if (attente) {
      b.appendChild(Object.assign(document.createElement("span"),
        { className: "gl-attente", textContent: `+${attente}`, title: `${attente} à valider` }));
    }
    return b;
  }

  function rendreRail() {
    const titre = (t) => Object.assign(document.createElement("h4"), { textContent: t });
    const nouveau = Object.assign(document.createElement("button"),
      { type: "button", className: "gl-item gl-nouveau", textContent: "+ Nouveau glossaire" });
    nouveau.dataset.action = "nouveau";
    // Les documents qui ont déjà des termes d'abord.
    const docs = [...documents.keys()]
      .map((chemin) => ({ chemin, ...(listes.documents[chemin] || { nb_termes: 0, a_valider: 0 }) }))
      .sort((a, b) => Number(b.nb_termes + b.a_valider > 0) - Number(a.nb_termes + a.a_valider > 0));
    $("gl-rail").replaceChildren(
      ligneRail(GENERAL, "Général", listes.nb_general, "Appliqué à toutes les traductions"),
      titre("Mes glossaires"),
      ...listes.modeles.map((m) => ligneRail(m.id, m.nom, m.nb_termes)),
      nouveau,
      titre("Documents"),
      ...docs.map((d) => ligneRail(d.chemin, nomFichier(d.chemin), d.nb_termes || (d.a_valider ? "" : "—"), d.chemin, d.a_valider)),
    );
    if (!docs.length) {
      $("gl-rail").appendChild(Object.assign(document.createElement("p"),
        { className: "aide", textContent: "Aucun document pour l'instant." }));
    }
  }

  function rendre() {
    rendreRail();
    const general = choisi === GENERAL;
    const nomme = modele(choisi);
    $("gloss-carte").hidden = false;
    $("gloss-titre").textContent = general ? "Glossaire général" : nomme ? nomme.nom : nomFichier(choisi);
    $("gloss-titre").title = general || nomme ? "" : choisi;
    $("gl-genre").textContent = general ? "Toutes les traductions" : nomme ? "Mon glossaire" : "Glossaire d'un document";
    $("gl-renommer").hidden = !nomme;
    $("gl-supprimer").hidden = !nomme;
    $("gl-dupliquer").textContent = nomme ? "Dupliquer" : "Copier dans mes glossaires";
  }

  // Ce que l'éditeur de termes doit ouvrir.
  function cible() {
    if (choisi === GENERAL) return { chemin: GENERAL, nom: "Glossaire général", nomme: true, general: true };
    const nomme = modele(choisi);
    if (nomme) return { chemin: nomme.id, nom: nomme.nom, nomme: true };
    return documents.get(choisi) || null;
  }

  function choisir(id) {
    choisi = id;
    erreur("");
    rendre();
    document.dispatchEvent(new CustomEvent("glossaire-choisi", { detail: cible() }));
  }

  // Ouverture depuis l'Accueil, le Parcours ou la Bibliothèque.
  async function ouvrirDocument(doc) {
    externe = { ...doc };
    documents.set(doc.chemin, externe);
    choisi = doc.chemin;
    rendre();
    document.dispatchEvent(new CustomEvent("glossaire-choisi", { detail: externe }));
    activerModule("glossaire");
  }

  // ── Actions ─────────────────────────────────────────────────────────────────

  async function envoyer(methode, corps, requete = "") {
    const rep = await fetch(`${API_BASE}/glossaires${requete}`, {
      method: methode,
      headers: corps ? { "Content-Type": "application/json" } : {},
      body: corps ? JSON.stringify(corps) : undefined,
    });
    const data = await rep.json().catch(() => ({}));
    if (!rep.ok) throw new ErreurApi(rep.status, data);
    return data;
  }

  async function agir(action) {
    erreur("");
    try {
      const id = await action();
      if (!id) return;
      await rafraichir();
      choisir(id);
    } catch (e) {
      erreur(e.message);
    }
  }

  const copier = () => agir(async () => {
    const depuis = choisi === GENERAL || modele(choisi) ? choisi : `document:${choisi}`;
    return (await envoyer("POST", { depuis })).id;
  });

  const renommer = () => agir(async () => {
    const actuel = modele(choisi).nom;
    const nom = window.prompt("Nouveau nom du glossaire", actuel);
    if (!nom || !nom.trim() || nom.trim() === actuel) return null;
    return (await envoyer("PATCH", { id: choisi, nom })).id;
  });

  const supprimer = () => agir(async () => {
    const m = modele(choisi);
    if (!window.confirm(`Supprimer le glossaire « ${m.nom} » (${pluriel(m.nb_termes)}) ?\n\nCette action est définitive.`)) return null;
    await envoyer("DELETE", null, `?${new URLSearchParams({ id: m.id })}`);
    return GENERAL;
  });

  // ── Création (dialogue « Nouveau glossaire ») ───────────────────────────────

  const depart = () => document.querySelector('[name="gl-depart"]:checked').value;
  const dialogueErreur = (t) => { $("gl-dlg-erreur").textContent = t || ""; };

  function majDepart() {
    for (const zone of document.querySelectorAll("[data-gl-zone]")) zone.hidden = zone.dataset.glZone !== depart();
    dialogueErreur("");
  }

  function ouvrirCreation() {
    $("gl-dlg-form").reset();
    const select = $("gl-dlg-copie");
    select.replaceChildren(new Option(`Général (${listes.nb_general})`, GENERAL));
    for (const m of listes.modeles) select.add(new Option(`${m.nom} (${m.nb_termes})`, m.id));
    for (const [chemin, r] of Object.entries(listes.documents)) {
      if (r.nb_termes) select.add(new Option(`${nomFichier(chemin)} (${r.nb_termes})`, `document:${chemin}`));
    }
    majDepart();
    $("gl-dialogue").showModal();
    $("gl-dlg-nom").focus();
  }

  async function creer(e) {
    e.preventDefault();
    const source = depart();
    const fichier = $("gl-dlg-fichier").files[0];
    let nom = $("gl-dlg-nom").value.trim();
    let contenu = null;
    let format = "liste";
    try {
      if (source === "liste") {
        contenu = $("gl-dlg-liste").value;
        if (!contenu.trim()) throw new Error("Collez au moins un terme.");
      } else if (source === "fichier") {
        if (!fichier) throw new Error("Choisissez un fichier .json ou .csv.");
        contenu = await fichier.text();
        format = fichier.name.toLowerCase().endsWith(".json") ? "json" : "csv";
        if (!nom) nom = fichier.name.replace(/(\.glossaire)?\.(json|csv)$/i, "");
      }
      const cree = await envoyer("POST", { nom: nom || null, depuis: source === "copie" ? $("gl-dlg-copie").value : null });
      if (contenu !== null) {
        const rep = await fetch(`${API_BASE}/glossaire-document/import`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ chemin_source: cree.id, contenu, format }),
        });
        if (!rep.ok) {
          // Rien à moitié : un import refusé ne laisse pas un glossaire vide derrière lui.
          await envoyer("DELETE", null, `?${new URLSearchParams({ id: cree.id })}`);
          throw new ErreurApi(rep.status, await rep.json().catch(() => ({})));
        }
      }
      $("gl-dialogue").close();
      await rafraichir();
      choisir(cree.id);
    } catch (err) {
      dialogueErreur(err.message);
    }
  }

  // ── Écouteurs ───────────────────────────────────────────────────────────────

  $("gl-rail").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.action === "nouveau") ouvrirCreation(); else choisir(b.dataset.gl);
  });
  $("gl-renommer").addEventListener("click", renommer);
  $("gl-dupliquer").addEventListener("click", copier);
  $("gl-supprimer").addEventListener("click", supprimer);
  $("gl-dlg-form").addEventListener("submit", creer);
  $("gl-dlg-annuler").addEventListener("click", () => $("gl-dialogue").close());
  $("gl-dlg-departs").addEventListener("change", majDepart);

  let docBibliotheque = null;
  document.addEventListener("doc-actif", (e) => { docBibliotheque = e.detail; });
  $("doc-glossaire").addEventListener("click", () => {
    const d = docBibliotheque;
    // Les options suivent le DOCUMENT (langues et modèle de sa traduction), jamais les menus.
    if (d) ouvrirDocument({ chemin: d.chemin_source, langueSource: d.langue_source, langueCible: d.langue_cible, modele: d.modele });
  });
  document.addEventListener("ouvrir-glossaire", (e) => ouvrirDocument(e.detail));
  document.addEventListener("module-affiche", (e) => { if (e.detail === "glossaire") rafraichir(); });
  document.addEventListener("flags-charges", rafraichir);
  document.addEventListener("glossaire-change", rafraichir);   // les comptes du rail suivent les saisies
})();
