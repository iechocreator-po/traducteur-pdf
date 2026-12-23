/*
 * Éditeur de zones du calque : sur la page d'origine, on dessine ce que la détection n'a pas bien fait.
 * « Conserver l'original » (rien n'y est touché) ou « Lire comme un bloc » (relu seul, posé comme un paragraphe).
 * Chaque changement est enregistré tout de suite (POST /calque/zones) ; le calque suivant en tient compte.
 * Ouvert par la Bibliothèque et le Parcours : ouvrirZonesCalque(cheminPdf, relancer).
 */
(() => {
  const NS = "http://www.w3.org/2000/svg";
  const NOMS = { conserver: "Conserver", bloc: "Bloc" };
  let dialog = null;
  let chemin = "";
  let page = 1;
  let nbPages = 1;
  let zones = [];
  let relancer = null;
  let trace = null;   // zone en cours de dessin : { x, y, rect }

  const el = (id) => dialog.querySelector(`#cz-${id}`);
  const dire = (texte) => { el("etat").textContent = texte; };

  function construire() {
    dialog = document.createElement("dialog");
    dialog.className = "cz-dialog";
    dialog.setAttribute("aria-label", "Zones du calque");
    dialog.innerHTML = `
      <div class="cz-barre">
        <strong><span class="ic" data-ic="zones" data-etat="dessin"></span>Zones du calque</strong>
        <label><input type="radio" name="cz-type" value="conserver" checked> Conserver l'original</label>
        <label><input type="radio" name="cz-type" value="bloc"> Lire comme un bloc (scans)</label>
        <span class="cz-pages">
          <button type="button" class="ds-btn ds-btn--sm" id="cz-prec" aria-label="Page précédente">‹</button>
          <span id="cz-num"></span>
          <button type="button" class="ds-btn ds-btn--sm" id="cz-suiv" aria-label="Page suivante">›</button>
        </span>
      </div>
      <p class="cz-aide">Glissez sur la page pour dessiner une zone ; cliquez une zone pour la retirer.</p>
      <div class="cz-scene"><div class="cz-page">
        <img id="cz-image" alt="Page d'origine" draggable="false">
        <svg id="cz-calque" viewBox="0 0 1 1" preserveAspectRatio="none"></svg>
      </div></div>
      <div class="cz-barre">
        <span id="cz-etat" aria-live="polite"></span>
        <button type="button" class="ds-btn ds-btn--sm" id="cz-vider">Effacer les zones de la page</button>
        <button type="button" class="ds-btn ds-btn--sm" id="cz-refaire">Refaire le calque</button>
        <button type="button" class="ds-btn ds-btn--sm" id="cz-fermer">Fermer</button>
      </div>`;
    document.body.appendChild(dialog);
    dessinerIcone(dialog.querySelector(".ic"));

    el("prec").addEventListener("click", () => charger(page - 1));
    el("suiv").addEventListener("click", () => charger(page + 1));
    el("vider").addEventListener("click", () => { zones = []; dessiner(); enregistrer(); });
    el("fermer").addEventListener("click", () => dialog.close());
    el("refaire").addEventListener("click", () => { dialog.close(); if (relancer) relancer(); });

    const svg = el("calque");
    const point = (e) => {
      const r = svg.getBoundingClientRect();
      const borne = (v) => Math.min(1, Math.max(0, v));
      return { x: borne((e.clientX - r.left) / r.width), y: borne((e.clientY - r.top) / r.height) };
    };
    svg.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      const i = e.target.dataset.index;
      if (i !== undefined) { zones.splice(Number(i), 1); dessiner(); enregistrer(); return; }
      svg.setPointerCapture(e.pointerId);
      const p = point(e);
      trace = { ...p, rect: [p.x, p.y, p.x, p.y] };
    });
    svg.addEventListener("pointermove", (e) => {
      if (!trace) return;
      const p = point(e);
      trace.rect = [Math.min(trace.x, p.x), Math.min(trace.y, p.y), Math.max(trace.x, p.x), Math.max(trace.y, p.y)];
      dessiner();
    });
    const fin = () => {
      if (!trace) return;
      const [x0, y0, x1, y1] = trace.rect;
      const type = dialog.querySelector("input[name=cz-type]:checked").value;
      trace = null;
      const assezGrande = x1 - x0 > 0.008 && y1 - y0 > 0.008;
      if (assezGrande) zones.push({ type, rect: [x0, y0, x1, y1] });
      dessiner();
      if (assezGrande) enregistrer();
    };
    svg.addEventListener("pointerup", fin);
    svg.addEventListener("pointercancel", () => { trace = null; dessiner(); });
  }

  function forme(nom, attributs, texte) {
    const n = document.createElementNS(NS, nom);
    for (const [k, v] of Object.entries(attributs)) n.setAttribute(k, v);
    if (texte) n.textContent = texte;
    return n;
  }

  function dessiner() {
    const svg = el("calque");
    dialog.querySelector(".ic").dataset.etat = zones.length && !trace ? "garde" : "dessin";
    svg.replaceChildren();
    const tout = trace ? [...zones, { type: dialog.querySelector("input[name=cz-type]:checked").value, rect: trace.rect }] : zones;
    tout.forEach((z, i) => {
      const [x0, y0, x1, y1] = z.rect;
      const r = forme("rect", { x: x0, y: y0, width: x1 - x0, height: y1 - y0, class: `cz-zone cz-${z.type}` });
      if (i < zones.length) r.dataset.index = i;
      r.appendChild(forme("title", {}, `${NOMS[z.type]} : cliquer pour retirer`));
      svg.appendChild(r);
    });
  }

  async function enregistrer() {
    const pourPage = page;
    try {
      await apiPost("/calque/zones", { chemin_pdf: chemin, page: pourPage, zones });
      dire(`Enregistré : ${zones.length} zone(s) sur la page ${pourPage}.`);
    } catch (e) {
      dire(`❌ Non enregistré : ${e.message}`);
    }
  }

  async function charger(numero) {
    if (numero < 1 || numero > nbPages) return;
    const pourChemin = chemin;
    const q = `chemin_pdf=${encodeURIComponent(chemin)}&page=${numero}`;
    dire("⏳ Chargement de la page…");
    try {
      const r = await apiGet(`/calque/zones?${q}`);
      if (pourChemin !== chemin) return;   // fermée puis rouverte sur un autre PDF : réponse périmée
      page = numero;
      nbPages = r.nb_pages;
      zones = r.zones;
      el("image").src = `${API_BASE}/calque/apercu?${q}`;
      el("num").textContent = `Page ${page} / ${nbPages}`;
      el("prec").disabled = page <= 1;
      el("suiv").disabled = page >= nbPages;
      dessiner();
      dire("");
    } catch (e) {
      dire(`❌ ${e.message}`);
    }
  }

  window.ouvrirZonesCalque = (cheminPdf, surRefaire) => {
    if (!dialog) construire();
    chemin = cheminPdf;
    relancer = surRefaire;
    zones = [];
    page = 1;
    nbPages = 1;
    el("image").removeAttribute("src");
    el("calque").replaceChildren();
    dialog.showModal();
    charger(1);
  };
})();
