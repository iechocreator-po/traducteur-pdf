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
