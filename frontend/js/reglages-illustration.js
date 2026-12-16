/**
 * ⚙ Réglages — moteurs d'image de « Illustrer » (flag illustration_recit) : ComfyUI local et API cloud.
 *
 * Le consentement cloud est enregistré par le backend (POST /illustration/reglages/cloud) et revérifié à CHAQUE envoi :
 * l'interrupteur n'est que la façon de le donner ou de le retirer. La clé n'est jamais relue du serveur (le champ reste
 * vide ; « clé définie » s'affiche) et n'est jamais mémorisée dans le navigateur.
 */
(function () {
  const statut = (t) => { $("regl-illu-statut").textContent = t || ""; };
  const voir = () => featureFlags.illustration_recit === true;

  function afficher(r, moteurs) {
    $("regl-illu-comfy-url").value = r.comfyui_url || "";
    $("regl-illu-comfy-modele").value = r.comfyui_checkpoint || "";
    $("regl-illu-cloud-url").value = r.cloud_url || "";
    $("regl-illu-cloud-modele").value = r.cloud_modele || "";
    $("regl-illu-cloud-cle").value = "";
    $("regl-illu-cloud-cle").placeholder = r.cloud_cle_definie ? "clé définie — saisir pour la remplacer" : "saisir pour la définir";
    $("regl-illu-retirer-cle").disabled = !r.cloud_cle_definie;
    const actif = r.cloud_autorise === true;
    $("regl-illu-cloud-toggle").checked = actif;
    $("regl-illu-cloud-switch").classList.toggle("is-on", actif);
    $("regl-illu-cloud-state").textContent = actif ? "ON" : "OFF";
    $("regl-illu-cloud-etat").textContent = actif && r.cloud_date
      ? `Autorisé le ${new Date(r.cloud_date).toLocaleString("fr-CA")}.`
      : r.cloud_cle_definie ? "Clé définie, envoi non autorisé." : "Aucune clé définie.";
    const comfy = (moteurs || []).find((m) => m.id === "comfyui");
    $("regl-illu-comfy-etat").textContent = comfy
      ? (comfy.disponible ? "✓ ComfyUI répond." : `⚠ ${comfy.raison}`) : "";
  }

  async function charger() {
    $("reglages-carte-illustration").hidden = !voir();
    if (!voir()) return;
    try {
      const d = await apiGet("/illustration/moteurs");
      afficher(d.reglages, d.moteurs);
    } catch (e) { statut(`⚠ ${e.message}`); }
  }

  async function apiMaj(methode, route, corps) {
    const rep = await fetch(`${API_BASE}${route}`, {
      method: methode, headers: { "Content-Type": "application/json" }, body: JSON.stringify(corps),
    });
    const data = await rep.json().catch(() => ({}));
    if (!rep.ok) throw new ErreurApi(rep.status, data);
    return data;
  }

  $("regl-illu-enregistrer").addEventListener("click", async () => {
    const corps = {
      comfyui_url: $("regl-illu-comfy-url").value.trim() || null,
      comfyui_checkpoint: $("regl-illu-comfy-modele").value.trim(),
      cloud_url: $("regl-illu-cloud-url").value.trim() || null,
      cloud_modele: $("regl-illu-cloud-modele").value.trim() || null,
    };
    const cle = $("regl-illu-cloud-cle").value.trim();
    if (cle) corps.cloud_cle = cle;
    try {
      await apiMaj("PUT", "/illustration/reglages", corps);
      statut("✓ Réglages enregistrés.");
      await charger();
      document.dispatchEvent(new CustomEvent("moteurs-image-changes"));
    } catch (e) { statut(`⚠ ${e.message}`); }
  });

  $("regl-illu-retirer-cle").addEventListener("click", async () => {
    if (!confirm("Retirer la clé d'API ? Le consentement cloud sera aussi retiré.")) return;
    try {
      await apiMaj("PUT", "/illustration/reglages", { retirer_cle: true });
      statut("✓ Clé retirée.");
      await charger();
      document.dispatchEvent(new CustomEvent("moteurs-image-changes"));
    } catch (e) { statut(`⚠ ${e.message}`); }
  });

  $("regl-illu-cloud-toggle").addEventListener("change", async (e) => {
    const autorise = e.target.checked;
    if (autorise && !confirm(
      "Autoriser l'API cloud d'images ?\n\n" +
      "Pour chaque image demandée, la description visuelle de la scène — tirée de votre récit, avec le style et " +
      "l'apparence des personnages de votre fiche — sera envoyée aux serveurs du fournisseur, hors de cet ordinateur. " +
      "ComfyUI reste 100 % local.\n\nVous pourrez retirer ce consentement à tout moment ici."
    )) {
      e.target.checked = false;
      return;
    }
    try {
      await apiMaj("POST", "/illustration/reglages/cloud", { autorise });
      statut(autorise ? "✓ Envoi vers l'API cloud autorisé." : "✓ Consentement retiré.");
      await charger();
      document.dispatchEvent(new CustomEvent("moteurs-image-changes"));
    } catch (err) {
      statut(`⚠ ${err.message}`);
      await charger();
    }
  });

  document.addEventListener("flags-charges", charger);
  document.addEventListener("backend-connecte", charger);
})();
