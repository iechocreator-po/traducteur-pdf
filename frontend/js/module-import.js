// Module A — « Nouveau document » : lot multi-fichiers.
// Ajout par chemin → analyse auto → lancement en lot (file séquentielle côté
// backend : un seul job Ollama à la fois, progression individuelle par fichier).

(() => {
  // {id, chemin, type, stage: analyse|pret|probleme|termine|erreur,
  //  qualite, eta, chapitres, recommandation, jobId, statutJob, pct, sections,
  //  listeChapitres, chapitresCoches, chapitresOuverts, chapitresChargement}
  let lot = [];

  const elListe = $("liste-lot");

  // ── Ajout au lot ────────────────────────────────────────────────────────────


  function ajouterAuLot(chemin, lancerAuto = false, reglagesFiges = null) {
    chemin = (chemin || "").trim();
    if (!chemin) { alert("Indique le chemin absolu d'un fichier .pdf ou .md."); return; }
    const existant = lot.find(f => f.chemin === chemin);
    if (existant) {   // déjà présent — silencieux (multi-ajout) ; mais on honore une demande d'enchaînement
      if (lancerAuto) { existant.lancerAuto = true; existant.reglagesFiges = reglagesFiges; if (itemLancable(existant)) lancerLot([existant.id]); }
      return;
    }

    const item = {
      id: `f${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
      chemin,
      type: estMarkdown(chemin) ? "MD" : "PDF",
      stage: "analyse",
      qualite: null, eta: null, chapitres: null, recommandation: null,
      jobId: null, statutJob: null, pct: 0, sections: "",
      listeChapitres: null, chapitresCoches: null, chapitresDejaTraduits: null,
      chapitresOuverts: false, chapitresChargement: false,
      lancerAuto,   // enchaînement scan → traduction : lancer ce fichier dès qu'il est prêt
      reglagesFiges,   // { langue_source, langue_cible, modele } du lancement du scan ; null = menus du lot
    };
    lot.push(item);
    rendreLot();
    analyserItem(item);
    chargerGlossaire(item);
  }

  // ── Glossaire du document (E18), choisi AVANT la traduction ─────────────────
  // Temps estimé par modèle : en arrière-plan, l'analyse ne l'attend pas ; inconnu = rien d'affiché.
  async function chargerDurees(item) {
    try {
      item.durees = (await apiGet(`/stats/durees?${new URLSearchParams({ chemin_source: item.chemin })}`, API_TIMEOUT_LONG_MS)).durees;
    } catch {
      item.durees = null;
    }
    rendreLot();
  }

  async function chargerGlossaire(item) {
    const q = new URLSearchParams({ chemin_source: item.chemin });
    try {
      const [g, r, enAttente] = await Promise.all([
        apiGet(`/glossaire-document?${q}`, API_TIMEOUT_LONG_MS),
        apiGet(`/glossaire-document/reutilisables?${q}`),
        glossairesAValider(item.chemin),
      ]);
      const attente = g.termes.filter((t) => t.statut === "a_valider").length;
      item.glossaire = {
        nb: g.termes.length - attente, attente, enAttente,
        sources: r.sources.filter((s) => s.genre !== "general"),   // le général s'applique déjà à tous
      };
    } catch {
      item.glossaire = null;   // inconnu : « — », jamais 0
    }
    rendreLot();
  }

  async function reprendreGlossaire(item, depuis, nom) {
    try {
      const r = await apiPost("/glossaire-document/import", {
        chemin_source: item.chemin, mode: "ajouter", depuis,
        langue_source: item.reglagesFiges?.langue_source || $("langue-source").value,
        langue_cible: item.reglagesFiges?.langue_cible || $("langue-cible").value,
      });
      noterGlossaireRepris(item.chemin, nom);
      item.glossaireMessage = `« ${nom} » : ${r.ajoutes} terme(s) repris` + (r.doublons ? `, ${r.doublons} déjà présent(s)` : "");
    } catch (e) {
      item.glossaireMessage = `❌ ${e.message}`;
    }
    await chargerGlossaire(item);
  }

  function rendreGlossaire(item) {
    const g = item.glossaire;
    const ouvrirGlossaireDe = (chemin) => document.dispatchEvent(new CustomEvent("ouvrir-glossaire", { detail: {
      chemin,
      langueSource: item.reglagesFiges?.langue_source || $("langue-source").value,
      langueCible: item.reglagesFiges?.langue_cible || $("langue-cible").value,
      modele: item.reglagesFiges?.modele || $("modele").value,
    } }));
    const ligne = document.createElement("div");
    ligne.className = "lot-glossaire";

    const resume = document.createElement("span");
    ligne.appendChild(icone("glossaire", g ? etatGlossaire(g.nb, g.attente) : "repos"));
    resume.textContent = !g ? "Glossaire : —"
      : `Glossaire : ${libelleGlossairesRepris(item.chemin, g.nb)}${g.nb} terme(s) propre(s) à ce document` + (g.attente ? `, ${g.attente} à valider` : "");
    ligne.appendChild(resume);

    // Toujours les deux : réutiliser un glossaire existant, ou créer celui du document (dans l'onglet Glossaire).
    if (g) {
      const choix = document.createElement("select");
      choix.className = "ds-select";
      choix.setAttribute("aria-label", `Réutiliser un glossaire pour ${nomFichier(item.chemin)}`);
      remplirChoixGlossaire(choix, g.sources, g.enAttente);
      choix.addEventListener("change", async () => {
        try {
          const nom = choix.selectedOptions[0]?.dataset.nom;
          const depuis = await sourceGlossaireChoisie(choix);
          if (depuis) await reprendreGlossaire(item, depuis, nom);
        } catch (e) {
          item.glossaireMessage = `❌ ${e.message}`;
          rendreLot();
        }
      });
      ligne.appendChild(choix);
    }

    const modifier = document.createElement("button");
    modifier.type = "button";
    modifier.className = "ds-btn ds-btn--sm";
    modifier.textContent = g && g.nb + g.attente > 0 ? "Modifier le glossaire" : "Créer un glossaire";
    modifier.addEventListener("click", () => ouvrirGlossaireDe(item.chemin));
    ligne.appendChild(modifier);

    if (item.glossaireMessage) {
      const message = document.createElement("span");
      message.className = "aide";
      message.setAttribute("role", "status");
      message.textContent = item.glossaireMessage;
      ligne.appendChild(message);
    }
    return ligne;
  }

  // Retour sur l'Accueil : les glossaires ont pu changer dans l'onglet Glossaire.
  document.addEventListener("module-affiche", (e) => {
    if (e.detail === "import") lot.filter((f) => ["analyse", "pret", "probleme"].includes(f.stage)).forEach(chargerGlossaire);
  });

  // ── Upload navigateur (Parcourir + glisser-déposer) ─────────────────────────
  // Le navigateur ne révèle jamais le chemin disque d'un fichier : on envoie ses
  // octets à /api/upload, qui retourne un chemin serveur réinjecté dans le lot.

  async function televerser(file) {
    const statut = $("import-upload-statut");
    statut.textContent = `⏳ Envoi de ${file.name}…`;
    const form = new FormData();
    form.append("fichier", file);
    try {
      const rep = await fetch(`${API_BASE}/upload`, { method: "POST", body: form });
      const data = await rep.json().catch(() => ({}));
      if (!rep.ok) throw new Error(data.detail || `Erreur HTTP ${rep.status}`);
      statut.textContent = "";
      ajouterAuLot(data.chemin);
    } catch (e) {
      statut.textContent = `❌ ${file.name} : ${e.message}`;
    }
  }

  async function televerserPlusieurs(fileList) {
    for (const file of fileList) {
      const nom = file.name.toLowerCase();
      if (!nom.endsWith(".pdf") && !nom.endsWith(".md") && !nom.endsWith(".markdown")) {
        $("import-upload-statut").textContent = `❌ ${file.name} : seuls .pdf et .md sont acceptés.`;
        continue;
      }
      await televerser(file);
    }
  }

  async function analyserItem(item) {
    try {
      if (item.type === "MD") {
        // Pas d'analyse LLM pour un Markdown : comptage des chapitres suffit
        const data = await apiPost("/chapitres", corpsSource(item.chemin), API_TIMEOUT_LONG_MS);
        item.qualite = "Markdown";
        item.eta = null;
        item.chapitres = data.chapitres.length;
        // La liste complète est déjà là : le sélecteur de chapitres n'aura pas
        // à la re-demander (contrairement aux PDF, chargés à l'ouverture).
        initSelectionChapitres(item, data.chapitres);
        item.stage = "pret";
        chargerDurees(item);
      } else {
        const data = await apiPost("/analyser", {
          chemin_pdf: item.chemin,
          modele_ollama: $("modele").value || "llama3.1",
        }, API_TIMEOUT_LONG_MS);
        // Sans texte extractible, le backend renvoie 0 chapitre et 0 s : rien n'a été
        // mesuré, on n'affiche donc ni « ≈ 0:00 » ni « aucun titre » (piège 14).
        item.chapitres = data.texte_extractible ? data.nb_chapitres : null;
        item.eta = data.texte_extractible ? data.estimation_temps_secondes : null;
        item.recommandation = data.recommandation;
        item.nature = data.nature_source || null;
        // Créé une seule fois : le lot est redessiné souvent, la mesure ne doit pas repartir.
        if (item.nature) item.redressement = blocRedressement(item.chemin);
        if (data.texte_extractible) {
          item.qualite = data.analyse_modele === false ? "Non vérifiée"
            : data.avertissements.length ? "Correcte" : "Excellente";
          item.stage = "pret";
          chargerDurees(item);
        } else {
          item.qualite = "Problème";
          item.stage = "probleme";
        }
      }
    } catch (e) {
      item.stage = "erreur";
      item.recommandation = String(e.message || e);
    }
    rendreLot();
    // Enchaînement demandé (scan → traduction) : lance CE fichier seulement, pas le reste du lot.
    if (item.lancerAuto && itemLancable(item)) { item.lancerAuto = false; lancerLot([item.id]); }
  }

  // ── Sélection fine des chapitres à traduire ─────────────────────────────────
  // Tout coché (défaut) → traduction complète classique (cache et reprise
  // intacts) : chapitres_selectionnes n'est envoyé au backend QUE pour une
  // sélection partielle (mode « ajout » par chapitres). Pour un PDF, la liste
  // n'est chargée qu'à l'ouverture du sélecteur — l'extraction peut être longue
  // pour un PDF sans signets.

  function initSelectionChapitres(item, chapitres) {
    item.listeChapitres = chapitres;
    const deja = item.chapitresDejaTraduits || new Set();
    // Par défaut, coche uniquement les chapitres PAS encore traduits (pour un
    // document neuf, deja est vide → tout est coché comme avant).
    item.chapitresCoches = new Set(chapitres.map(c => c.index).filter(i => !deja.has(i)));
  }

  function chapitresRestants(item) {
    const deja = item.chapitresDejaTraduits || new Set();
    return item.listeChapitres == null ? null
      : item.listeChapitres.filter(c => !deja.has(c.index)).length;
  }

  function selectionPartielle(item) {
    return item.listeChapitres != null
      && item.chapitresCoches.size > 0
      && item.chapitresCoches.size < item.listeChapitres.length;
  }

  // Aucun titre détecté (ex. Markdown sorti du Scan multi-colonnes) : le moteur en fait un chapitre implicite
  // « Document entier ». Il n'y a donc rien à cocher, et ce n'est pas « aucun chapitre coché ».
  function sansChapitres(item) {
    return item.listeChapitres != null && item.listeChapitres.length === 0;
  }

  // Un fichier dont tous les chapitres sont décochés est exclu du lancement.
  function itemLancable(item) {
    if (item.stage !== "pret") return false;
    return item.listeChapitres == null || sansChapitres(item) || item.chapitresCoches.size > 0;
  }

  async function chargerChapitresItem(item) {
    item.chapitresChargement = true;
    rendreLot();
    try {
      // Les index cochés n'ont de sens qu'avec CET extracteur : il est figé sur le
      // fichier et réutilisé au lancement, même si le menu change entre-temps (piège 2).
      const extracteur = $("extracteur-pdf").value;
      const data = await apiPost("/chapitres", corpsSource(item.chemin, {
        extracteur_pdf: extracteur,
      }), API_TIMEOUT_LONG_MS);
      item.extracteurChapitres = extracteur;
      initSelectionChapitres(item, data.chapitres);
      // Renseigne le compte (le sélecteur n'est rendu que si chapitres > 0),
      // utile quand on arrive par « ➕ Chapitres » sans passer par l'analyse.
      if (item.chapitres == null) item.chapitres = data.chapitres.length;
    } catch (e) {
      item.chapitresOuverts = false;
      alert(`Impossible de lister les chapitres : ${e.message}`);
    }
    item.chapitresChargement = false;
    rendreLot();
  }

  // ── Lancement du lot ────────────────────────────────────────────────────────

  let lancementEnCours = false;

  async function lancerLot(ids = null) {   // ids : restreint le lancement à ces fichiers (enchaînement auto)
    const btn = $("bouton-lancer-lot");
    // Verrou synchrone AVANT le premier await : un double clic pendant /health
    // lançait deux fois le même lot (l'idempotence backend n'est posée qu'après le preflight).
    if (lancementEnCours) return;
    lancementEnCours = true;
    const libelle = btn.textContent;
    btn.disabled = true;
    btn.textContent = "⏳ Lancement…";
    const prets = (await exigerSante())
      ? lot.filter(f => itemLancable(f) && (!ids || ids.includes(f.id)))
      : [];
    if (prets.length === 0) {
      lancementEnCours = false;
      btn.textContent = libelle;
      rendreLot();
      return;
    }

    const lances = [];
    for (const item of prets) {
      // Réglages figés : pour l'enchaînement automatique seulement. Un clic sur « Lancer » suit les menus affichés,
      // comme « Planifier », y compris après un enchaînement raté (Ollama arrêté à la fin du scan).
      const figes = ids ? item.reglagesFiges : null;
      item.refus = null;
      try {
        const data = await apiPost("/translate", corpsSource(item.chemin, {
          langue_source: figes?.langue_source || $("langue-source").value,
          langue_cible: figes?.langue_cible || $("langue-cible").value,
          modele_ollama: figes?.modele || $("modele").value,
          extracteur_pdf: item.extracteurChapitres || $("extracteur-pdf").value,
          estimation_temps_total: dureeDuModele(item.durees, figes?.modele || $("modele").value) ?? item.eta ?? null,
          // La qualité observée à l'analyse suit le document dans le registre :
          // sans ça elle mourait avec le lot en mémoire (feature 320).
          qualite: item.qualite ?? null,
          ...(selectionPartielle(item)
            ? { chapitres_selectionnes: [...item.chapitresCoches].sort((a, b) => a - b) }
            : {}),
        }), API_TIMEOUT_LONG_MS);
        item.jobId = data.job_id;
        item.cheminSortie = data.chemin_sortie;  // Nécessaire pour la pause après redémarrage
        lances.push(item.id);
      } catch (e) {
        // Avec un choix de chapitres, le fichier reste prêt : le refus peut demander de le changer,
        // et « Erreur » retirerait les cases à cocher.
        if (selectionPartielle(item)) {
          item.refus = String(e.message || e);
          item.chapitresOuverts = true;
        } else {
          item.stage = "erreur";
          item.recommandation = String(e.message || e);
        }
      }
    }
    // Les fichiers lancés QUITTENT le lot : ils sont désormais suivis dans
    // « Vos traductions » (plus de doublon lot ↔ Vos traductions).
    lot = lot.filter(f => !lances.includes(f.id));
    lancementEnCours = false;
    btn.disabled = false;
    btn.textContent = libelle;
    rendreLot();
    // Demande à « Vos traductions » de se rafraîchir immédiatement.
    document.dispatchEvent(new CustomEvent("traductions-relancer"));
  }

  // ── Planification du lot ────────────────────────────────────────────────────

  let planificationEnCours = false;

  async function planifierLot() {
    // Même filtre que « Lancer » : un fichier réglé sur « Aucun » chapitre n'est pas planifié.
    const prets = lot.filter(itemLancable);
    if (prets.length === 0) { alert("Aucun fichier prêt à planifier."); return; }
    if (!$("plan-heure").value) { alert("Choisis la date et l'heure d'exécution."); return; }
    if (planificationEnCours) return;  // double clic → deux lots identiques planifiés
    planificationEnCours = true;
    const btn = $("bouton-planifier");
    if (btn) btn.disabled = true;
    // Sélection partielle et extracteur de la liste, par fichier : sans eux, chaque fichier
    // était planifié EN ENTIER, quels que soient les chapitres cochés.
    const chapitresParChemin = {};
    const extracteursParChemin = {};
    for (const f of prets) {
      if (selectionPartielle(f)) chapitresParChemin[f.chemin] = [...f.chapitresCoches].sort((a, b) => a - b);
      if (f.extracteurChapitres) extracteursParChemin[f.chemin] = f.extracteurChapitres;
    }
    try {
      const data = await apiPost("/schedule/batch", {
        chemins: prets.map(f => f.chemin),
        executer_a: new Date($("plan-heure").value).toISOString(),
        langue_source: $("langue-source").value,
        langue_cible: $("langue-cible").value,
        modele_ollama: $("modele").value,
        extracteur_pdf: $("extracteur-pdf").value,
        chapitres_par_chemin: chapitresParChemin,
        extracteurs_par_chemin: extracteursParChemin,
      }, API_TIMEOUT_LONG_MS);
      $("plan-statut").textContent = `✅ ${data.jobs.length} fichier(s) planifié(s)`;
      setTimeout(() => { $("plan-statut").textContent = ""; }, 4000);
      const planifies = new Set(prets.map(f => f.id));
      lot = lot.filter(f => !planifies.has(f.id));
      rendreLot();
      rafraichirPlanifies();
    } catch (e) {
      $("plan-statut").textContent = `❌ ${e.message}`;
    } finally {
      planificationEnCours = false;
      if (btn) btn.disabled = false;
    }
  }

  function formaterDateISO(iso) {
    try {
      return new Date(iso).toLocaleString("fr-CA", { dateStyle: "short", timeStyle: "short" });
    } catch { return iso; }
  }

  const STATUTS_PLANIFIES = {
    planifie: "🕐 Planifié", declenche: "▶ Déclenché", annule: "✕ Annulé",
    expire: "⌛ Expiré — non lancé", abandonne: "❌ Abandonné — non lancé",
  };

  async function rafraichirPlanifies() {
    let jobs = [];
    try {
      jobs = (await apiGet("/scheduled/tous")).jobs;
    } catch { return; }

    jobs.sort((a, b) => (b.cree_a || "").localeCompare(a.cree_a || ""));
    $("zone-planifies").hidden = jobs.length === 0;
    const tbody = $("tbody-planifies");
    tbody.innerHTML = "";
    for (const job of jobs) {
      const tr = document.createElement("tr");
      const tdFichier = document.createElement("td");
      tdFichier.textContent = nomFichier(job.chemin_pdf);
      tdFichier.title = job.chemin_pdf;
      const tdQuand = document.createElement("td");
      tdQuand.textContent = formaterDateISO(job.executer_a);
      const tdStatut = document.createElement("td");
      // Jumeau : ScheduledJobsView.swift. Un statut inconnu s'affiche tel quel, jamais « Déclenché ».
      tdStatut.textContent = STATUTS_PLANIFIES[job.statut] || job.statut;
      if (job.derniere_erreur) tdStatut.title = job.derniere_erreur;
      const tdAction = document.createElement("td");
      // Retirer disponible pour TOUS les statuts : un planifié supprimé ne se
      // déclenchera pas ; un déclenché/annulé disparaît simplement de la liste.
      const btn = document.createElement("button");
      btn.className = "ds-btn ds-btn--sm ds-btn--danger";
      btn.textContent = "✕ Retirer";
      btn.title = job.statut === "planifie"
        ? "Annuler et retirer cette planification"
        : "Retirer de la liste";
      btn.addEventListener("click", async () => {
        await fetch(`${API_BASE}/scheduled/${job.id}`, { method: "DELETE" });
        rafraichirPlanifies();
      });
      tdAction.appendChild(btn);
      tr.append(tdFichier, tdQuand, tdStatut, tdAction);
      tbody.appendChild(tr);
    }
  }

  // ── Rendu ───────────────────────────────────────────────────────────────────

  const PILLS = {
    analyse:  ["Analyse…", ""],
    pret:     ["Prêt", "ds-badge--accent"],
    probleme: ["Problème", "ds-badge--warning"],
    lance:    ["En cours…", "ds-badge--warning"],
    termine:  ["Terminé", "ds-badge--success"],
    erreur:   ["Erreur", "ds-badge--danger"],
  };

  // Sélecteur dépliable « Chapitres à traduire » d'un fichier du lot.
  function rendreSelecteurChapitres(item) {
    const bloc = document.createElement("div");
    bloc.className = "lot-chapitres";

    const entete = document.createElement("div");
    entete.className = "lot-chapitres-entete";

    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "bouton-lien";
    const resume = item.listeChapitres == null ? ""
      : sansChapitres(item) ? " (document entier)"
      : selectionPartielle(item) ? ` (${item.chapitresCoches.size}/${item.listeChapitres.length} sélectionnés)`
      : item.chapitresCoches.size === 0 ? " (aucun)"
      : " (tous)";
    toggle.textContent = `${item.chapitresOuverts ? "▾" : "▸"} Chapitres à traduire${resume}`;
    toggle.addEventListener("click", () => {
      item.chapitresOuverts = !item.chapitresOuverts;
      if (item.chapitresOuverts && item.listeChapitres == null && !item.chapitresChargement) {
        chargerChapitresItem(item);
      } else {
        rendreLot();
      }
    });
    entete.appendChild(toggle);

    const deja = item.chapitresDejaTraduits || new Set();

    if (item.chapitresOuverts && item.listeChapitres != null && !sansChapitres(item)) {
      // « Tout » ne coche que les chapitres NON traduits (on ne retraduit pas
      // ce qui est déjà fait) ; « Aucun » vide la sélection.
      for (const [label, coche] of [["Tout", true], ["Aucun", false]]) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "bouton-lien";
        btn.textContent = label;
        btn.addEventListener("click", () => {
          item.chapitresCoches = coche
            ? new Set(item.listeChapitres.map(c => c.index).filter(i => !deja.has(i)))
            : new Set();
          rendreLot();
        });
        entete.appendChild(btn);
      }
    }
    bloc.appendChild(entete);

    if (item.chapitresOuverts) {
      if (item.chapitresChargement) {
        const aide = document.createElement("p");
        aide.className = "aide";
        aide.textContent = "⏳ Chargement des chapitres…";
        bloc.appendChild(aide);
      } else if (sansChapitres(item)) {
        const aide = document.createElement("p");
        aide.className = "aide";
        aide.textContent = "Aucun titre détecté : le document sera traduit d'un seul tenant (« Document entier »).";
        bloc.appendChild(aide);
      } else if (item.listeChapitres != null) {
        const liste = document.createElement("div");
        liste.className = "lot-chapitres-liste";
        liste.dataset.cle = `lot:${item.chemin}`;
        for (const chap of item.listeChapitres) {
          const dejaFait = deja.has(chap.index);
          const ligne = document.createElement("label");
          ligne.className = dejaFait ? "lot-chap-ligne lot-chap-fait" : "lot-chap-ligne";
          preparerLigneChapitre(ligne, item.listeChapitres, chap);
          const check = document.createElement("input");
          check.type = "checkbox";
          // Un chapitre déjà traduit est verrouillé (coché visuellement, non
          // décochable) : on ne le retraduit pas via ce flux additif.
          check.checked = dejaFait || item.chapitresCoches.has(chap.index);
          check.indeterminate = chapitrePartiel(item.listeChapitres, chap.index, item.chapitresCoches, deja);
          check.disabled = dejaFait;
          check.dataset.chap = chap.index;
          check.addEventListener("change", () => {
            cocherChapitreEtSousChapitres(item.listeChapitres, chap.index, check.checked, item.chapitresCoches, deja);
            rendreLot();
          });
          const titre = document.createElement("span");
          titre.className = "chap-libelle";
          titre.textContent = titreChapitreListe(chap.titre);
          ligne.append(check, titre);
          if (dejaFait) ligne.appendChild(marqueChapitreTraduit());
          liste.appendChild(ligne);
        }
        bloc.appendChild(liste);

        const restants = chapitresRestants(item);
        if (restants === 0) {
          const info = document.createElement("p");
          info.className = "aide";
          info.textContent = "✓ Tous les chapitres sont déjà traduits — rien à ajouter.";
          bloc.appendChild(info);
        } else if (item.chapitresCoches.size === 0) {
          const alerte = document.createElement("p");
          alerte.className = "aide erreur";
          alerte.textContent = "⚠ Aucun chapitre coché — ce fichier ne sera pas traduit.";
          bloc.appendChild(alerte);
        }
      }
    }
    return bloc;
  }

  function rendreLot() {
    $("zone-lot").hidden = lot.length === 0;
    const prets = lot.filter(itemLancable).length;
    const termines = lot.filter(f => f.stage === "termine").length;
    $("lot-compte").textContent = `${lot.length} fichier${lot.length > 1 ? "s" : ""} dans le lot`;
    $("lot-prets").textContent = termines === lot.length && lot.length > 0
      ? "Tous terminés"
      : `${prets} prêt${prets > 1 ? "s" : ""} à traduire`;

    const btnLancer = $("bouton-lancer-lot");
    btnLancer.disabled = prets === 0;
    btnLancer.textContent = prets > 0 ? `Lancer la traduction (${prets})` : "Lancer la traduction";

    const capture = capturerSelecteursChapitres(elListe);
    elListe.innerHTML = "";
    for (const item of lot) {
      const ligne = document.createElement("div");
      ligne.className = "lot-ligne ds-card carte";

      const entete = document.createElement("div");
      entete.className = "lot-ligne-entete";

      const badge = document.createElement("span");
      badge.className = "ds-badge ds-badge--accent badge-type";
      badge.textContent = item.type;

      const nom = document.createElement("span");
      nom.className = "lot-nom";
      nom.textContent = nomFichier(item.chemin);
      nom.title = item.chemin;

      const [pillTexte, pillClasse] = PILLS[item.stage] || [item.stage, ""];
      const pill = document.createElement("span");
      pill.className = `ds-badge ${pillClasse}`;
      pill.textContent = item.stage === "lance" && item.statutJob === "en_attente"
        ? "En file…" : item.stage === "lance" && item.statutJob === "en_pause"
        ? "En pause" : pillTexte;

      entete.append(badge, nom, pill);

      if (item.stage !== "lance") {
        if (item.type === "PDF") {
          const modifier = document.createElement("button");
          modifier.type = "button";
          modifier.className = "ds-btn ds-btn--sm";
          modifier.textContent = "📄 Pages…";
          modifier.title = "Retirer ou ajouter des pages, fusionner avec un autre PDF : un nouveau fichier est écrit";
          modifier.addEventListener("click", () => document.dispatchEvent(new CustomEvent("modifier-pages", { detail: item.chemin })));
          entete.appendChild(modifier);
        }
        const retirer = document.createElement("button");
        retirer.className = "lot-retirer";
        retirer.textContent = "✕";
        retirer.title = "Retirer du lot";
        retirer.addEventListener("click", () => {
          lot = lot.filter(f => f.id !== item.id);
          rendreLot();
        });
        entete.appendChild(retirer);
      }
      ligne.appendChild(entete);
      if (["analyse", "pret", "probleme"].includes(item.stage)) ligne.appendChild(rendreGlossaire(item));

      if (item.stage === "analyse") {
        const info = document.createElement("div");
        info.className = "lot-info";
        info.innerHTML = '<span class="dot-pulse"></span> Analyse en cours…';
        ligne.appendChild(info);
      } else if (item.stage === "pret" || item.stage === "probleme") {
        const info = document.createElement("div");
        info.className = "lot-info";
        const morceaux = [];
        if (item.nature) morceaux.push(`Source : ${item.nature.libelle.toLowerCase()}`);
        if (item.qualite) morceaux.push(`Extraction : ${libelleExtraction(item.qualite)}`);
        if (item.chapitres === 0) morceaux.push("aucun titre : document entier");
        else if (item.chapitres != null) morceaux.push(`${item.chapitres} chapitre${item.chapitres > 1 ? "s" : ""}`);
        info.textContent = morceaux.join("   ·   ");
        ligne.appendChild(info);
        if (item.stage === "pret") {
          const figes = item.reglagesFiges?.modele;
          ligne.appendChild(rendreDurees(item.durees, figes || $("modele").value, figes ? null : (modele) => {
            $("modele").value = modele;
            $("modele").dispatchEvent(new Event("change"));
            rendreLot();
          }));
        }
        if (item.redressement) ligne.appendChild(item.redressement);
        if (item.stage === "probleme" && item.recommandation) {
          const reco = document.createElement("div");
          reco.className = "lot-info erreur";
          reco.textContent = `⚠ ${item.recommandation}`;
          ligne.appendChild(reco);
        }
        if (item.stage === "pret" && item.refus) {
          const refus = document.createElement("div");
          refus.className = "lot-info erreur";
          refus.textContent = `⚠ ${item.refus}`;
          ligne.appendChild(refus);
        }
        if (item.stage === "pret" && (item.chapitres ?? 0) > 0) {
          ligne.appendChild(rendreSelecteurChapitres(item));
        }
      } else if (item.stage === "lance" || item.stage === "termine") {
        const barre = document.createElement("div");
        barre.className = "barre-conteneur barre-fine";
        const prog = document.createElement("div");
        prog.className = "barre-progression";
        prog.style.width = `${item.pct}%`;
        if (item.stage === "termine") prog.classList.add("barre-succes");
        barre.appendChild(prog);
        ligne.appendChild(barre);
        if (item.sections) {
          const info = document.createElement("div");
          info.className = "lot-info";
          info.textContent = `${item.sections} sections`;
          ligne.appendChild(info);
        }
      } else if (item.stage === "erreur" && item.recommandation) {
        const info = document.createElement("div");
        info.className = "lot-info erreur";
        info.textContent = `⚠ ${item.recommandation}`;
        ligne.appendChild(info);
      }

      elListe.appendChild(ligne);
    }
    restaurerSelecteursChapitres(elListe, capture);
  }

  // ── Écouteurs ───────────────────────────────────────────────────────────────

  $("bouton-ajouter-lot").addEventListener("click", () => {
    ajouterAuLot($("import-chemin").value);
    $("import-chemin").value = "";
  });
  $("import-chemin").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { ajouterAuLot($("import-chemin").value); $("import-chemin").value = ""; }
  });

  // Un autre module (ex. Laboratoire › Scan multi-colonnes) envoie un fichier produit ici :
  // il passe par un événement plutôt que par un appel direct, ajouterAuLot() étant privée.
  $("modele").addEventListener("change", () => rendreLot());
  document.addEventListener("ajouter-au-lot", (e) => ajouterAuLot(e.detail));
  // Lecture seule du lot pour l'Accueil (js/parcours.js) ; retrait d'un fichier remplacé par sa version nettoyée.
  window.__lotItems = () => lot.map(({ id, chemin, type, stage }) => ({ id, chemin, type, stage }));
  document.addEventListener("retirer-du-lot", (e) => { lot = lot.filter(f => f.chemin !== e.detail); rendreLot(); });
  // Scan multi-colonnes → traduction enchaînée : même ajout au lot, avec lancement dès que l'analyse est prête.
  document.addEventListener("ajouter-au-lot-et-traduire", (e) => { ajouterAuLot(e.detail.chemin, true, e.detail.reglages); activerModule("import"); });

  // Parcourir : ouvre le sélecteur natif puis uploade.
  $("bouton-parcourir").addEventListener("click", () => $("import-fichier").click());
  $("import-fichier").addEventListener("change", (e) => {
    televerserPlusieurs(e.target.files);
    e.target.value = ""; // permet de re-sélectionner le même fichier
  });

  // Glisser-déposer sur la zone. Un preventDefault global évite qu'un fichier
  // lâché à côté fasse naviguer le navigateur vers lui (et perde le lot).
  const zone = $("dropzone");
  ["dragover", "drop"].forEach((evt) =>
    window.addEventListener(evt, (e) => e.preventDefault())
  );
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("is-survol"); });
  zone.addEventListener("dragleave", (e) => {
    if (e.target === zone) zone.classList.remove("is-survol");
  });
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.classList.remove("is-survol");
    if (e.dataTransfer.files.length) televerserPlusieurs(e.dataTransfer.files);
  });
  $("bouton-lancer-lot").addEventListener("click", () => lancerLot());
  $("bouton-planifier").addEventListener("click", planifierLot);
  $("bouton-planifier-toggle").addEventListener("click", () => {
    $("zone-planifier").hidden = !$("zone-planifier").hidden;
  });

  // Pré-remplit l'heure d'exécution à ce soir 23 h
  (function initHeure() {
    const d = new Date();
    d.setHours(23, 0, 0, 0);
    const pad = (n) => String(n).padStart(2, "0");
    $("plan-heure").value =
      `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  })();

  document.addEventListener("backend-connecte", rafraichirPlanifies);
  setInterval(rafraichirPlanifies, 10000);

  // Chemins actuellement en préparation dans le lot (fichiers neufs pas encore
  // lancés) : « Vos traductions » les masque pour éviter un doublon.
  window.__lotChemins = () => new Set(lot.map(f => f.chemin));
})();

// ── Vos traductions (tous les documents du registre, persistants) ─────────────
// Section distincte du lot en mémoire : alimentée par le backend
// (GET /bibliotheque), elle survit au rechargement de page et aux sessions et
// liste TOUS les documents — en cours, en pause, interrompus ET terminés — pour
// pouvoir les reprendre (⏯), les compléter avec de nouveaux chapitres (➕) ou
// les retirer (🗑). C'est le seul endroit pour gérer les traductions ; la
// Bibliothèque, elle, sert aux résumés / quiz / export.
(() => {
  const STATUTS_LABEL = {
    en_cours: ["En cours…", "ds-badge--warning"],
    en_attente: ["En file…", ""],
    en_pause: ["En pause", "ds-badge--warning"],
    erreur: ["Interrompu", "ds-badge--danger"],
    annule: ["Annulé", "ds-badge--danger"],
    termine: ["Terminé", "ds-badge--success"],
  };

  let pollTimer = null;
  // État des sélecteurs « ➕ Chapitres » ouverts, par chemin_sortie (persisté
  // entre les re-rendus du poll) : {ouvert, chapitres|null, coches:Set,
  // deja:Set, chargement, lancement}.
  const selecteurs = new Map();

  const rappeles = new Set();   // documents terminés demandés depuis la Bibliothèque (chapitres à ajouter)

  // Bouton de la souris enfoncé sur la liste : le redessin attend le relâchement, puis le clic.
  let appuiDansListe = false, redessinAttendu = false;
  $("liste-reprendre").addEventListener("pointerdown", (e) => { if (e.button === 0) appuiDansListe = true; });
  const relacher = () => {
    appuiDansListe = false;
    if (!redessinAttendu) return;
    redessinAttendu = false;
    setTimeout(rafraichir, 0);   // le « click » part juste après « pointerup »
  };
  for (const evenement of ["pointerup", "pointercancel", "blur"]) window.addEventListener(evenement, relacher);

  document.addEventListener("completer-chapitres", async (e) => {
    const doc = e.detail;
    rappeles.add(doc.chemin_sortie);
    activerModule("import");
    await rafraichir();
    if (!selecteurs.get(doc.chemin_sortie)?.ouvert) basculerSelecteur(doc);
    $("zone-reprendre").scrollIntoView({ block: "start" });
  });
  document.addEventListener("supprimer-document", (e) => supprimerDoc(e.detail));

  async function rafraichir() {
    let docs = [];
    try {
      docs = (await apiGet("/bibliotheque")).documents || [];
    } catch { return; }

    // Dédup : masque les documents encore en préparation dans le lot (neufs).
    const dansLot = window.__lotChemins ? window.__lotChemins() : new Set();
    // Un document traduit en entier se récupère dans la Bibliothèque : il quitte la liste, sauf rappelé par
    // « ➕ Chapitres » depuis là-bas.
    docs = docs.filter(d => !dansLot.has(d.chemin_source)
      && (d.statut !== "termine" || d.nb_sections_echouees || rappeles.has(d.chemin_sortie)));

    $("zone-reprendre").hidden = docs.length === 0;
    const liste = $("liste-reprendre");
    // Redessiner entre l'appui et le relâchement détruit l'élément visé : le clic serait perdu.
    if (appuiDansListe) { redessinAttendu = true; return; }
    const capture = capturerSelecteursChapitres(liste);
    liste.innerHTML = "";
    for (const doc of docs) {
      const etat = selecteurs.get(doc.chemin_sortie);
      if (etat) {   // un chapitre fini pendant que le sélecteur est ouvert n'est plus à traduire
        etat.deja = new Set(doc.chapitres_traduits || []);
        etat.deja.forEach(i => etat.coches.delete(i));
      }
      liste.appendChild(rendreLigne(doc));
    }
    restaurerSelecteursChapitres(liste, capture);
    armerMinutage(docs);

    // Le serveur pousse (principe cible ⑥) : tant que le flux SSE vit, aucun
    // poll n'est armé. Le poll ne sert plus que de REPLI si SSE est indisponible.
    const actif = docs.some(d => d.statut === "en_cours" || d.statut === "en_attente");
    if (fluxVivant()) {
      if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      return;
    }
    if (actif && !pollTimer) pollTimer = setInterval(rafraichir, 2500);
    if (!actif && pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  // ── Flux SSE (principe cible ⑥) ────────────────────────────────────────────
  // Remplace le poll à 2,5 s : la progression devient instantanée au lieu d'être
  // en retard de deux secondes, et une seule connexion remplace N requêtes.
  //
  // Le repli par poll est NON NÉGOCIABLE : SSE peut être coupé par un proxy, un
  // navigateur exotique ou un backend redémarré. Perdre le flux ne doit jamais
  // priver l'utilisateur de sa progression.

  let flux = null;
  let fluxOuvertA = 0;
  let reconnexions = 0;

  function fluxVivant() {
    return flux !== null && flux.readyState === EventSource.OPEN;
  }

  function ouvrirFlux() {
    if (flux) return;
    try {
      flux = new EventSource(`${API_BASE}/jobs/events`);
    } catch {
      flux = null;
      return; // repli par poll
    }

    flux.addEventListener("open", () => {
      fluxOuvertA = Date.now();
      reconnexions = 0;
    });

    flux.addEventListener("documents", () => {
      // On ne consomme pas la charge utile : `rafraichir()` refait l'appel
      // complet, qui applique la déduplication avec le lot et le rendu. Le flux
      // sert de DÉCLENCHEUR, pas de source de vérité — une seule façon de
      // construire la liste, donc pas de divergence possible entre les deux.
      rafraichir();
    });

    flux.addEventListener("error", () => {
      // EventSource se reconnecte seul, mais en boucle serrée si le backend est
      // mort. On ferme et on programme un recul exponentiel (F11), en laissant
      // le poll prendre le relais entre-temps.
      const vecuMs = Date.now() - fluxOuvertA;
      flux.close();
      flux = null;
      // Une connexion qui a tenu longtemps puis tombe = incident isolé : on
      // repart vite. Une qui meurt aussitôt = backend absent : on ralentit.
      if (vecuMs > 30000) reconnexions = 0;
      const delai = Math.min(30000, 1000 * Math.pow(2, reconnexions));
      reconnexions = Math.min(reconnexions + 1, 5);
      setTimeout(ouvrirFlux, delai);
      rafraichir();
    });
  }

  // ── Minutage (feature 320) ──────────────────────────────────────────────────
  // Avant : dès qu'une traduction était lancée, le document quittait le lot pour
  // « Vos traductions », qui n'affichait ni durée ni estimation. On perdait donc
  // à la fois le « ≈ 173:00 » d'avant lancement ET toute notion de progression
  // dans le temps — au moment précis où elle intéresse le plus.

  // Un seul minuteur pour toute la liste : il ne réécrit QUE le texte des
  // compteurs, jamais le DOM des lignes. Re-rendre la liste chaque seconde
  // fermerait un sélecteur de chapitres ouvert sous les doigts de l'utilisateur.
  let minuteurMinutage = null;

  function majMinutages() {
    const noeuds = document.querySelectorAll("[data-minutage]");
    if (noeuds.length === 0) {
      clearInterval(minuteurMinutage);
      minuteurMinutage = null;
      return;
    }
    for (const noeud of noeuds) {
      const doc = (docsCourants || []).find(d => d.chemin_sortie === noeud.dataset.minutage);
      if (doc) noeud.textContent = texteMinutage(doc);
    }
  }

  function armerMinutage(docs) {
    docsCourants = docs;
    const vivant = docs.some(d => d.statut === "en_cours" || d.statut === "en_attente");
    if (vivant && !minuteurMinutage) minuteurMinutage = setInterval(majMinutages, 1000);
    if (!vivant && minuteurMinutage) { clearInterval(minuteurMinutage); minuteurMinutage = null; }
  }

  let docsCourants = [];

  function rendreLigne(doc) {
    const ligne = document.createElement("div");
    ligne.className = "reprendre-ligne ds-card carte";

    const entete = document.createElement("div");
    entete.className = "lot-ligne-entete";
    const badge = document.createElement("span");
    badge.className = "ds-badge ds-badge--accent badge-type";
    badge.textContent = estMarkdown(doc.chemin_source) ? "MD" : "PDF";
    const nom = document.createElement("span");
    nom.className = "lot-nom";
    nom.textContent = doc.nom || nomFichier(doc.chemin_source);
    nom.title = doc.chemin_source;
    const [txt, classe] = STATUTS_LABEL[doc.statut] || [doc.statut, ""];
    const pill = document.createElement("span");
    pill.className = `ds-badge ${classe}`;
    pill.textContent = txt;
    entete.append(badge, nom, pill);
    ligne.appendChild(entete);

    const total = doc.total_sections || 0;
    const faites = doc.sections_completees || 0;
    if (total > 0) {
      const barre = document.createElement("div");
      barre.className = "barre-conteneur barre-fine";
      const prog = document.createElement("div");
      prog.className = "barre-progression";
      prog.style.width = `${Math.round((faites / total) * 100)}%`;
      barre.appendChild(prog);
      ligne.appendChild(barre);
    }

    // Info : « N/M chapitres » (à gauche) puis « X/Y morceaux ».
    const info = document.createElement("div");
    info.className = "lot-info";
    const morceaux = [];
    const scope = doc.chapitres_selectionnes || [];
    const faitsChap = (doc.chapitres_traduits || []).filter(i => scope.includes(i)).length;
    if (scope.length > 0) morceaux.push(`${faitsChap}/${scope.length} chapitres`);
    if (total > 0) morceaux.push(`${faites}/${total} morceaux`);
    if (doc.nb_sections_echouees) morceaux.push(`${doc.nb_sections_echouees} en échec`);
    // Qualité (feature 320) : lue du registre, donc elle survit au passage du
    // lot vers cette liste — et à un rechargement de page.
    if (doc.qualite) morceaux.push(`Extraction : ${libelleExtraction(doc.qualite)}`);
    info.textContent = morceaux.join("   ·   ");
    ligne.appendChild(info);

    // Minutage vivant (feature 320). Marqué par `data-minutage` : un compteur
    // local le rafraîchit chaque seconde sans re-rendre toute la ligne, ce qui
    // écraserait un sélecteur de chapitres ouvert.
    const minutage = document.createElement("div");
    minutage.className = "lot-info lot-minutage";
    minutage.dataset.minutage = doc.chemin_sortie;
    minutage.textContent = texteMinutage(doc);
    if (minutage.textContent) ligne.appendChild(minutage);

    const actions = document.createElement("div");
    actions.className = "reprendre-actions";
    const enMarche = doc.statut === "en_cours" || doc.statut === "en_attente";

    if (enMarche) {
      const pause = document.createElement("button");
      pause.className = "ds-btn ds-btn--sm";
      pause.textContent = "⏸ Pause";
      pause.disabled = !doc.job_id;
      pause.addEventListener("click", () => pauseDoc(doc, pause));
      actions.appendChild(pause);
    } else {
      if (doc.statut !== "termine") {
        const reprendre = document.createElement("button");
        reprendre.className = "ds-btn ds-btn--sm";
        reprendre.textContent = "⏯ Reprendre";
        reprendre.addEventListener("click", () => reprendreDoc(doc, reprendre));
        actions.appendChild(reprendre);
      }
      const chapitres = document.createElement("button");
      chapitres.className = "ds-btn ds-btn--sm";
      const etat = selecteurs.get(doc.chemin_sortie);
      chapitres.textContent = etat?.ouvert ? "▾ Chapitres" : "➕ Chapitres";
      chapitres.title = "Choisir de nouveaux chapitres à traduire (ajout au document existant)";
      chapitres.addEventListener("click", () => basculerSelecteur(doc));
      actions.appendChild(chapitres);
    }

    // Supprimer : disponible seulement hors traitement (terminé / pause / erreur /
    // annulé) — jamais pendant un job en cours ou en file.
    if (!enMarche) {
      const supprimer = document.createElement("button");
      supprimer.className = "ds-btn ds-btn--sm ds-btn--danger";
      supprimer.textContent = "🗑 Supprimer";
      supprimer.title = "Retirer de la liste (les fichiers sur disque sont conservés)";
      supprimer.addEventListener("click", () => supprimerDoc(doc));
      actions.appendChild(supprimer);
    }
    ligne.appendChild(actions);

    // Sélecteur de chapitres INLINE, directement sous ce document.
    const etat = selecteurs.get(doc.chemin_sortie);
    if (etat?.ouvert) ligne.appendChild(rendreSelecteur(doc, etat));
    return ligne;
  }

  function basculerSelecteur(doc) {
    let etat = selecteurs.get(doc.chemin_sortie);
    if (etat?.ouvert) { etat.ouvert = false; rafraichir(); return; }
    if (!etat) {
      etat = { ouvert: true, chapitres: null, coches: new Set(),
               deja: new Set(doc.chapitres_traduits || []), chargement: false, lancement: false };
      selecteurs.set(doc.chemin_sortie, etat);
    } else {
      etat.ouvert = true;
      etat.deja = new Set(doc.chapitres_traduits || []);
    }
    if (etat.chapitres == null && !etat.chargement) chargerChapitres(doc, etat);
    else rafraichir();
  }

  async function chargerChapitres(doc, etat) {
    etat.chargement = true;
    rafraichir();
    try {
      // Même extracteur que le travail : les index déjà traduits n'ont de sens qu'avec lui.
      const data = await apiPost("/chapitres", corpsSource(doc.chemin_source,
        doc.extracteur_pdf ? { extracteur_pdf: doc.extracteur_pdf } : {}), API_TIMEOUT_LONG_MS);
      etat.chapitres = data.chapitres;
      // Coche par défaut les chapitres NON traduits.
      etat.coches = new Set(data.chapitres.map(c => c.index).filter(i => !etat.deja.has(i)));
    } catch (e) {
      etat.ouvert = false;
      alert(`Impossible de lister les chapitres : ${e.message}`);
    }
    etat.chargement = false;
    rafraichir();
  }

  function rendreSelecteur(doc, etat) {
    const bloc = document.createElement("div");
    bloc.className = "lot-chapitres reprendre-chapitres";

    if (etat.chargement || etat.chapitres == null) {
      const aide = document.createElement("p");
      aide.className = "aide";
      aide.textContent = "⏳ Chargement des chapitres…";
      bloc.appendChild(aide);
      return bloc;
    }

    const restants = etat.chapitres.filter(c => !etat.deja.has(c.index)).length;

    const entete = document.createElement("div");
    entete.className = "lot-chapitres-entete";
    for (const [label, tout] of [["Tout", true], ["Aucun", false]]) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "bouton-lien";
      btn.textContent = label;
      btn.addEventListener("click", () => {
        etat.coches = tout
          ? new Set(etat.chapitres.map(c => c.index).filter(i => !etat.deja.has(i)))
          : new Set();
        rafraichir();
      });
      entete.appendChild(btn);
    }
    bloc.appendChild(entete);

    const liste = document.createElement("div");
    liste.className = "lot-chapitres-liste";
    liste.dataset.cle = `reprendre:${doc.chemin_sortie}`;
    for (const chap of etat.chapitres) {
      const dejaFait = etat.deja.has(chap.index);
      const ligne = document.createElement("label");
      ligne.className = dejaFait ? "lot-chap-ligne lot-chap-fait" : "lot-chap-ligne";
      preparerLigneChapitre(ligne, etat.chapitres, chap);
      const check = document.createElement("input");
      check.type = "checkbox";
      check.checked = dejaFait || etat.coches.has(chap.index);
      check.indeterminate = chapitrePartiel(etat.chapitres, chap.index, etat.coches, etat.deja);
      check.disabled = dejaFait;
      check.dataset.chap = chap.index;
      check.addEventListener("change", () => {
        cocherChapitreEtSousChapitres(etat.chapitres, chap.index, check.checked, etat.coches, etat.deja);
        rafraichir();
      });
      const titre = document.createElement("span");
      titre.className = "chap-libelle";
      titre.textContent = titreChapitreListe(chap.titre);
      ligne.append(check, titre);
      if (dejaFait) ligne.appendChild(marqueChapitreTraduit());
      liste.appendChild(ligne);
    }
    bloc.appendChild(liste);

    if (restants === 0) {
      const p = document.createElement("p");
      p.className = "aide";
      p.textContent = "✓ Tous les chapitres sont déjà traduits — rien à ajouter.";
      bloc.appendChild(p);
    } else {
      const lancer = document.createElement("button");
      lancer.className = "ds-btn";
      lancer.textContent = etat.lancement
        ? "⏳ Lancement…"
        : `Traduire ${etat.coches.size} chapitre${etat.coches.size > 1 ? "s" : ""}`;
      lancer.disabled = etat.coches.size === 0 || etat.lancement;
      lancer.addEventListener("click", () => lancerChapitres(doc, etat));
      bloc.appendChild(lancer);
    }
    return bloc;
  }

  async function lancerChapitres(doc, etat) {
    // Verrou posé AVANT le premier await : un double clic pendant /health
    // soumettait deux fois (l'idempotence backend n'est posée qu'après le preflight).
    if (etat.lancement) return;
    etat.lancement = true;
    rafraichir();
    if (!(await exigerSante())) { etat.lancement = false; rafraichir(); return; }
    try {
      await apiPost("/translate", corpsSource(doc.chemin_source, {
        langue_source: doc.langue_source,
        langue_cible: doc.langue_cible,
        modele_ollama: doc.modele,
        chapitres_selectionnes: [...etat.coches].sort((a, b) => a - b),
      }), API_TIMEOUT_LONG_MS);
    } catch (e) {
      etat.lancement = false;
      alert(`Lancement impossible : ${e.message}`);
      rafraichir();
      return;
    }
    // Succès : ferme le sélecteur, la ligne passera « en cours » au rafraîchissement.
    selecteurs.delete(doc.chemin_sortie);
    rafraichir();
  }

  async function pauseDoc(doc, bouton) {
    if (!doc.job_id) return;
    bouton.disabled = true;
    bouton.textContent = "⏳ Pause…";
    try {
      const rep = await fetch(`${API_BASE}/job/${doc.job_id}/pause`, { method: "POST" });
      if (!rep.ok) throw new Error(`HTTP ${rep.status}`);
    } catch (e) {
      bouton.disabled = false;
      bouton.textContent = "⏸ Pause";
      alert(`Pause impossible : ${e.message}`);
      return;
    }
    rafraichir();
  }

  async function reprendreDoc(doc, bouton) {
    // Verrou avant le premier await (double clic → deux soumissions).
    if (bouton.disabled) return;
    bouton.disabled = true;
    bouton.textContent = "⏳ Reprise…";
    if (!(await exigerSante())) { bouton.disabled = false; bouton.textContent = "⏯ Reprendre"; return; }
    try {
      await apiPost("/translate", corpsSource(doc.chemin_source, {
        langue_source: doc.langue_source,
        langue_cible: doc.langue_cible,
        modele_ollama: doc.modele,
        resume: true,
      }), API_TIMEOUT_LONG_MS);
    } catch (e) {
      bouton.disabled = false;
      bouton.textContent = "⏯ Reprendre";
      alert(`Impossible de reprendre : ${e.message}`);
      return;
    }
    rafraichir();
  }

  async function supprimerDoc(doc) {
    if (!confirm(`Retirer « ${doc.nom || nomFichier(doc.chemin_source)} » de la liste ?\n\nLes fichiers sur le disque sont conservés, sauf si vous choisissez ensuite de les jeter.`)) return;
    try {
      const rep = await fetch(`${API_BASE}/bibliotheque`, {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ chemin_sortie: doc.chemin_sortie }),
      });
      if (!rep.ok) {
        const data = await rep.json().catch(() => ({}));
        throw new Error(data.detail || `Erreur HTTP ${rep.status}`);
      }
    } catch (e) {
      alert(`Suppression impossible : ${e.message}`);
      return;
    }
    await proposerCorbeille(doc);
    selecteurs.delete(doc.chemin_sortie);
    // Cascade (feature 320) : la Bibliothèque garde en mémoire le document
    // affiché, ses chapitres et son panneau Résumé & Quiz. Sans ce signal, un
    // document supprimé ici continuait d'être lu là-bas — liste à jour d'un
    // côté, texte fantôme de l'autre.
    document.dispatchEvent(new CustomEvent("document-supprime", {
      detail: { chemin_sortie: doc.chemin_sortie },
    }));
    rafraichir();
  }

  document.addEventListener("backend-connecte", () => { ouvrirFlux(); rafraichir(); });
  document.addEventListener("module-affiche", (e) => { if (e.detail === "import") rafraichir(); });
  document.addEventListener("traduction-terminee", rafraichir);
  document.addEventListener("traductions-relancer", rafraichir);

  ouvrirFlux();
})();
