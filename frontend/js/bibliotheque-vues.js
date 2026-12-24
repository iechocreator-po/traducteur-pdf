/*
 * Bibliothèque : une seule zone de contenu, « Texte » ou « Résumé & quiz », la barre d'outils du document et
 * l'état du glossaire. La liste, la lecture et les fiches restent dans module-bibliotheque.js.
 */
(() => {
  let doc = null;
  let vue = "texte";

  function choisir(nom) {
    // Sans mode avancé, il n'y a pas de fiches.
    vue = nom === "fiche" && doc && document.documentElement.classList.contains("avance") ? "fiche" : "texte";
    const fiche = vue === "fiche";
    if (fiche) document.dispatchEvent(new CustomEvent("fermer-mise-en-page"));
    $("biblio-ia").hidden = !fiche;
    $("lecture-corps").hidden = fiche || $("doc-vue-interactive").getAttribute("aria-pressed") === "true";
    $("vue-texte").setAttribute("aria-selected", String(!fiche));
    $("vue-fiche").setAttribute("aria-selected", String(fiche));
  }

  async function majGlossaire() {
    const courant = doc;
    const bouton = $("doc-glossaire");
    const image = $("doc-gloss-icone");
    image.dataset.etat = "repos";
    bouton.querySelector(".bt-texte").textContent = "Glossaire";
    if (!doc?.chemin_source) return;
    try {
      const g = await apiGet(`/glossaire-document?${new URLSearchParams({ chemin_source: doc.chemin_source })}`, API_TIMEOUT_LONG_MS);
      if (courant !== doc) return;
      const attente = g.termes.filter((t) => t.statut === "a_valider").length;
      image.dataset.etat = etatGlossaire(g.termes.length - attente, attente);
      if (g.termes.length) {
        bouton.querySelector(".bt-texte").textContent = attente ? `Glossaire (${attente} à valider)` : `Glossaire (${g.termes.length})`;
      }
    } catch { /* source introuvable : l'onglet Glossaire dira pourquoi */ }
  }

  // Actions portées par l'Accueil (js/module-import.js) : ses documents terminés n'y sont plus listés.
  $("doc-pages").addEventListener("click", () => document.dispatchEvent(new CustomEvent("modifier-pages", { detail: doc.chemin_source })));
  $("doc-chapitres").addEventListener("click", () => document.dispatchEvent(new CustomEvent("completer-chapitres", { detail: doc })));
  $("doc-supprimer").addEventListener("click", () => document.dispatchEvent(new CustomEvent("supprimer-document", { detail: doc })));
  $("vue-texte").addEventListener("click", () => {
    document.dispatchEvent(new CustomEvent("fermer-mise-en-page"));
    choisir("texte");
  });
  $("vue-fiche").addEventListener("click", () => choisir("fiche"));
  $("doc-comparer").addEventListener("click", () => {
    document.dispatchEvent(new CustomEvent("fermer-mise-en-page"));
    choisir("texte");
  });
  document.addEventListener("montrer-lecture", () => choisir("texte"));
  $("avance-toggle").addEventListener("change", () => choisir(vue));
  document.addEventListener("doc-actif", (e) => {
    doc = e.detail;
    $("biblio-outils").hidden = !doc;
    $("doc-pages").hidden = !doc || estMarkdown(doc.chemin_source);
    if (!doc) {                         // document supprimé : retour à l'écran vide
      for (const id of ["lecture-bandeau", "lecture-infos", "lecture-echec", "barre-audio"]) $(id).hidden = true;
      $("lecture-vide").hidden = false;
    }
    choisir("texte");
    majGlossaire();
  });
  // Retour sur l'onglet : le glossaire a pu changer.
  document.addEventListener("module-affiche", (e) => { if (e.detail === "bibliotheque" && doc) majGlossaire(); });
})();
