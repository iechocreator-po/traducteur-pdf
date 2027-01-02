/*
 * Pastille « Redimensionner » : largeur et taille du contenu (la barre supérieure ne bouge pas). Le bouton rond la
 * replie ; le libellé dit le réglage courant et le rétablit au clic. Le choix est gardé dans le navigateur.
 */
(() => {
  "use strict";
  const LARGEURS = [["normale", "normale"], ["large", "large"], ["pleine", "pleine"]];
  const TAILLES = [100, 115, 130, 85];
  const racine = document.documentElement;
  const svg = (trace) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${trace}</svg>`;
  const POINTS = [[12, 5, 1.8], [6.5, 9, 1.3], [17.5, 9, 1.5], [12, 12, 2.4], [6, 15, 1.8], [17, 16, 1.2], [11, 19, 1.5]]
    .map(([x, y, r]) => `<circle cx="${x}" cy="${y}" r="${r}" fill="currentColor" stroke="none"/>`).join("");

  const lu = (cle, admises, defaut) => {
    const v = localStorage.getItem(cle);
    return admises.find((a) => String(a) === v) ?? defaut;
  };
  let largeur = lu("redim-largeur", LARGEURS.map(([id]) => id), "normale");
  let taille = lu("redim-taille", TAILLES, 100);
  let ouverte = localStorage.getItem("redim-ouverte") === "1";

  const barre = document.createElement("div");
  barre.className = "redim";
  barre.setAttribute("role", "group");
  barre.setAttribute("aria-label", "Redimensionner le contenu");
  const bouton = (classe, contenu, faire) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = classe;
    b.innerHTML = contenu;
    b.addEventListener("click", faire);
    barre.appendChild(b);
    return b;
  };
  const rond = bouton("redim-rond", svg(POINTS), () => { ouverte = !ouverte; appliquer(); });
  const libelle = bouton("redim-libelle", "", () => { largeur = "normale"; taille = 100; appliquer(); });
  const boutonLargeur = bouton("redim-action redim-largeur", svg('<path d="M3 12h18M7 8l-4 4 4 4M17 8l4 4-4 4"/>'), () => suivante("largeur"));
  const boutonTaille = bouton("redim-action redim-taille", svg('<rect x="4" y="4" width="16" height="12" rx="2"/><path d="M8 20h.01M12 20h.01M16 20h.01"/>'), () => suivante("taille"));

  function suivante(quoi) {
    if (quoi === "largeur") largeur = LARGEURS[(LARGEURS.findIndex(([id]) => id === largeur) + 1) % LARGEURS.length][0];
    else taille = TAILLES[(TAILLES.indexOf(taille) + 1) % TAILLES.length];
    appliquer();
  }

  function appliquer(lueur = true) {
    racine.dataset.largeur = largeur;
    racine.style.setProperty("--zoom-contenu", taille / 100);
    localStorage.setItem("redim-largeur", largeur);
    localStorage.setItem("redim-taille", taille);
    localStorage.setItem("redim-ouverte", ouverte ? "1" : "0");

    const ecarts = [largeur === "normale" ? "" : `Largeur ${largeur}`, taille === 100 ? "" : `${taille} %`].filter(Boolean);
    libelle.textContent = ecarts.join(" · ") || "Redimensionner";
    libelle.disabled = !ecarts.length;
    libelle.title = ecarts.length ? "Revenir à la largeur et à la taille normales" : "";
    for (const b of [libelle, boutonLargeur, boutonTaille]) b.hidden = !ouverte;
    rond.setAttribute("aria-expanded", String(ouverte));
    rond.title = ouverte ? "Replier" : "Redimensionner le contenu";
    rond.setAttribute("aria-label", rond.title);
    boutonLargeur.title = `Changer la largeur (actuelle : ${largeur})`;
    boutonLargeur.setAttribute("aria-label", boutonLargeur.title);
    boutonTaille.title = `Changer la taille (actuelle : ${taille} %)`;
    boutonTaille.setAttribute("aria-label", boutonTaille.title);
    if (lueur) {
      barre.classList.remove("luit");
      void barre.offsetWidth;   // relance l'animation
      barre.classList.add("luit");
    }
  }

  // « Chercher un outil » (habillage planche).
  document.addEventListener("planche-commandes", (e) => {
    for (const [nom, quoi, mots] of [["Changer la largeur du contenu", "largeur", "redimensionner elargir pleine resize width"],
                                     ["Changer la taille du contenu", "taille", "redimensionner zoom agrandir reduire resize"]]) {
      e.detail.push({ nom, mots, groupe: "Affichage", faire: () => { ouverte = true; suivante(quoi); } });
    }
  });

  document.body.appendChild(barre);
  appliquer(false);
})();
