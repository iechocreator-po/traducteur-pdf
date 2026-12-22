/**
 * Glossaire rattaché à un document (épopée E18).
 *
 * Onglet « Glossaire ». On y choisit un document, ou on y arrive par l'évènement "ouvrir-glossaire"
 * {chemin, langueSource, langueCible, modele} (lot de l'Accueil) ou le bouton « 📖 Glossaire » de la Bibliothèque.
 * Le glossaire général, lui, reste géré par module-laboratoire.js. Aucune règle ici : tout est décidé par /api/glossaire-document.
 */
(function () {
  const TYPES = { nom_propre: "Nom propre", sigle: "Sigle", terme_jeu: "Terme technique" };
  const FILTRES = {
    tous: () => true,
    avalider: (t) => t.statut === "a_valider",
    moi: (t) => t.origine === "moi",
    garde: (t) => !t.cible,
    traduit: (t) => !!t.cible,
  };
  let doc = null;        // {chemin, langueSource, langueCible, modele}
  let donnees = null;    // dernière réponse de GET /glossaire-document
  let filtre = "tous";
  let minuteur = null;
  let terOuvert = null;  // terme dont le contexte est affiché
  let docBibliotheque = null;
  let proposes = new Map();   // chemin → {chemin, langueSource, langueCible, modele}

  const statut = (t) => { $("gloss-statut").textContent = t || ""; };
  const erreur = (t) => { $("gloss-erreur").textContent = t || ""; };
  const enCours = (s) => !!s && (s.statut === "en_attente" || s.statut === "en_cours");
  const requete = (params) => new URLSearchParams(params).toString();
  const langues = () => ({ langue_source: doc.langueSource || null, langue_cible: doc.langueCible || null });

  async function envoyer(route, methode, corps) {
    const rep = await fetch(`${API_BASE}${route}`, {
      method: methode,
      headers: corps ? { "Content-Type": "application/json" } : {},
      body: corps ? JSON.stringify(corps) : undefined,
    });
    const data = await rep.json().catch(() => ({}));
    if (!rep.ok) throw new ErreurApi(rep.status, data);
    return data;
  }

  // Toute action : efface le message précédent, agit, relit. Une erreur s'affiche, jamais avalée.
  async function agir(action) {
    erreur("");
    statut("");
    try {
      const message = await action();
      await charger();
      if (message) statut(message);
      return true;
    } catch (e) {
      erreur(e.message);
      return false;
    }
  }

  async function charger() {
    const courant = doc;
    const lu = await apiGet(`/glossaire-document?${requete({ chemin_source: courant.chemin })}`, API_TIMEOUT_LONG_MS);
    if (courant !== doc) return;
    donnees = lu;
    rendre();
    clearTimeout(minuteur);
    if (!$("module-glossaire").hidden && enCours(lu.suggestion)) {
      minuteur = setTimeout(() => charger().catch((e) => erreur(e.message)), 2000);
    }
  }

  function ouvrir(cible) {
    doc = { ...cible };
    donnees = null;
    filtre = "tous";
    terOuvert = null;
    clearTimeout(minuteur);
    erreur("");
    statut("");
    $("gloss-lignes").innerHTML = "";
    $("gloss-compteur").textContent = "";
    $("gloss-contexte").hidden = true;
    $("gloss-attente").hidden = true;
    $("gloss-progres").hidden = true;
    $("gloss-vide").hidden = true;
    $("gloss-source").value = "";
    $("gloss-cible").value = "";
    $("gloss-corps").hidden = false;
    majPuces();
    charger().catch((e) => erreur(e.message));
  }

  // Documents proposés : la Bibliothèque (avec SES langues et son modèle), puis le lot (menus de l'Accueil).
  async function listerDocuments() {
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
    if (doc && !liste.has(doc.chemin)) liste.set(doc.chemin, doc);
    proposes = liste;
    const choix = $("gloss-choix");
    choix.innerHTML = "";
    choix.add(new Option("Choisir un document…", ""));
    for (const chemin of liste.keys()) {
      const option = new Option(nomFichier(chemin), chemin);
      option.title = chemin;
      choix.add(option);
    }
    choix.value = doc ? doc.chemin : "";
    $("gloss-aucun").hidden = liste.size > 0;
  }

  // À chaque affichage de l'onglet (et au démarrage s'il est restauré) : liste et glossaire à jour.
  function rafraichir() {
    if ($("module-glossaire").hidden) return;
    listerDocuments();
    if (doc) charger().catch((e) => erreur(e.message));
  }

  function majPuces() {
    document.querySelectorAll("[data-gloss-filtre]").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.glossFiltre === filtre));
      b.querySelector("span").textContent = donnees ? `(${donnees.termes.filter(FILTRES[b.dataset.glossFiltre]).length})` : "";
    });
  }

  function rendre() {
    const termes = donnees.termes;
    const attente = termes.filter(FILTRES.avalider).length;
    const actifs = termes.length - attente;
    $("gloss-compteur").textContent = `${actifs} terme${actifs > 1 ? "s" : ""} appliqué${actifs > 1 ? "s" : ""}`
      + (attente ? ` · ${attente} à valider` : "");
    $("gloss-attente").hidden = !attente;
    $("gloss-attente-texte").textContent =
      `${attente} proposition${attente > 1 ? "s" : ""} de l'IA : relisez, corrigez si besoin, puis acceptez.`;
    if (donnees.langue_cible && doc.langueCible && donnees.langue_cible !== doc.langueCible) {
      erreur(`Ce glossaire a été fait pour le ${donnees.langue_cible} : en ${doc.langueCible}, seuls les termes gardés tels quels s'appliquent.`);
    }
    majPuces();
    rendreSuggestion(donnees.suggestion);

    // Ne pas reconstruire la table sous les doigts de l'utilisateur pendant le suivi de la génération.
    const corps = $("gloss-lignes");
    if (!(corps.contains(document.activeElement) && document.activeElement.tagName === "INPUT")) {
      const lignes = termes.filter(FILTRES[filtre]);
      $("gloss-vide").hidden = lignes.length > 0;
      corps.innerHTML = lignes.map((t) => {
        const s = echapperHtml(t.source);
        const actions = t.statut === "a_valider"
          ? `<button type="button" class="ds-btn ds-btn--sm" data-accepter="${s}">✓ Accepter</button>
             <button type="button" class="ds-btn ds-btn--sm" data-supprimer="${s}" aria-label="Écarter ${s}">✕</button>`
          : `<button type="button" class="ds-btn ds-btn--sm" data-supprimer="${s}" aria-label="Supprimer ${s}">🗑</button>`;
        return `<tr class="${t.statut === "a_valider" ? "avalider" : ""}">
          <td class="gloss-terme">${s}</td>
          <td><input class="ds-input" data-terme="${s}" value="${echapperHtml(t.cible || "")}" placeholder="garder tel quel"
                     maxlength="100" aria-label="Traduction de ${s}"></td>
          <td><span class="ds-badge">${TYPES[t.type] || "—"}</span></td>
          <td><span class="ds-badge ${t.origine === "ia" ? "ds-badge--accent" : "ds-badge--success"}">${t.origine === "ia" ? "✨ IA" : "Moi"}</span></td>
          <td>${t.vu == null ? "—" : `<button type="button" class="bouton-lien accent" data-contexte="${s}" title="Voir où il apparaît">${t.vu}×</button>`}</td>
          <td><div class="gloss-boutons">${actions}</div></td>
        </tr>`;
      }).join("");
    }

    const h = donnees.herites;
    $("gloss-herites-titre").textContent = h.length
      ? `Hérités du glossaire général (${h.length}) : le glossaire du document les remplace s'il contient le même terme`
      : "Glossaire général : vide";
    $("gloss-herites").innerHTML = h.map((t) =>
      `<li>${echapperHtml(t.source)}${t.cible ? ` → ${echapperHtml(t.cible)}` : " (gardé tel quel)"}</li>`).join("");
  }

  function rendreSuggestion(s) {
    const actif = enCours(s);
    const attente = donnees.termes.filter(FILTRES.avalider).length;
    $("gloss-icone").dataset.etat = actif ? "propose" : etatGlossaire(donnees.termes.length - attente, attente);
    $("gloss-ia").disabled = actif;
    $("gloss-progres").hidden = !actif;
    if (actif) {
      $("gloss-progres-texte").textContent = s.statut === "en_attente"
        ? "En file d'attente (un traitement est déjà en cours)…"
        : `Lecture de l'extrait ${Math.min(s.fait + 1, s.total)}/${s.total}, avec votre modèle…`;
      $("gloss-progres-barre").max = s.total || 1;
      $("gloss-progres-barre").value = s.fait;
      return;
    }
    if (!s) return;
    if (s.statut === "erreur") erreur(`Génération interrompue : ${s.message || "erreur inconnue"}`);
    else if (s.ajoutes != null) {
      statut(`${s.ajoutes} proposition${s.ajoutes > 1 ? "s" : ""} ajoutée${s.ajoutes > 1 ? "s" : ""}`
        + (s.statut === "annule" ? " (arrêtée avant la fin)" : "")
        + (s.echecs ? ` · ${s.echecs} extrait(s) non lus : réponse du modèle inutilisable` : ""));
    }
  }

  async function montrerContexte(terme) {
    const zone = $("gloss-contexte");
    if (terOuvert === terme) { terOuvert = null; zone.hidden = true; return; }
    terOuvert = terme;
    try {
      const { extraits } = await apiGet(
        `/glossaire-document/occurrences?${requete({ chemin_source: doc.chemin, terme })}`, API_TIMEOUT_LONG_MS);
      if (terOuvert !== terme) return;
      zone.innerHTML = `<strong>${echapperHtml(terme)}</strong><ul>` + extraits.map((x) =>
        `<li>${x.page ? `p. ${x.page} : ` : ""}…${echapperHtml(x.avant)}<mark>${echapperHtml(x.terme)}</mark>${echapperHtml(x.apres)}…</li>`).join("") + "</ul>";
      zone.hidden = false;
      zone.scrollIntoView({ block: "nearest" });
    } catch (e) {
      erreur(e.message);
    }
  }

  async function importer(corps) {
    const remplacer = $("gloss-remplacer").checked;
    if (remplacer && !window.confirm("Remplacer tous les termes de ce document par ceux-ci ?")) return false;
    $("gloss-reutiliser").open = false;
    return agir(async () => {
      const r = await envoyer("/glossaire-document/import", "POST",
        { chemin_source: doc.chemin, mode: remplacer ? "remplacer" : "ajouter", ...langues(), ...corps });
      return `${r.ajoutes} ajouté${r.ajoutes > 1 ? "s" : ""}`
        + (r.doublons ? `, ${r.doublons} déjà présent${r.doublons > 1 ? "s" : ""}` : "")
        + (r.rejetes ? `, ${r.rejetes} ligne(s) inutilisable(s)` : "");
    });
  }

  // ── Écouteurs ───────────────────────────────────────────────────────────────

  function montrer(cible) {
    ouvrir(cible);
    activerModule("glossaire");   // "module-affiche" rafraîchit la liste, document choisi compris
  }

  document.addEventListener("ouvrir-glossaire", (e) => montrer(e.detail));
  document.addEventListener("module-affiche", (e) => {
    if (e.detail === "glossaire") rafraichir(); else clearTimeout(minuteur);
  });
  document.addEventListener("flags-charges", rafraichir);
  document.addEventListener("doc-actif", (e) => { docBibliotheque = e.detail; });
  $("doc-glossaire").addEventListener("click", () => {
    const d = docBibliotheque;
    // Les options suivent le DOCUMENT (langues et modèle de sa traduction), jamais les menus.
    if (d) montrer({ chemin: d.chemin_source, langueSource: d.langue_source, langueCible: d.langue_cible, modele: d.modele });
  });
  $("gloss-choix").addEventListener("change", () => {
    const choisi = proposes.get($("gloss-choix").value);
    if (choisi) return ouvrir(choisi);
    doc = null;
    clearTimeout(minuteur);
    $("gloss-corps").hidden = true;
  });

  $("gloss-ajout").addEventListener("submit", async (e) => {
    e.preventDefault();
    filtre = "tous";
    const ok = await agir(async () => {
      await envoyer("/glossaire-document/termes", "POST", {
        chemin_source: doc.chemin, source: $("gloss-source").value, cible: $("gloss-cible").value, ...langues(),
      });
      return "Terme ajouté";
    });
    if (!ok) return;
    $("gloss-source").value = "";
    $("gloss-cible").value = "";
    $("gloss-source").focus();
  });
  $("gloss-source").addEventListener("input", () => erreur(""));

  $("gloss-coller").addEventListener("click", async () => {
    const contenu = $("gloss-liste").value;
    if (!contenu.trim()) return;
    const ok = await agir(async () => {
      const r = await envoyer("/glossaire-document/import", "POST",
        { chemin_source: doc.chemin, contenu, format: "liste", ...langues() });
      return `${r.ajoutes} ajouté(s), ${r.doublons} déjà présent(s)` + (r.rejetes ? `, ${r.rejetes} inutilisable(s)` : "");
    });
    if (ok) $("gloss-liste").value = "";
  });

  $("gloss-lignes").addEventListener("change", (e) => {
    const source = e.target.dataset.terme;
    if (!source) return;
    const cible = e.target.value;
    e.target.blur();
    agir(async () => {
      await envoyer("/glossaire-document/termes", "PATCH", { chemin_source: doc.chemin, source, cible });
      return "Traduction enregistrée";
    });
  });
  $("gloss-lignes").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.contexte) montrerContexte(b.dataset.contexte);
    else if (b.dataset.accepter) {
      agir(async () => {
        await envoyer("/glossaire-document/termes", "PATCH",
          { chemin_source: doc.chemin, source: b.dataset.accepter, statut: "accepte" });
        return "Terme accepté";
      });
    } else if (b.dataset.supprimer) {
      agir(() => envoyer(`/glossaire-document/termes?${requete({ chemin_source: doc.chemin, source: b.dataset.supprimer })}`,
        "DELETE").then(() => ""));
    }
  });

  document.querySelectorAll("[data-gloss-tout]").forEach((b) => b.addEventListener("click", () => agir(async () => {
    const r = await envoyer("/glossaire-document/propositions", "POST",
      { chemin_source: doc.chemin, action: b.dataset.glossTout });
    return `${r.traitees} proposition(s) ${b.dataset.glossTout === "accepter" ? "acceptée(s)" : "écartée(s)"}`;
  })));

  document.querySelectorAll("[data-gloss-filtre]").forEach((b) => b.addEventListener("click", () => {
    filtre = b.dataset.glossFiltre;
    if (donnees) rendre(); else majPuces();
  }));

  $("gloss-ia").addEventListener("click", () => agir(async () => {
    if (!doc.modele) throw new Error("Aucun modèle Ollama choisi.");
    $("gloss-ia").disabled = true;
    try {
      await envoyer("/glossaire-document/suggestions", "POST", {
        chemin_source: doc.chemin, modele_ollama: doc.modele,
        langue_source: doc.langueSource || "anglais", langue_cible: doc.langueCible || "français",
      });
    } finally {
      $("gloss-ia").disabled = false;
    }
    return "";
  }));
  $("gloss-ia-annuler").addEventListener("click", () => agir(async () => {
    await envoyer("/glossaire-document/suggestions/annuler", "POST", { chemin_source: doc.chemin });
    return "Arrêt demandé : l'extrait en cours se termine.";
  }));

  $("gloss-reutiliser").addEventListener("toggle", async () => {
    if (!$("gloss-reutiliser").open) return;
    $("gloss-exporter").open = false;
    const zone = $("gloss-sources");
    zone.innerHTML = "";
    try {
      const { sources } = await apiGet(`/glossaire-document/reutilisables?${requete({ chemin_source: doc.chemin })}`);
      const genres = { general: "appliqué à tous les documents", modele: "modèle", document: "autre document" };
      for (const s of sources) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "gloss-choix";
        b.textContent = s.nom;
        const detail = document.createElement("small");
        detail.textContent = `${s.nb_termes} terme(s) · ${genres[s.genre]}`;
        b.appendChild(detail);
        b.addEventListener("click", () => importer({ depuis: s.id }));
        zone.appendChild(b);
      }
    } catch (e) {
      erreur(e.message);
    }
  });
  $("gloss-exporter").addEventListener("toggle", () => {
    if ($("gloss-exporter").open) $("gloss-reutiliser").open = false;
  });
  $("gloss-importer").addEventListener("click", () => $("gloss-fichier").click());
  $("gloss-fichier").addEventListener("change", async () => {
    const fichier = $("gloss-fichier").files[0];
    if (!fichier) return;
    const format = fichier.name.toLowerCase().endsWith(".json") ? "json" : "csv";
    await importer({ contenu: await fichier.text(), format });
    $("gloss-fichier").value = "";
  });

  document.querySelectorAll("[data-gloss-export]").forEach((b) => b.addEventListener("click", () => agir(async () => {
    const format = b.dataset.glossExport;
    const rep = await fetch(`${API_BASE}/glossaire-document/export?${requete({ chemin_source: doc.chemin, format })}`);
    if (!rep.ok) throw new ErreurApi(rep.status, await rep.json().catch(() => ({})));
    const url = URL.createObjectURL(await rep.blob());
    const lien = document.createElement("a");
    lien.href = url;
    lien.download = `${nomFichier(doc.chemin).replace(/\.[^.]+$/, "")}.glossaire.${format}`;
    lien.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    $("gloss-exporter").open = false;
    return `Exporté : ${lien.download} (termes acceptés seulement)`;
  })));

  $("gloss-modele").addEventListener("submit", async (e) => {
    e.preventDefault();
    const ok = await agir(async () => {
      const r = await envoyer("/glossaire-document/modeles", "POST",
        { chemin_source: doc.chemin, nom: $("gloss-modele-nom").value });
      return `Modèle « ${r.nom} » enregistré (${r.nb_termes} termes)`;
    });
    if (ok) { $("gloss-modele-nom").value = ""; $("gloss-exporter").open = false; }
  });
})();
