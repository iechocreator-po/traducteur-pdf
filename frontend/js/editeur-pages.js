/*
 * Édition des pages d'un PDF : retirer, ajouter les pages d'un autre PDF (fusion), puis enregistrer un NOUVEAU
 * fichier (services/edition_pages.py). La fenêtre ne tient qu'une liste ordonnée de pages ; le serveur fait le reste.
 * S'ouvre par l'événement « modifier-pages » (détail : chemin du PDF).
 */
(() => {
  const dialogue = $("ep-dialogue");
  let pages = [];        // { chemin, nom, page, retiree }
  let insertion = null;  // index où insérer les prochaines pages (null : à la fin)
  let occupe = false;

  const gardees = () => pages.filter((p) => !p.retiree);
  const statut = (texte) => { $("ep-statut").textContent = texte; };

  function majResume() {
    const n = gardees().length;
    const retirees = pages.length - n;
    $("ep-resume").textContent = `${n} page${n > 1 ? "s" : ""} dans le nouveau PDF`
      + (retirees ? ` · ${retirees} retirée${retirees > 1 ? "s" : ""}` : "");
    $("ep-enregistrer").disabled = occupe || n === 0;
  }

  /* Bouton « ➕ » entre deux pages : choisit l'endroit et ouvre aussitôt le sélecteur de fichier. */
  function creerInsertion(index) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "ep-inserer";
    b.textContent = "+";
    const ou = index === 0 ? "avant la première page"
      : index === pages.length ? "à la fin" : `entre les positions ${index} et ${index + 1}`;
    b.title = `Insérer un PDF ${ou}`;
    b.setAttribute("aria-label", b.title);
    b.addEventListener("click", () => { insertion = index; $("ep-fichier").click(); });
    return b;
  }

  function rendre() {
    const grille = $("ep-grille");
    const defilement = grille.scrollTop;
    grille.innerHTML = "";
    pages.forEach((p, i) => {
      const carte = document.createElement("figure");
      carte.className = "ep-page" + (p.retiree ? " retiree" : "");
      const image = document.createElement("div");
      image.className = "ep-vignette";
      const img = document.createElement("img");
      img.loading = "lazy";
      img.alt = `${p.nom}, page ${p.page}`;
      img.src = `${API_BASE}/edition-pdf/vignette?${new URLSearchParams({ chemin_pdf: p.chemin, page: p.page })}`;
      image.appendChild(img);
      const legende = document.createElement("figcaption");
      legende.textContent = `${i + 1}. ${p.nom} · p. ${p.page}`;
      legende.title = p.chemin;
      const bouton = document.createElement("button");
      bouton.type = "button";
      bouton.className = "ds-btn ds-btn--sm" + (p.retiree ? "" : " ds-btn--danger");
      bouton.textContent = p.retiree ? "↩ Rétablir" : "✕ Retirer";
      bouton.addEventListener("click", () => { p.retiree = !p.retiree; rendre(); });
      carte.append(image, legende, bouton);
      const emplacement = document.createElement("div");
      emplacement.className = "ep-emplacement";
      emplacement.append(creerInsertion(i), carte);
      grille.appendChild(emplacement);
    });
    if (pages.length) grille.appendChild(creerInsertion(pages.length));  // case à part : les vignettes restent égales
    grille.scrollTop = defilement;
    majResume();
  }

  async function ajouter(chemin) {
    const info = await apiGet(`/edition-pdf/info?${new URLSearchParams({ chemin_pdf: chemin })}`, API_TIMEOUT_LONG_MS);
    const nouvelles = Array.from({ length: info.nb_pages }, (_, i) => ({ chemin: info.chemin, nom: info.nom, page: i + 1, retiree: false }));
    const position = insertion === null ? pages.length : insertion;
    pages.splice(position, 0, ...nouvelles);
    if (insertion !== null) insertion += nouvelles.length;
    rendre();
  }

  async function ouvrir(chemin) {
    pages = [];
    insertion = null;
    occupe = false;
    $("ep-resultat").hidden = true;
    $("ep-nom").value = `${nomFichier(chemin).replace(/\.pdf$/i, "")}_modifie`;
    statut("⏳ Lecture des pages…");
    rendre();
    dialogue.showModal();
    try {
      await ajouter(chemin);
      statut("");
    } catch (e) {
      statut(`❌ ${e.message}`);
    }
  }

  $("ep-ajouter").addEventListener("click", () => { insertion = null; $("ep-fichier").click(); });
  $("ep-fichier").addEventListener("change", async (e) => {
    const fichiers = [...e.target.files];
    e.target.value = "";
    for (const fichier of fichiers) {
      statut(`⏳ Envoi de ${fichier.name}…`);
      try {
        const form = new FormData();
        form.append("fichier", fichier);
        const rep = await fetch(`${API_BASE}/upload`, { method: "POST", body: form });
        const data = await rep.json().catch(() => ({}));
        if (!rep.ok) throw new Error(data.detail || `Erreur HTTP ${rep.status}`);
        await ajouter(data.chemin);
        statut("");
      } catch (err) {
        statut(`❌ ${fichier.name} : ${err.message}`);
      }
    }
  });

  $("ep-enregistrer").addEventListener("click", async () => {
    occupe = true;
    majResume();
    statut("⏳ Écriture du PDF…");
    try {
      const r = await apiPost("/edition-pdf",
        { pages: gardees().map(({ chemin, page }) => ({ chemin, page })), nom: $("ep-nom").value }, API_TIMEOUT_LONG_MS);
      statut("");
      $("ep-resultat").hidden = false;
      $("ep-resultat-texte").textContent = `✅ ${r.nom} écrit (${r.nb_pages} page${r.nb_pages > 1 ? "s" : ""}). Les fichiers d'origine sont intacts.`;
      $("ep-resultat-texte").title = r.chemin;
      $("ep-traduire").onclick = () => {
        dialogue.close();
        document.dispatchEvent(new CustomEvent("ajouter-au-lot", { detail: r.chemin }));
        activerModule("import");
      };
      $("ep-telecharger").onclick = () => telechargerFichier(r.chemin).catch((err) => statut(`❌ ${err.message}`));
    } catch (e) {
      statut(`❌ ${e.message}`);
    } finally {
      occupe = false;
      majResume();
    }
  });

  $("ep-fermer").addEventListener("click", () => dialogue.close());
  document.addEventListener("modifier-pages", (e) => ouvrir(e.detail));
})();
