/*
 * Pages croches d'un scan : toledo les repère (GET /redressement, une page à la fois) et PROPOSE de les redresser.
 * Rien n'est redressé sans la case cochée ; le choix est enregistré tout de suite et le calque en tient compte.
 * blocRedressement(cheminPdf) rend un élément vide qui se remplit, utilisé par l'Accueil et le Parcours.
 */
function blocRedressement(cheminPdf) {
  const bloc = document.createElement("div");
  bloc.className = "rd-bloc";
  const etat = document.createElement("p");
  etat.className = "se-note";
  etat.setAttribute("aria-live", "polite");
  const image = icone("redressement", "mesure");
  image.classList.add("ic-grande");
  let mesureFinie = false;
  const majIcone = () => {
    const coches = [...bloc.querySelectorAll(".rd-page input")];
    image.dataset.etat = !mesureFinie ? "mesure" : !coches.length ? "repos"
      : coches.every((c) => c.checked) ? "droite" : "croche";
  };
  const q = (page) => new URLSearchParams({ chemin_pdf: cheminPdf, page });
  const degres = (angles) => angles.filter(Boolean)
    .map((a) => `${Math.abs(a).toLocaleString("fr-CA", { maximumFractionDigits: 1 })}°`).join(" et ");

  function proposer(m) {
    if (!bloc.querySelector(".rd-alerte")) {
      const alerte = document.createElement("p");
      alerte.className = "rd-alerte";
      alerte.textContent = "Des pages sont croches. Voulez-vous les redresser dans le calque ? L'original n'est pas modifié.";
      bloc.prepend(alerte);
    }
    const ligne = document.createElement("div");
    ligne.className = "rd-page";
    const label = document.createElement("label");
    const coche = document.createElement("input");
    coche.type = "checkbox";
    coche.checked = m.choisie;
    const inclinaison = degres(m.angles);
    label.append(coche, ` Redresser la page ${m.page}${inclinaison ? ` (inclinée de ${inclinaison})` : " (colonnes penchées)"}`);
    coche.addEventListener("change", async () => {
      try { await apiPost("/redressement", { chemin_pdf: cheminPdf, page: m.page, redresser: coche.checked }); }
      catch (e) { coche.checked = !coche.checked; etat.textContent = e.message; }
      majIcone();
    });
    const voir = document.createElement("button");
    voir.type = "button";
    voir.className = "ds-btn ds-btn--sm";
    voir.textContent = "Voir avant / après";
    const images = document.createElement("div");
    images.className = "rd-images";
    images.hidden = true;
    voir.addEventListener("click", () => {
      if (!images.childElementCount) {
        for (const [titre, redresser] of [["Avant", false], ["Après", true]]) {
          const figure = document.createElement("figure");
          const img = document.createElement("img");
          img.src = `${API_BASE}/calque/apercu?${q(m.page)}&redresser=${redresser}`;
          img.alt = `Page ${m.page}, ${titre.toLowerCase()} redressement`;
          const legende = document.createElement("figcaption");
          legende.textContent = titre;
          figure.append(img, legende);
          images.appendChild(figure);
        }
      }
      images.hidden = !images.hidden;
    });
    ligne.append(label, voir);
    bloc.insertBefore(ligne, etat.parentNode === bloc ? etat : null);
    bloc.insertBefore(images, etat.parentNode === bloc ? etat : null);
  }

  (async () => {
    if (featureFlags.export_calque === false) return;
    try {
      let nbPages = 1;
      for (let page = 1; page <= nbPages; page += 1) {
        const m = await apiGet(`/redressement?${q(page)}`, API_TIMEOUT_LONG_MS);
        if (!m.applicable) return;
        nbPages = m.nb_pages;
        if (!etat.parentNode) bloc.appendChild(etat);
        etat.replaceChildren(image, `Vérification des pages croches : ${page}/${nbPages}`);
        if (m.croche) proposer(m);
      }
      mesureFinie = true;
      majIcone();
      etat.replaceChildren(image, bloc.querySelector(".rd-page") ? "" : "Aucune page croche.");
    } catch (e) {
      if (!etat.parentNode) bloc.appendChild(etat);
      etat.textContent = `Pages croches non vérifiées : ${e.message}`;
    }
  })();
  return bloc;
}
