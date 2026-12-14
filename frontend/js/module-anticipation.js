// Module E — « Anticipation » : ce qui est envisagé, construit ou livré, plus le rapport d'audit du code.
// Les cartes, les filtres, les épingles et l'ouverture d'une page dans la carte viennent du module partagé
// `anticipation` (vendor/anticipation/, version dans VERSION ; jamais retouché ici : voir CLAUDE.md racine, « Modules
// partagés »). Ce fichier ne fait que le démarrer, une fois, quand l'onglet s'affiche.
// Lecture seule : toledo est local et n'a qu'un utilisateur, donc ni votes ni propositions (le serveur répond
// `readOnly: true`). Cartes et pages : GET /api/anticipation (services/anticipation.py), à partir de anticipation/cards.json.

(() => {
  let demarre = false;

  function demarrer() {
    if (demarre) return;
    demarre = true;
    anticipationDemarrer({
      base: `${API_BASE}/anticipation`,
      cleEpingles: "toledo-antic-epingles",
      prefixeId: "bilbao #",
      suivreTheme: true,
      lectureSeule: "Lecture seule : toledo est local et n'a qu'un utilisateur, donc ni votes ni propositions. Les cartes et les pages sont celles du dossier du projet.",
    });
  }

  document.addEventListener("module-affiche", (e) => { if (e.detail === "anticipation") demarrer(); });
  if (!$("module-anticipation")?.hidden) demarrer(); // onglet restauré au démarrage
})();
