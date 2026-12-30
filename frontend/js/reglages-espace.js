// Carte « Espace disque » des Réglages (services/espace.py) : taille par document, mise à la corbeille.
// Aussi : proposerCorbeille(), appelée après « Supprimer » dans « Vos traductions » (js/module-import.js).

function tailleLisible(octets) {
  if (octets >= 1e9) return `${(octets / 1e9).toFixed(1).replace(".", ",")} Go`;
  if (octets >= 1e6) return `${Math.round(octets / 1e6)} Mo`;
  if (octets > 0) return `${Math.max(1, Math.round(octets / 1e3))} ko`;
  return "0 ko";
}

// Met le dossier à la corbeille et annonce la disparition de chacun de ses documents : sans ce signal, la
// Bibliothèque continuerait d'afficher un texte qui n'existe plus.
async function jeterDossier(id) {
  const docs = (await apiGet("/bibliotheque")).documents
    .filter((d) => (d.chemin_source || "").includes(`/backend/uploads/${id}/`));
  const bilan = await apiPost("/espace/supprimer", { id }, API_TIMEOUT_LONG_MS);
  for (const d of docs) {
    document.dispatchEvent(new CustomEvent("document-supprime", { detail: { chemin_sortie: d.chemin_sortie } }));
  }
  return bilan;
}

async function proposerCorbeille(doc) {
  const trouve = (doc.chemin_source || "").match(/\/backend\/uploads\/([0-9a-f]{16})\//);
  if (!trouve) return;   // chemin absolu : ces fichiers sont ceux de l'utilisateur, on n'y touche pas
  if (!confirm("Mettre aussi les fichiers à la corbeille ?\n\nTout le dossier de ce document part : la source, les traductions (tous modèles) et les exports.\n\n« Annuler » les conserve.")) return;
  try {
    await jeterDossier(trouve[1]);
  } catch (e) {
    alert(`Fichiers conservés : ${e.message}`);
  }
}

(function () {
  const resume = $("espace-resume");
  const liste = $("espace-liste");
  const tout = $("espace-tout");

  function bouton(texte, action) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "ds-btn ds-btn--sm";
    b.textContent = texte;
    b.addEventListener("click", async () => {
      b.disabled = true;
      await action();
      b.disabled = false;
    });
    return b;
  }

  async function executer(action) {
    let bilan;
    try {
      bilan = await action();
    } catch (e) {
      alert(e.message);
      return;
    }
    await rafraichir();
    const sautes = bilan.ignores.length ? ` · ${bilan.ignores.length} document(s) sauté(s) : ${bilan.ignores[0].raison}` : "";
    resume.textContent += ` · ${tailleLisible(bilan.octets)} mis à la corbeille${sautes}`;
    document.dispatchEvent(new CustomEvent("traductions-relancer"));
  }

  const nettoyer = (corps) => executer(() => apiPost("/espace/nettoyer", corps, API_TIMEOUT_LONG_MS));

  function ligne(d) {
    const li = document.createElement("li");
    const nom = document.createElement("span");
    nom.className = "espace-nom";
    nom.textContent = d.nom;
    nom.title = d.nom;
    const taille = document.createElement("span");
    taille.className = "aide";
    taille.textContent = tailleLisible(d.taille)
      + (d.liberable ? ` · ${tailleLisible(d.liberable)} libérable` : "")
      + (d.dans_bibliotheque ? "" : " · hors Bibliothèque");
    li.append(nom, taille);
    if (d.liberable) li.append(bouton("Libérer", () => nettoyer({ id: d.id })));
    li.append(bouton("Tout jeter", async () => {
      if (!confirm(`Mettre « ${d.nom} » à la corbeille ?\n\nSource, traductions et exports : ${tailleLisible(d.taille)}.`)) return;
      await executer(() => jeterDossier(d.id));
    }));
    return li;
  }

  async function rafraichir() {
    let data;
    try {
      data = await apiGet("/espace", API_TIMEOUT_LONG_MS);
    } catch (e) {
      data = null;
    }
    if (!data) {
      resume.textContent = "Taille indisponible : le backend ne répond pas.";
      liste.replaceChildren();
      tout.disabled = true;
      return;
    }
    resume.textContent = `${tailleLisible(data.total)} au total, dont ${tailleLisible(data.liberable)} libérables`;
    tout.disabled = !data.liberable;
    liste.replaceChildren(...data.documents.map(ligne));
  }

  tout.addEventListener("click", async () => {
    tout.disabled = true;
    await nettoyer({});
  });
  $("bouton-reglages").addEventListener("click", rafraichir);
})();
