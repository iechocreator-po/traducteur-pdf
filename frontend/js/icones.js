/*
 * Icônes animées qui disent où on en est (redressement, glossaire, calque, zones). Maquette 6, style css/icones.css.
 * HTML : <span class="ic" data-ic="calque" data-etat="repos"></span> ; JS : icone(nom, etat), puis el.dataset.etat.
 * Décoratives (aria-hidden) : l'état est toujours aussi écrit en texte à côté.
 */
const ICONES = {
  redressement: `<g class="page"><rect x="16" y="10" width="32" height="44" rx="3"/><path d="M23 22h18M23 30h18M23 38h12"/></g>
    <path class="balai ac" d="M10 32h44"/><path class="coche ac" d="M38 48l5 5 10-11"/>`,
  glossaire: `<path d="M32 18c-6-5-14-5-22-2v34c8-3 16-3 22 2 6-5 14-5 22-2V16c-8-3-16-3-22 2zM32 18v34"/>
    <path class="feuille ac" d="M32 18c5-4 11-4 16-3v30c-5-1-11-1-16 3"/><path class="signet ac" d="M40 14v18l5-4 5 4V15"/>
    <circle class="pastille" cx="50" cy="14" r="12"/>`,
  calque: `<g class="fond"><rect x="14" y="14" width="36" height="38" rx="3"/><path d="M14 44l10-9 8 7 7-6 11 9"/></g>
    <g class="dessus"><rect class="cadre ac" x="14" y="14" width="36" height="38" rx="3"/>
    <path class="mot" d="M20 22h24"/><path class="mot" d="M20 30h18"/></g>`,
  zones: `<rect x="14" y="8" width="36" height="48" rx="3"/><path d="M21 40h22M21 47h15"/>
    <rect class="zone" x="19" y="15" width="26" height="18" rx="2"/>
    <g class="cadenas ac"><rect x="26" y="23" width="12" height="8" rx="1.5"/><path d="M28.5 23v-2a3.5 3.5 0 017 0v2"/></g>`,
  // Barre d'outils de la Bibliothèque : s'animent au survol et quand l'outil est actif (css/icones.css).
  texte: `<rect x="14" y="8" width="36" height="48" rx="4"/><path class="trait" d="M22 22h20"/><path class="trait t2" d="M22 32h20"/><path class="trait t3" d="M22 42h12"/>`,
  quiz: `<g class="toque"><path d="M6 24l26-12 26 12-26 12z"/><path class="ac" d="M52 28v14"/></g><path d="M18 31v12c8 8 20 8 28 0V31"/>`,
  comparer: `<rect class="gauche" x="8" y="14" width="21" height="36" rx="3"/><rect class="droite ac" x="35" y="14" width="21" height="36" rx="3"/>`,
  miseenpage: `<rect x="10" y="10" width="44" height="44" rx="4"/><rect class="bloc ac" x="17" y="17" width="13" height="13" rx="2"/><path class="trait" d="M37 19h10M37 27h10"/><path class="trait t2" d="M17 38h30M17 46h20"/>`,
  export: `<path d="M12 40v12h40V40"/><g class="fleche ac"><path d="M32 8v30M21 28l11 11 11-11"/></g>`,
  pdf: `<path d="M16 6h22l12 12v40H16z"/><path d="M38 6v12h12"/><g class="fleche ac"><path d="M33 26v20M25 39l8 8 8-8"/></g>`,
  html: `<path class="chevron-g" d="M22 18L8 32l14 14"/><path class="chevron-d" d="M42 18l14 14-14 14"/><path class="ac" d="M37 12L27 52"/>`,
  audio: `<path d="M10 24h10l13-11v38L20 40H10z"/><path class="onde ac" d="M41 25c4 4 4 10 0 14"/><path class="onde t2 ac" d="M48 18c8 8 8 20 0 28"/>`,
  chapitres: `<path class="trait" d="M28 18h26"/><path class="trait t2" d="M28 32h26"/><path class="trait t3" d="M28 46h26"/>
    <g class="ac"><path class="case" d="M9 18l4 4 8-9"/><path class="case t2" d="M9 32l4 4 8-9"/><path class="case t3" d="M9 46l4 4 8-9"/></g>`,
  reglages: `<path d="M9 18h46M9 32h46M9 46h46"/><circle class="curseur c1" cx="22" cy="18" r="6"/><circle class="curseur c2" cx="43" cy="32" r="6"/><circle class="curseur c3" cx="28" cy="46" r="6"/>`,
  coller: `<path d="M22 12h-9v45h38V12h-9"/><rect x="22" y="7" width="20" height="11" rx="3"/>
    <path class="trait ac" d="M22 30h20"/><path class="trait t2 ac" d="M22 39h20"/><path class="trait t3 ac" d="M22 48h12"/>`,
  proposer: `<path class="etincelle ac" d="M27 12l5 15 15 5-15 5-5 15-5-15-15-5 15-5z"/><path class="etincelle t2" d="M49 40l2.500 7 7 2.500-7 2.500-2.500 7-2.500-7-7-2.500 7-2.500z"/>`,
  reutiliser: `<rect x="9" y="19" width="31" height="37" rx="4"/><rect class="copie ac" x="24" y="8" width="31" height="37" rx="4"/>`,
  sablier: `<path d="M18 8h28M18 56h28M20 8c0 14 12 16 12 24s-12 10-12 24M44 8c0 14-12 16-12 24s12 10 12 24"/><path class="ac" d="M26 18h12M32 32v8M25 50h14"/>`,
  signer: `<path d="M8 54h48"/><g class="plume"><path d="M16 46l4-14 24-24 10 10-24 24z"/></g><path class="paraphe ac" d="M10 48c8-8 10 4 18-2s10 2 18-3"/>`,
};

function dessinerIcone(span) {
  span.setAttribute("aria-hidden", "true");
  span.innerHTML = `<svg viewBox="0 0 64 64">${ICONES[span.dataset.ic]}</svg>`;
}

function icone(nom, etat = "repos") {
  const span = document.createElement("span");
  span.className = "ic";
  span.dataset.ic = nom;
  span.dataset.etat = etat;
  dessinerIcone(span);
  return span;
}

/** État du glossaire d'un document d'après ses termes. */
const etatGlossaire = (nb, attente) => (attente ? "valider" : nb ? "pret" : "repos");

document.querySelectorAll(".ic[data-ic]").forEach(dessinerIcone);

// Un message d'attente s'écrit « ⏳ … » partout : l'emoji est remplacé ici par le sablier de l'application.
function habillerAttente(noeud) {
  const parent = noeud.parentNode;
  if (!parent || parent.nodeName === "OPTION" || !noeud.nodeValue.startsWith("⏳")) return;
  noeud.nodeValue = noeud.nodeValue.replace(/^⏳\s*/, "");
  parent.insertBefore(icone("sablier"), noeud);
}
function habillerAttentes(racine) {
  if (racine.nodeType === Node.TEXT_NODE) return habillerAttente(racine);
  const textes = document.createTreeWalker(racine, NodeFilter.SHOW_TEXT);
  const liste = [];
  while (textes.nextNode()) liste.push(textes.currentNode);
  liste.forEach(habillerAttente);
}
new MutationObserver((mutations) => {
  for (const m of mutations) {
    if (m.type === "characterData") habillerAttente(m.target);
    else m.addedNodes.forEach(habillerAttentes);
  }
}).observe(document.documentElement, { subtree: true, childList: true, characterData: true });
