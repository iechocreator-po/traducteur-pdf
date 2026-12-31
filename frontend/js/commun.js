// Socle partagé de l'interface Workflow — appelle uniquement l'API locale FastAPI.
// Aucune logique métier ici : tout est délégué au backend.

const API_BASE = "http://localhost:8000/api";
const LAUNCHER_BASE = "http://localhost:5501";

const $ = (id) => document.getElementById(id);

// ── Utilitaires ──────────────────────────────────────────────────────────────

function formaterDuree(secondes) {
  if (secondes == null || secondes < 0) return "—";
  const s = Math.round(secondes);
  const m = Math.floor(s / 60);
  return `${m}:${String(s % 60).padStart(2, "0")}`;
}

// ── Temps écoulé et restant d'une traduction (Accueil et Parcours) ──────────
function formaterHorloge(secondes) {
  if (!Number.isFinite(secondes) || secondes < 0) return null;
  const s = Math.round(secondes);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  return h > 0
    ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`
    : `${m}:${String(r).padStart(2, "0")}`;
}

function ecouleSecondes(doc) {
  const enMarche = doc.statut === "en_cours" || doc.statut === "en_attente";
  // Job vivant : on compte depuis `temps_debut` (même machine, donc horloges
  // identiques). Job arrêté : la valeur figée par le moteur fait foi.
  if (enMarche && doc.temps_debut) return Date.now() / 1000 - doc.temps_debut;
  return doc.temps_ecoule_secondes || 0;
}

function texteMinutage(doc) {
  const ecoule = ecouleSecondes(doc);
  const parts = [];
  const dureeEcoulee = formaterHorloge(ecoule);
  if (dureeEcoulee && ecoule >= 1) parts.push(`⏱ ${dureeEcoulee} écoulées`);

  const enMarche = doc.statut === "en_cours" || doc.statut === "en_attente";
  if (enMarche) {
    const total = doc.total_sections || 0;
    const faites = doc.sections_completees || 0;
    // ETA recalculé EN DIRECT sur le rythme observé, plutôt que l'estimation
    // d'avant lancement : celle-ci vieillit mal (elle ignore la charge réelle
    // de la machine et le cache chaud d'une reprise).
    let restant = null;
    if (faites > 0 && total > faites && ecoule > 0) {
      restant = (ecoule / faites) * (total - faites);
    } else if (doc.estimation_temps_total_secondes) {
      restant = doc.estimation_temps_total_secondes - ecoule;
    }
    const dureeRestante = formaterHorloge(restant);
    if (dureeRestante) parts.push(`reste ≈ ${dureeRestante}`);
  }
  return parts.join("   ·   ");
}

// Noms des glossaires repris pour un document : la reprise copie les termes, pas le nom, qu'on garde ici.
const cleGlossairesRepris = (chemin) => `glossaires-repris:${chemin}`;
const glossairesRepris = (chemin) => JSON.parse(localStorage.getItem(cleGlossairesRepris(chemin)) || "[]");
function noterGlossaireRepris(chemin, nom) {
  localStorage.setItem(cleGlossairesRepris(chemin), JSON.stringify([...new Set([...glossairesRepris(chemin), nom])]));
}
/** « « Test » repris · » devant le compte des termes ; vide si rien n'a été repris. */
const libelleGlossairesRepris = (chemin, nb) =>
  nb && glossairesRepris(chemin).length ? `${glossairesRepris(chemin).map((n) => `« ${n} »`).join(", ")} · ` : "";

// Échappement HTML complet, guillemets compris : seul échappeur à utiliser, y compris
// dans un attribut (`href="…"`, `alt="…"`). Passer par `textContent` → `innerHTML`
// n'échappe ni `"` ni `'` : un lien `https://a"onmouseover=…` sortait de l'attribut.
function echapperHtml(txt) {
  return String(txt ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function nomFichier(chemin) {
  return chemin.split("/").pop();
}

function estMarkdown(chemin) {
  const c = chemin.trim().toLowerCase();
  return c.endsWith(".md") || c.endsWith(".markdown");
}

function corpsSource(chemin, extra = {}) {
  return estMarkdown(chemin)
    ? { chemin_md: chemin, ...extra }
    : { chemin_pdf: chemin, ...extra };
}

// Délai au-delà duquel une requête est abandonnée (principe cible ⑥, défaut F11).
// Sans timeout, un backend qui ralentit à 5 s par réponse laissait `setInterval`
// empiler une requête toutes les 2 s, indéfiniment. Pensé pour du polling léger
// (health, feature-flags…) — PAS pour une extraction/analyse PDF ponctuelle.
const API_TIMEOUT_MS = 15000;

// Délai long, réservé aux routes qui font un vrai travail d'extraction PDF et/ou
// un appel Ollama (/analyser, /chapitres, /convert) : le backend s'autorise déjà
// jusqu'à 60 s pour l'appel LLM dans analysis_agent.py, au-delà de l'extraction
// de texte elle-même. Un timeout client plus court que le budget serveur garantit
// un abandon prématuré (message brut du navigateur, "signal is aborted without
// reason") sur tout PDF un peu long ou un modèle froid — vérifié.
const API_TIMEOUT_LONG_MS = 90000;

/**
 * Erreur d'API portant l'erreur TYPÉE du backend (principe cible ⑦).
 *
 * Le backend répond `{detail, erreur: {code, message, remediation}}`. `message`
 * reste affichable tel quel ; `code` permet de brancher un bouton (« Redémarrer
 * Ollama ») sans faire de correspondance de chaînes fragile ; `remediation` dit
 * à l'utilisateur ce qu'il peut FAIRE.
 */
class ErreurApi extends Error {
  constructor(statut, corps) {
    const typee = (corps && corps.erreur) || null;
    // `detail` EN PREMIER, volontairement : le backend y met déjà « message +
    // remédiation », et tous les appelants existants affichent `e.message`.
    // Prendre `erreur.message` seul ici ferait DISPARAÎTRE la consigne de
    // redémarrage d'Ollama des écrans qui l'affichaient — une régression
    // silencieuse en croyant améliorer les choses.
    super(
      ErreurApi.texteDetail(corps && corps.detail) ||
      (typee && typee.message) ||
      `Erreur HTTP ${statut}`
    );
    this.name = "ErreurApi";
    this.statut = statut;
    this.code = (typee && typee.code) || `http_${statut}`;
    this.cause_ = typee ? typee.message : null;
    this.remediation = (typee && typee.remediation) || null;
  }

  get estOllamaIndisponible() {
    return this.code === "ollama_indisponible";
  }

  // Une erreur de validation FastAPI (422) porte `detail` en TABLEAU
  // ([{loc, msg, type}…]) : passé tel quel à `Error`, il s'affichait « [object Object] ».
  static texteDetail(detail) {
    if (!Array.isArray(detail)) return detail;
    const msgs = detail.map((d) => {
      if (!d || typeof d !== "object") return String(d ?? "");
      const champ = Array.isArray(d.loc) ? d.loc.filter((x) => x !== "body" && x !== "query").join(".") : "";
      return champ ? `${champ} : ${d.msg}` : String(d.msg ?? "");
    }).filter(Boolean);
    return msgs.join(" ; ") || null;
  }
}

async function _fetchAvecTimeout(url, options = {}, timeoutMs = API_TIMEOUT_MS) {
  // AbortController : une requête qui ne revient pas ne doit pas retenir une
  // boucle de poll pour toujours (F11).
  const controleur = new AbortController();
  const secondes = Math.round(timeoutMs / 1000);
  // Raison lisible passée à abort() : sans elle, le navigateur rejette avec un
  // DOMException générique dont le message brut ("signal is aborted without
  // reason") fuyait tel quel jusqu'à l'écran — un texte de debug navigateur, pas
  // un message utilisateur. Certains navigateurs ignorent cette raison et
  // rejettent quand même avec un AbortError générique : le catch ci-dessous la
  // réinjecte dans ce cas.
  const raisonDelai = () => new DOMException(
    `Le serveur n'a pas répondu en ${secondes} s. Le traitement a peut-être ` +
    `démarré côté serveur malgré tout — vérifie avant de relancer.`,
    "TimeoutError",
  );
  const minuteur = setTimeout(() => controleur.abort(raisonDelai()), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controleur.signal });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw raisonDelai();
    // Backend injoignable (arrêté, port fermé…) : fetch lève un TypeError
    // générique ("Failed to fetch") plutôt qu'une erreur exploitable.
    if (e instanceof TypeError) {
      throw new Error("Impossible de joindre le serveur local — vérifie qu'il est bien lancé.");
    }
    throw e;
  } finally {
    clearTimeout(minuteur);
  }
}

async function apiPost(route, body, timeoutMs) {
  const rep = await _fetchAvecTimeout(`${API_BASE}${route}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }, timeoutMs);
  const data = await rep.json().catch(() => ({}));
  if (!rep.ok) throw new ErreurApi(rep.status, data);
  return data;
}

async function apiGet(route, timeoutMs) {
  const rep = await _fetchAvecTimeout(`${API_BASE}${route}`, {}, timeoutMs);
  if (!rep.ok) {
    const data = await rep.json().catch(() => ({}));
    throw new ErreurApi(rep.status, data);
  }
  return rep.json();
}

// ── Navigation entre modules ─────────────────────────────────────────────────
// L'événement "module-affiche" permet à chaque module de se rafraîchir à l'affichage.

function activerModule(nom) {
  // Le Laboratoire n'existe qu'en mode avancé (restauration au démarrage incluse).
  if (nom === "laboratoire" && localStorage.getItem("modeAvance") !== "1") nom = "import";
  for (const m of ["document", "import", "flux", "bibliotheque", "glossaire", "illustrations", "laboratoire", "chronique", "anticipation", "pdf", "pdfos"]) {
    $(`module-${m}`).hidden = m !== nom;
  }
  document.querySelectorAll(".modules-nav .onglet-module").forEach((b) => {
    b.classList.toggle("is-active", b.dataset.module === nom);
    b.setAttribute("aria-selected", b.dataset.module === nom ? "true" : "false");
  });
  localStorage.setItem("module", nom);
  document.dispatchEvent(new CustomEvent("module-affiche", { detail: nom }));
}

document.querySelectorAll(".modules-nav .onglet-module").forEach((b) => {
  b.addEventListener("click", () => activerModule(b.dataset.module));
});

// ── Thème (Auto / Clair / Sombre) ────────────────────────────────────────────

function appliquerTheme(choix) {
  if (choix === "light" || choix === "dark") {
    document.documentElement.setAttribute("data-theme", choix);
  } else {
    document.documentElement.removeAttribute("data-theme");
    choix = "auto";
  }
  localStorage.setItem("theme", choix);
  document.querySelectorAll("#theme-switch button").forEach((b) => {
    b.classList.toggle("is-active", b.dataset.themeChoice === choix);
  });
}

document.querySelectorAll("#theme-switch button").forEach((b) => {
  b.addEventListener("click", () => appliquerTheme(b.dataset.themeChoice));
});

// ── Style visuel (choisi dans ⚙ Réglages) ─────────────────────────────
// "classique" = pas d'attribut (design system d'origine). Les autres styles sont
// définis dans css/styles-visuels.css via <html data-style="…">.

const STYLES_IDS = ["classique", "suisse", "machine", "classeur", "plan", "calque", "atelier"];

function styleActuel() {
  return document.documentElement.getAttribute("data-style") || "classique";
}

function appliquerStyle(id) {
  if (!STYLES_IDS.includes(id)) id = "classique";
  if (id === "classique") document.documentElement.removeAttribute("data-style");
  else document.documentElement.setAttribute("data-style", id);
  localStorage.setItem("style", id);
  document.dispatchEvent(new CustomEvent("style-change", { detail: id }));
}

// ── Mode avancé ──────────────────────────────────────────────────────────────
// Révèle les réglages techniques (moteur de conversion, modèle IA) dans l'import.

function appliquerModeAvance(actif) {
  document.querySelectorAll("[data-avance]").forEach((el) => { el.hidden = !actif; });
  document.documentElement.classList.toggle("avance", actif);
  // Interrupteur des Réglages (⚙ › Configuration) : même composant que les repères d'interface.
  $("avance-toggle").checked = actif;
  $("avance-switch").classList.toggle("is-on", actif);
  $("avance-state").textContent = actif ? "ON" : "OFF";
  localStorage.setItem("modeAvance", actif ? "1" : "0");
  // Le Laboratoire n'est atteignable qu'en mode avancé : si on le quitte, revenir à l'import.
  if (!actif && localStorage.getItem("module") === "laboratoire") activerModule("import");
}

$("avance-toggle").addEventListener("change", (e) => appliquerModeAvance(e.target.checked));

// Le flag mode_avance (géré par bilbao) peut masquer entièrement l'interrupteur :
// dans ce cas le mode avancé est forcé off et tout le contenu avancé reste caché.
document.addEventListener("flags-charges", () => {
  const visible = featureFlags.mode_avance !== false;
  $("reglages-carte-avance").hidden = !visible;
  if (!visible) appliquerModeAvance(false);
});

// ── Santé backend / Ollama ───────────────────────────────────────────────────

let timerReconnexionAuto = null;

function majDot(dot, ok) {
  dot.classList.toggle("dot-ok", ok === true);
  dot.classList.toggle("dot-erreur", ok === false);
}

async function verifierStatut() {
  let backendEnLigne = false;
  let ollamaOk = false;
  try {
    const data = await apiGet("/health");
    backendEnLigne = true;
    ollamaOk = data.ollama_accessible === "oui";
  } catch { /* backend hors ligne */ }

  majDot($("dot-api"), backendEnLigne);
  majDot($("dot-ollama"), backendEnLigne ? ollamaOk : false);
  $("dot-api").title = backendEnLigne ? "Backend en ligne" : "Backend hors ligne";
  $("dot-ollama").title = ollamaOk ? "Ollama accessible" : "Ollama inaccessible";

  // Reflet dans le Laboratoire
  $("statut-api").textContent = backendEnLigne ? "En ligne ✅" : "Hors ligne ❌";
  $("statut-api").className = `ds-badge ${backendEnLigne ? "ds-badge--success" : "ds-badge--danger"}`;
  $("statut-ollama").textContent = !backendEnLigne ? "" : ollamaOk
    ? "Accessible ✅"
    : "Inaccessible ⚠️ (vérifie qu'il est lancé)";

  clearTimeout(timerReconnexionAuto);
  if (!backendEnLigne || !ollamaOk) {
    timerReconnexionAuto = setTimeout(reconnecter, 30000);
  }
  return { backendEnLigne, ollamaOk };
}

async function reconnecter() {
  const { backendEnLigne } = await verifierStatut();
  if (backendEnLigne) {
    await Promise.all([chargerModeles(), chargerExtracteurs(), chargerMoteursTts(), chargerVoixClonees(), chargerFlags()]);
    document.dispatchEvent(new CustomEvent("backend-connecte"));
  }
}

async function exigerSante() {
  const sante = await verifierStatut();
  if (!sante.backendEnLigne) {
    alert("Le backend est hors ligne. Lance-le depuis le Laboratoire, puis réessaie.");
    return false;
  }
  if (!sante.ollamaOk) {
    alert("Ollama est inaccessible. Vérifie qu'il est lancé, puis réessaie.");
    return false;
  }
  return true;
}

// ── Chargement des listes (modèles, extracteurs, flags) ──────────────────────

let featureFlags = {};

// Cibles qui partagent la même liste de modèles Ollama installés localement
// (le select de traduction, "Nouveau document", et celui du prototype de
// segmentation dans le Laboratoire) — un seul appel /modeles pour les deux,
// chacun garde ensuite sa propre valeur sélectionnée indépendamment.
const CIBLES_SELECT_MODELE = ["modele", "segmentation-modele"];

function _optionModele(nom, libelle, cloud) {
  const opt = document.createElement("option");
  opt.value = nom;
  // ☁ : ce modèle envoie le texte hors du poste (listé seulement avec consentement, ⚙ Réglages).
  opt.textContent = cloud.has(nom) ? `☁ ${nom} — cloud, hors de ce poste` : (libelle ? `${nom} — ${libelle}` : nom);
  return opt;
}

async function chargerModeles() {
  const selects = CIBLES_SELECT_MODELE.map($).filter(Boolean);
  try {
    const data = await apiGet("/modeles");
    const cloud = new Set(data.cloud || []);
    const recommandes = data.recommandes || [];
    for (const select of selects) {
      const avant = select.value;   // un rechargement (consentement cloud) garde le choix de l'utilisateur
      select.innerHTML = "";
      if (select.id === "modele" && recommandes.length) {
        // Choix de traduction : les modèles recommandés en tête, avec leur usage (qualité ou rapidité), mesuré
        // et décrit par le backend (settings.MODELES_RECOMMANDES) ; les autres modèles installés restent proposés.
        const groupe = document.createElement("optgroup");
        groupe.label = "Recommandés";
        for (const r of recommandes) groupe.appendChild(_optionModele(r.nom, r.libelle, cloud));
        select.appendChild(groupe);
        const noms = new Set(recommandes.map((r) => r.nom));
        const autres = data.modeles.filter((nom) => !noms.has(nom));
        if (autres.length) {
          const g2 = document.createElement("optgroup");
          g2.label = "Autres modèles installés";
          for (const nom of autres) g2.appendChild(_optionModele(nom, "", cloud));
          select.appendChild(g2);
        }
      } else {
        for (const nom of data.modeles) select.appendChild(_optionModele(nom, "", cloud));
      }
      if (data.modeles.length === 0) {
        select.innerHTML = '<option value="">Aucun modèle trouvé</option>';
      } else if (select.id === "modele") {
        select.value = data.modeles.includes(avant) ? avant : (data.defaut || data.modeles[0]);
      }
    }
    document.dispatchEvent(new CustomEvent("modeles-charges", { detail: { modeles: data.modeles } }));
  } catch {
    for (const select of selects) select.innerHTML = '<option value="">Erreur de chargement</option>';
  }
}

async function chargerExtracteurs() {
  try {
    const data = await apiGet("/config/extracteurs");
    $("extracteur-pdf").innerHTML = "";
    for (const ext of data.extracteurs) {
      const opt = document.createElement("option");
      opt.value = ext.id;
      opt.textContent = ext.disponible ? ext.nom : `${ext.nom} (bientôt disponible)`;
      opt.disabled = !ext.disponible;
      if (ext.id === data.defaut) opt.selected = true;
      $("extracteur-pdf").appendChild(opt);
    }
  } catch {
    $("extracteur-pdf").innerHTML = '<option value="pymupdf4llm">PyMuPDF4LLM</option>';
  }
}

async function chargerFlags() {
  try {
    featureFlags = await apiGet("/feature-flags");
  } catch {
    featureFlags = {};
  }
  document.dispatchEvent(new CustomEvent("flags-charges"));
}

// ── Init ─────────────────────────────────────────────────────────────────────
// chargerMoteursTts / chargerVoixClonees sont définis dans
// module-laboratoire.js
// (chargés avant l'appel différé ci-dessous).

window.addEventListener("DOMContentLoaded", () => {
  appliquerTheme(localStorage.getItem("theme") || "auto");
  appliquerModeAvance(localStorage.getItem("modeAvance") === "1");
  activerModule(localStorage.getItem("module") || "import");
  reconnecter();
});

// ── Extraction (ex-« Qualité ») ──────────────────────────────────────────────
// Global : utilisé par le lot ET par « Vos traductions », qui vivent dans deux blocs distincts de module-import.js.
// L'ancienne « Qualité : Excellente » ne mesurait QUE l'extractibilité du texte (une couche texte
// existe, aucun avertissement) — pas l'ordre de lecture. Un scan à colonnes dont l'OCR est mélangé
// sortait « Excellente ». La valeur stockée (registre, macOS) ne change pas : seul le libellé affiché.
function libelleExtraction(q) {
  return ({ Excellente: "texte extractible", Correcte: "texte extractible, avec avertissements",
            "Problème": "texte non extractible", "Non vérifiée": "texte extractible, qualité non vérifiée" })[q] || q;
}

// ── Sélecteurs de chapitres (lot de « Nouveau document » et « ➕ Chapitres » de « Vos traductions ») ──
// Chaque coche redessine la liste : sans ces deux fonctions, la liste revenait en haut et le focus se perdait,
// il fallait redescendre pour cocher le chapitre suivant. La liste porte `data-cle`, chaque case `data-chap`.

function capturerSelecteursChapitres(racine) {
  const defilements = [...racine.querySelectorAll(".lot-chapitres-liste[data-cle]")]
    .map(l => [l.dataset.cle, l.scrollTop]);
  const actif = document.activeElement;
  const focus = actif && racine.contains(actif) && actif.dataset && actif.dataset.chap != null
    ? [actif.closest(".lot-chapitres-liste")?.dataset.cle, actif.dataset.chap] : null;
  return { defilements, focus };
}

function restaurerSelecteursChapitres(racine, capture) {
  const liste = (cle) => [...racine.querySelectorAll(".lot-chapitres-liste[data-cle]")].find(l => l.dataset.cle === cle);
  for (const [cle, haut] of capture.defilements) {
    const l = liste(cle);
    if (l) l.scrollTop = haut;
  }
  if (capture.focus) {
    liste(capture.focus[0])?.querySelector(`input[data-chap="${capture.focus[1]}"]`)?.focus({ preventScroll: true });
  }
}

// Index des sous-chapitres d'un chapitre : les entrées qui le suivent avec un niveau plus profond, jusqu'au
// prochain chapitre de même niveau ou plus haut (« Part 5 » → 20, 21, 22).
function descendantsChapitre(chapitres, index) {
  const pos = chapitres.findIndex(c => c.index === index);
  if (pos < 0) return [];
  const niveau = Math.max(chapitres[pos].niveau || 1, 1);
  const sous = [];
  for (let k = pos + 1; k < chapitres.length && Math.max(chapitres[k].niveau || 1, 1) > niveau; k++) {
    sous.push(chapitres[k].index);
  }
  return sous;
}

// Coche ou décoche un chapitre et tous ses sous-chapitres ; un chapitre déjà traduit (`deja`) n'est jamais touché.
function cocherChapitreEtSousChapitres(chapitres, index, coche, coches, deja) {
  for (const i of [index, ...descendantsChapitre(chapitres, index)]) {
    if (deja.has(i)) continue;
    if (coche) coches.add(i);
    else coches.delete(i);
  }
}

// Un chapitre décoché dont une partie des sous-chapitres est cochée s'affiche « partiel » (case indéterminée).
function chapitrePartiel(chapitres, index, coches, deja) {
  if (coches.has(index) || deja.has(index)) return false;
  return descendantsChapitre(chapitres, index).some(i => coches.has(i) || deja.has(i));
}

// ── Rendu commun d'une liste de chapitres (« Nouveau document », « ➕ Chapitres », Bibliothèque) ──
// Même retrait par niveau, mêmes parties en gras, mêmes titres sans emphase Markdown, même marque « ✓ traduit ».
function titreChapitreListe(titre) {
  return String(titre || "")
    .replace(/\*\*|__|`/g, "")
    .replace(/^#+\s*/, "")
    .replace(/(^|[^\w])[*_](\S(?:.*?\S)?)[*_](?=[^\w]|$)/g, "$1$2")
    .replace(/\s+/g, " ")
    .trim();
}

function preparerLigneChapitre(ligne, chapitres, chap) {
  ligne.classList.add("chap-arbre");
  ligne.style.setProperty("--chap-niveau", Math.max(chap.niveau || 1, 1) - 1);
  ligne.classList.toggle("chap-parent", descendantsChapitre(chapitres, chap.index).length > 0);
}

function marqueChapitreTraduit() {
  const marque = document.createElement("span");
  marque.className = "chap-marque-fait";
  marque.textContent = "✓ traduit";
  return marque;
}

// ── Fichiers produits et calque (Bibliothèque et Parcours) ───────────────────

async function telechargerFichier(chemin) {
  // Passage par un blob : l'attribut download est ignoré d'une origine à l'autre (5500 → 8000).
  const rep = await fetch(`${API_BASE}/telecharger?chemin=${encodeURIComponent(chemin)}`);
  if (!rep.ok) throw new Error(`Téléchargement impossible (${rep.status}).`);
  const url = URL.createObjectURL(await rep.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = nomFichier(chemin);
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

// Suit un calque jusqu'à sa fin. Rend l'état et les alertes si le PDF a été écrit, lève une erreur sinon.
// Un calque « erreur » dont tous les paragraphes sont posés a quand même son PDF (échecs laissés en langue d'origine).
async function suivreCalque(cheminSortie, surProgres) {
  let etat;
  for (;;) {
    await new Promise((ok) => setTimeout(ok, 2000));
    etat = await apiGet(`/calque/statut?chemin_sortie=${encodeURIComponent(cheminSortie)}`);
    if (!etat) throw new Error("Calque introuvable.");
    surProgres(etat);
    if (!["en_attente", "en_cours"].includes(etat.statut)) break;
  }
  if (etat.statut === "en_pause") throw new Error("Calque interrompu : relancez-le, il reprend là où il s'est arrêté.");
  if (etat.statut === "annule") throw new Error("Calque annulé.");
  const alertes = [...(etat.avertissements || [])];
  if (etat.statut === "erreur") {
    if (!etat.total_sections || etat.derniere_section_completee < etat.total_sections) {
      throw new Error((etat.erreurs || ["Erreur pendant le calque."]).slice(-1)[0]);
    }
    alertes.unshift(`${(etat.erreurs || []).length} paragraphe(s) non traduits, laissés en langue d'origine : relancez pour les refaire`);
  }
  return { etat, alertes };
}

/** Fil d'étapes horizontal (Accueil et Parcours). `pas` : [[cle, libellé, "fait" | "cours" | "saute" | ""]]. */
function dessinerFil(conteneur, pas, { accessibles = [], surClic } = {}) {
  conteneur.replaceChildren(...pas.map(([cle, libelle, etat], i) => {
    const d = document.createElement("div");
    d.className = `parcours-pas ${etat}`;
    const pt = document.createElement("div");
    pt.className = "pt";
    pt.textContent = etat === "fait" ? "✓" : (etat === "saute" ? "–" : String(i + 1));
    const lb = document.createElement("div");
    lb.className = "lb";
    lb.textContent = libelle;
    d.append(pt, lb);
    if (surClic && accessibles.includes(cle)) {     // étape déjà atteinte : on peut y revenir
      d.classList.add("cliquable");
      d.setAttribute("role", "button");
      d.tabIndex = 0;
      d.title = `Aller à « ${libelle} »`;
      d.addEventListener("click", () => surClic(cle));
      d.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); surClic(cle); } });
    }
    return d;
  }));
}

// ── « Réutiliser un glossaire… » (Accueil et Parcours) ──────────────────────
// Seuls les termes acceptés se réutilisent. Un glossaire entièrement « à valider » est montré quand même : le
// choisir propose d'accepter ses termes (jamais sans confirmation), puis le reprend.
const PREFIXE_A_VALIDER = "valider:";

async function glossairesAValider(cheminCourant) {
  const { modeles, documents } = await apiGet("/glossaires", API_TIMEOUT_LONG_MS);
  const tous = [...modeles.map((m) => ({ ...m, chemin: m.id, libelle: `Mon glossaire : ${m.nom}` })),
    ...Object.entries(documents).map(([chemin, d]) => ({ ...d, chemin, libelle: `Document : ${nomFichier(chemin)}` }))];
  return tous.filter((g) => g.chemin !== cheminCourant && !g.nb_termes && g.a_valider);
}

function remplirChoixGlossaire(select, sources, enAttente) {
  const vide = !sources.length && !enAttente.length;
  select.replaceChildren(new Option(vide ? "Aucun glossaire à réutiliser" : "Réutiliser un glossaire…", ""),
    ...sources.map((s) => {
      const option = new Option(`${s.genre === "modele" ? "Mon glossaire" : "Document"} : ${s.nom} (${s.nb_termes})`, s.id);
      option.dataset.nom = s.nom;
      return option;
    }));
  if (enAttente.length) {
    const groupe = document.createElement("optgroup");
    groupe.label = "Propositions pas encore acceptées";
    groupe.append(...enAttente.map((g) => {
      const option = new Option(`${g.libelle} (${g.a_valider} à valider)`, PREFIXE_A_VALIDER + g.chemin);
      option.dataset.nb = g.a_valider;
      option.dataset.nom = g.libelle;
      return option;
    }));
    select.append(groupe);
  }
  select.disabled = vide;
  select.title = "Seuls les termes acceptés d'un glossaire se réutilisent";
}

/** Identifiant à reprendre pour le choix fait dans le menu ; null si l'utilisateur refuse d'accepter les termes. */
async function sourceGlossaireChoisie(select) {
  if (!select.value.startsWith(PREFIXE_A_VALIDER)) return select.value || null;
  const chemin = select.value.slice(PREFIXE_A_VALIDER.length);
  const nb = select.selectedOptions[0].dataset.nb;
  if (!confirm(`Accepter les ${nb} termes proposés par l'IA et les reprendre ici ?\n\nPour les relire un à un d'abord, annulez et ouvrez l'onglet Glossaire.`)) {
    select.value = "";
    return null;
  }
  await apiPost("/glossaire-document/propositions", { chemin_source: chemin, action: "accepter" });
  return chemin.startsWith("modele:") ? chemin : `document:${chemin}`;
}

// ── Temps de traduction estimé à l'analyse (Accueil et Parcours) ───────────
const LIBELLES_USAGE = { rapidite: "Rapide", qualite: "Qualité" };

function formaterEstimation(secondes) {
  const min = Math.round(secondes / 60);
  return min < 1 ? "moins d'1 min" : min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${String(min % 60).padStart(2, "0")}`;
}

/** Durée estimée pour ce modèle, ou null si la Chronique n'en sait pas assez. */
const dureeDuModele = (durees, modele) => durees?.find((d) => d.modele === modele && d.statut === "ok")?.secondes ?? null;

/** Un bouton par modèle proposé ; `choisir(modele)` absent : la ligne n'est qu'une information. */
function rendreDurees(durees, modeleChoisi, choisir) {
  const bloc = document.createElement("div");
  bloc.className = "durees";
  if (!durees?.length) return bloc;
  const titre = document.createElement("span");
  titre.className = "aide";
  titre.textContent = "Temps de traduction estimé :";
  bloc.append(titre, ...[...durees].sort((a) => (a.usage === "rapidite" ? -1 : 1)).map((d) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "duree-choix";
    b.disabled = !choisir;
    b.setAttribute("aria-pressed", String(d.modele === modeleChoisi));
    const connu = d.statut === "ok";
    b.textContent = `${LIBELLES_USAGE[d.usage] || d.modele} : ` + (connu
      ? `≈ ${formaterEstimation(d.secondes)}${formaterEstimation(d.max) !== formaterEstimation(d.secondes) ? `, jusqu'à ${formaterEstimation(d.max)}` : ""}`
      : "pas encore assez de mesures");
    b.title = connu ? `${d.modele} — d'après ${d.echantillons} traduction(s) de la Chronique, hors chargement du modèle`
      : `${d.modele} — moins de 3 traductions mesurées`;
    if (choisir) b.addEventListener("click", () => choisir(d.modele));
    return b;
  }));
  return bloc;
}
