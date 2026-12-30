/*
 * Onglet « PDF-OS » (flag onglet_pdf_os, essai local) : l'application de @nebhron affichée telle quelle dans un cadre,
 * depuis tiers/pdf-os/ (à la racine du dépôt, non versionné, hors de ce que sert le port 5500). Elle ne partage ni les documents ni la bibliothèque de Toledo.
 *
 * Servie sur son propre port (5550) et non par le serveur de l'interface : c'est du code tiers non audité, et une autre
 * origine l'empêche de lire la page de Toledo, son stockage et les réponses de son API (qui n'autorise que le port 5500).
 * Ne pas la remettre sur la même origine.
 */
(() => {
  "use strict";
  const onglet = document.querySelector('.onglet-module[data-module="pdfos"]');
  const cadre = $("pdfos-cadre");

  const ADRESSE = `http://${location.hostname}:5550/`;

  // Le cadre reste vide tant que l'onglet n'a pas été demandé : l'application pèse plus de 20 Mo.
  async function charger() {
    if (featureFlags.onglet_pdf_os !== true || $("module-pdfos").hidden || cadre.src) return;
    // Sans son serveur, le cadre n'afficherait qu'une page d'erreur muette. « no-cors » : on teste seulement qu'il répond.
    let repond = true;
    try { await fetch(ADRESSE, { mode: "no-cors", cache: "no-store" }); } catch { repond = false; }
    $("pdfos-absent").hidden = repond;
    cadre.hidden = !repond;
    if (repond && !cadre.src) cadre.src = ADRESSE;
  }

  document.addEventListener("module-affiche", charger);
  document.addEventListener("flags-charges", () => {
    const actif = featureFlags.onglet_pdf_os === true;
    onglet.hidden = !actif;
    // Flags illisibles (serveur éteint) : garder l'onglet demandé pour la reconnexion.
    if (!actif && Object.keys(featureFlags).length && !$("module-pdfos").hidden) activerModule("import");
    charger();
  });
})();
