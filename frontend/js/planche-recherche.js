/*
 * Recherche d'outil (⌘K ou Ctrl+K) de l'habillage planche : les modules visibles, les réglages et les actions sur le
 * document ouvert. Chaque fournisseur ajoute les siennes en répondant à l'événement « planche-commandes ».
 */
(function () {
  "use strict";
  const dialogue = $("cmd-dialogue");
  const saisie = $("cmd-saisie");
  const liste = $("cmd-liste");
  let commandes = [];
  let trouvees = [];
  let choix = 0;

  // Sans accents ni casse : « decouper » trouve « Découper ».
  const plat = (t) => t.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

  function rassembler() {
    const tout = [];
    document.dispatchEvent(new CustomEvent("planche-commandes", { detail: tout }));
    for (const onglet of document.querySelectorAll(".onglet-module")) {
      if (onglet.hidden) continue;
      tout.push({ nom: onglet.textContent.trim(), groupe: "Aller à", faire: () => activerModule(onglet.dataset.module) });
    }
    tout.push({ nom: "Réglages", groupe: "Aller à", faire: () => $("bouton-reglages").click() });
    return tout;
  }

  function filtrer() {
    const mots = plat(saisie.value).split(/\s+/).filter(Boolean);
    trouvees = commandes.filter((c) => mots.every((m) => plat(`${c.nom} ${c.groupe} ${c.mots || ""}`).includes(m)));
    trouvees.sort((a, b) => !!a.raison - !!b.raison);   // ce qui marche d'abord
    choix = 0;
    liste.replaceChildren(...trouvees.map((c, i) => {
      const li = document.createElement("li");
      li.id = `cmd-${i}`;
      li.setAttribute("role", "option");
      const nom = document.createElement("span");
      nom.textContent = c.nom;
      const groupe = document.createElement("small");
      groupe.textContent = c.raison || c.groupe;
      if (c.raison) li.setAttribute("aria-disabled", "true");
      li.append(nom, groupe);
      li.addEventListener("click", () => lancer(i));
      return li;
    }));
    if (!trouvees.length) {
      const li = document.createElement("li");
      li.className = "cmd-vide";
      li.textContent = "Aucun outil de ce nom.";
      liste.append(li);
    }
    marquer();
  }

  function marquer() {
    [...liste.children].forEach((li, i) => li.setAttribute("aria-selected", String(i === choix && !!trouvees.length)));
    saisie.setAttribute("aria-activedescendant", trouvees.length ? `cmd-${choix}` : "");
    if (liste.children[choix]) liste.children[choix].scrollIntoView({ block: "nearest" });
  }

  function lancer(i) {
    const commande = trouvees[i];
    if (!commande || commande.raison) return;   // non disponible : la raison est affichée sur la ligne
    dialogue.close();   // avant d'agir : certaines commandes ouvrent leur propre fenêtre
    commande.faire();
  }

  function ouvrir() {
    // Pas par-dessus une autre fenêtre : la commande choisie agirait derrière elle.
    if (dialogue.open || document.querySelector("dialog[open]") || !$("reglages-overlay").hidden) return;
    commandes = rassembler();
    saisie.value = "";
    filtrer();
    dialogue.showModal();
    saisie.focus();
  }

  saisie.addEventListener("input", filtrer);
  saisie.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); lancer(choix); }
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && trouvees.length) {
      e.preventDefault();
      choix = (choix + (e.key === "ArrowDown" ? 1 : trouvees.length - 1)) % trouvees.length;
      marquer();
    }
  });
  dialogue.addEventListener("click", (e) => { if (e.target === dialogue) dialogue.close(); });
  $("cmd-bouton").addEventListener("click", ouvrir);
  document.addEventListener("keydown", (e) => {
    if (!(e.metaKey || e.ctrlKey) || e.altKey || e.key.toLowerCase() !== "k") return;
    if (!document.documentElement.classList.contains("planche")) return;
    e.preventDefault();
    ouvrir();
  });
})();
