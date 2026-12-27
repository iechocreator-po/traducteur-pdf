/*
 * Habillage « planche » (flag interface_planche) : pose `html.planche` (css/planche/planche.css) et tient la barre
 * d'outils, qui liste les sections du module affiché. Rien n'est déplacé ni réécrit dans les modules.
 *
 * Le dernier état du flag est mémorisé (localStorage « toledo-planche ») pour que le script du <head> habille la page
 * avant le premier rendu. La planche remplace les styles visuels : `data-style` est retiré tant qu'elle est active, la
 * préférence « style » n'est jamais effacée et revient dès que le flag retombe.
 */
(function () {
  "use strict";
  const racine = document.documentElement;
  const outils = document.getElementById("planche-outils");
  // La Bibliothèque et la vue Document ont leurs propres barres : pas d'outils au-dessus.
  const SANS_OUTILS = ["module-bibliotheque", "module-document"];
  // Position du halo selon le module : la lumière de la planche suit la tâche.
  const LUMIERE = { import: "62%", flux: "74%", bibliotheque: "40%", glossaire: "50%", illustrations: "82%", laboratoire: "90%", chronique: "24%", anticipation: "12%", pdf: "66%" };
  let minuterie = null;

  function visible(el) {
    return el.getClientRects().length > 0;
  }

  function dessinerOutils() {
    const module = document.querySelector("main.module:not([hidden])");
    const titres = module && !SANS_OUTILS.includes(module.id)
      ? [...module.querySelectorAll("h2")].filter(visible) : [];
    const noms = titres.map((t) => t.textContent.trim().replace(/\s+/g, " "));
    const signature = `${module && module.id}|${noms.join("|")}`;
    // Sans ce garde-fou, réécrire les boutons à chaque rafraîchissement de progression ferait perdre le focus.
    if (outils.dataset.signature === signature) return;
    outils.dataset.signature = signature;
    outils.replaceChildren(...titres.map((titre, i) => {
      const bouton = document.createElement("button");
      bouton.type = "button";
      bouton.textContent = noms[i];
      bouton.addEventListener("click", () => titre.scrollIntoView({ behavior: "smooth", block: "center" }));
      return bouton;
    }));
    outils.hidden = titres.length < 2;
  }

  function planifier() {
    if (!racine.classList.contains("planche")) return;
    clearTimeout(minuterie);
    minuterie = setTimeout(dessinerOutils, 120);
  }

  function retirerStyle() {
    if (racine.classList.contains("planche")) racine.removeAttribute("data-style");
  }

  // localStorage peut être refusé (navigation privée, quota) : l'habillage s'applique quand même, seule la mémoire
  // d'un chargement à l'autre est perdue (PC-12).
  function memoriser(cle, valeur) {
    try { localStorage.setItem(cle, valeur); } catch (e) { console.warn("planche : préférence non mémorisée", e); }
  }

  function lire(cle) {
    try { return localStorage.getItem(cle); } catch { return null; }
  }

  function appliquer(actif) {
    racine.classList.toggle("planche", actif);
    memoriser("toledo-planche", actif ? "1" : "0");
    if (actif) {
      retirerStyle();
      planifier();
    } else {
      outils.hidden = true;
      // Sans cet oubli, réactiver l'habillage sans recharger laisserait la barre cachée (mêmes sections = pas de redessin).
      delete outils.dataset.signature;
      const style = lire("style");
      if (style && style !== "classique") racine.setAttribute("data-style", style);
    }
  }

  document.addEventListener("flags-charges", () => {
    // Backend injoignable : featureFlags est vide, on garde l'habillage mémorisé plutôt que de le faire sauter.
    if (Object.keys(featureFlags).length) appliquer(featureFlags.interface_planche === true);
    else planifier();
  });
  document.addEventListener("style-change", retirerStyle);
  document.addEventListener("module-affiche", (e) => {
    racine.style.setProperty("--gx", LUMIERE[e.detail] || "70%");
    planifier();
  });
  new MutationObserver(planifier).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["hidden"] });
})();
