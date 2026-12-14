// Module « anticipation » : composant du navigateur. Script CLASSIQUE (pas un module) : il s'ajoute à une page par une
// balise <script>, avec anticipation.css. Tout nom de premier niveau contient « antic » (portée globale partagée avec
// le produit : README, « À ne pas relâcher »).
//
// Les cartes (fonctionnalités à venir) s'affichent avec leur maquette ; on vote (votes limités, reprenables), on ouvre
// la maquette, on propose une amélioration. Si le serveur répond `readOnly: true` (app sans comptes), l'écran cache les
// votes : afficher 0 mentirait.
//
// Contrat avec la page du produit (README, étape 5) :
//   #antic-content  : conteneur des cartes (obligatoire)
//   #antic-mine     : « Vos propositions » (facultatif)
//   #antic-status   : messages (role="status", facultatif)
//   <form onsubmit="anticSubmitProposal(event)"> avec les champs titre, onglet, description (facultatif ; sous une CSP
//   stricte, poser l'écouteur `submit` en JavaScript)
// puis `anticipationDemarrer({ … })` quand l'onglet doit apparaître (le produit décide : drapeau, compte…).
//
// Rien ici n'est une fonctionnalité : chaque maquette est du HTML autonome servi par l'API et affiché dans une iframe
// `sandbox` sans aucune permission (scripts seuls pour une carte `scripts: true`, voir anticFrameHTML), jamais injecté
// dans la page. Les règles de vote sont côté serveur (anticipation-core.js) ; l'écran ne fait que les afficher.

const ANTIC_DEFAUTS = {
  base: '/api/anticipation',
  fetchJSON: null,                       // celle du produit (sessions, télémétrie…) ; sinon anticFetchJSON
  cleEpingles: 'anticipation-epingles',  // clé localStorage des épingles de CE navigateur
  merci: 'Proposition enregistrée.',
  lectureSeule: 'Lecture seule : les votes et les propositions se font dans la version en ligne.',
  suivreTheme: false,                    // true : le thème (data-theme de <html>) est transmis à la maquette, rechargée s'il change
  maquetteParAdresse: false,             // true : une maquette à scripts se charge par son adresse (page à CSP stricte)
  prefixeId: '#',                        // devant `featureId` (ex. « bilbao # » pour l'outil de suivi du produit)
};
let anticOptions = { ...ANTIC_DEFAUTS };
let anticState = null;
let anticFilter = 'toutes';
let anticSort = 'votes';
let anticOpenId = null;
let anticPins = {};

// Sans fetchJSON du produit : JSON attendu, message d'erreur du serveur repris tel quel.
async function anticFetchJSON(url, options) {
  const res = await fetch(url, { credentials: 'same-origin', ...(options || {}) });
  const raw = await res.text();
  let data = null;
  try { data = JSON.parse(raw); } catch { /* corps non JSON : message générique plus bas */ }
  if (!res.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
  if (data === null) throw new Error('Réponse illisible du serveur (JSON attendu).');
  return data;
}
function anticJSON(url, options) { return (anticOptions.fetchJSON || anticFetchJSON)(url, options); }

// Épingles : chaque visiteur épingle ou désépingle une carte d'un clic ; une carte épinglée reste en haut, hors filtre et
// tri. Préférence de CE navigateur ({ id: true|false }), qui l'emporte sur l'épingle par défaut de la carte (`epingle`).
// Stockage bloqué : seules les épingles par défaut restent.
function anticLirePins() {
  try { anticPins = JSON.parse(localStorage.getItem(anticOptions.cleEpingles) || '{}') || {}; } catch { anticPins = {}; }
}
function anticIsPinned(c) { return typeof anticPins[c.id] === 'boolean' ? anticPins[c.id] : c.epingle === true; }
function anticTogglePin(id) {
  const c = anticState && anticState.cards.find((x) => x.id === id);
  if (!c) return;
  anticPins[id] = !anticIsPinned(c);
  try { localStorage.setItem(anticOptions.cleEpingles, JSON.stringify(anticPins)); } catch { /* sans effet : l'épingle dure jusqu'au rechargement */ }
  renderAnticipation();
}

const ANTIC_STATUT = {
  idee: { label: 'Idée', cls: '' },
  maquette: { label: 'Maquette', cls: '' },
  planifiee: { label: 'Planifiée', cls: 'ds-badge--warning' },
  en_construction: { label: 'En construction', cls: 'ds-badge--warning' },
  livree: { label: 'Livrée', cls: 'ds-badge--success' },
  rejetee: { label: 'Rejetée', cls: 'ds-badge--danger' },
};

function anticEsc(t) { return String(t ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }
function anticDate(iso) {
  const d = new Date(iso + 'T12:00:00');
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString('fr-CA', { day: 'numeric', month: 'short', year: 'numeric' });
}

/** Point d'entrée : options (voir ANTIC_DEFAUTS), puis cartes et propositions. Le produit l'appelle quand il montre l'onglet. */
async function anticipationDemarrer(options) {
  anticOptions = { ...ANTIC_DEFAUTS, ...(options || {}) };
  anticLirePins();
  anticSuivreTheme();
  await loadAnticipation();
  loadAnticipationProposals();
}

async function loadAnticipation() {
  const box = document.getElementById('antic-content');
  if (!box) return;
  try {
    anticState = await anticJSON(anticOptions.base);
    renderAnticipation();
  } catch (err) {
    box.innerHTML = `<p class="antic-sub" style="text-align:left;">Impossible de charger l'onglet : ${anticEsc(err.message)}</p>`;
  }
}

// Aucun gestionnaire en ligne : les identifiants passent par des attributs de données et un écouteur délégué posé UNE
// fois. (Un texte placé dans `onclick="f('…')"` sort de son échappement HTML au moment où le navigateur le décode.)
function anticBind(box) {
  if (box.dataset.anticBound) return;
  box.dataset.anticBound = '1';
  box.addEventListener('click', (e) => {
    const el = e.target.closest ? e.target.closest('[data-antic]') : null;
    if (!el || !box.contains(el)) return;
    const a = el.dataset.antic;
    if (a === 'filter') anticSetFilter(el.dataset.value);
    else if (a === 'vote') anticToggleVote(el.dataset.id, el.dataset.on === 'true');
    else if (a === 'maquette') anticToggleMaquette(el.dataset.id);
    else if (a === 'pin') anticTogglePin(el.dataset.id);
  });
  box.addEventListener('change', (e) => { if (e.target.dataset && e.target.dataset.antic === 'sort') anticSetSort(e.target.value); });
}

function renderAnticipation() {
  const box = document.getElementById('antic-content');
  if (!box || !anticState) return;
  anticBind(box);
  const s = anticState;
  const listed = s.cards.filter((c) => !anticIsPinned(c)); // une carte épinglée n'entre ni dans le filtre ni dans ses comptes
  const present = [...new Set(listed.map((c) => c.statut))];
  const chips = ['toutes', ...Object.keys(ANTIC_STATUT).filter((k) => present.includes(k))].map((k) => {
    const on = anticFilter === k;
    const n = k === 'toutes' ? listed.length : listed.filter((c) => c.statut === k).length;
    const label = k === 'toutes' ? 'Toutes' : ANTIC_STATUT[k].label;
    return `<button type="button" class="antic-chip${on ? ' is-on' : ''}" aria-pressed="${on}" data-antic="filter" data-value="${anticEsc(k)}">${label} (${n})</button>`;
  }).join('');
  // Cartes épinglées : toujours en haut, hors filtre ; entre elles, le tri choisi.
  const bySort = (a, b) => (anticSort === 'date'
    ? b.date.localeCompare(a.date) || b.votes - a.votes
    : b.votes - a.votes || b.date.localeCompare(a.date));
  const pinned = s.cards.filter(anticIsPinned).sort(bySort);
  const cards = listed.filter((c) => anticFilter === 'toutes' || c.statut === anticFilter).sort(bySort);
  const list = cards.map((c) => anticCardHTML(c, s)).join('') || '<p class="antic-sub" style="text-align:left;">Aucune carte dans ce statut.</p>';
  box.innerHTML = `
    ${pinned.length ? `<div class="antic-list antic-pinned">${pinned.map((c) => anticCardHTML(c, s)).join('')}</div>` : ''}
    <div class="antic-toolbar">
      <div class="antic-chips" role="group" aria-label="Filtrer par statut">${chips}</div>
      <label class="antic-sub">Trier par
        <select class="ds-select" data-antic="sort" style="width:auto;display:inline-block;">
          <option value="votes"${anticSort === 'votes' ? ' selected' : ''}>Les plus votées</option>
          <option value="date"${anticSort === 'date' ? ' selected' : ''}>Les plus récentes</option>
        </select></label>
    </div>
    ${s.readOnly
    ? `<p class="antic-sub antic-remaining" style="text-align:left;">${anticEsc(anticOptions.lectureSeule)}</p>`
    : `<p class="antic-sub antic-remaining" style="text-align:left;"><strong>${s.remaining}</strong> vote${s.remaining > 1 ? 's' : ''} restant${s.remaining > 1 ? 's' : ''} sur ${s.maxVotes}. Un vote se reprend à tout moment ; une carte livrée ou rejetée rend ses votes.</p>`}
    <div class="antic-list">${list}</div>`;
  if (anticOpenId) anticLoadFrame(anticOpenId);
}

function anticCardHTML(c, s) {
  const st = ANTIC_STATUT[c.statut] || ANTIC_STATUT.maquette;
  const closed = c.statut === 'livree' || c.statut === 'rejetee';
  const canVote = c.voted || (!closed && s.remaining > 0);
  const label = c.voted ? 'Voté' : closed ? 'Close' : s.remaining > 0 ? 'Voter' : 'Plus de vote';
  const open = anticOpenId === c.id;
  const pin = anticIsPinned(c);
  return `<article class="antic-card${pin ? ' is-pinned' : ''}" data-card="${anticEsc(c.id)}">
    ${s.readOnly ? '' : `<div class="antic-vote">
      <button type="button" class="antic-vote-btn${c.voted ? ' is-on' : ''}" aria-pressed="${c.voted}" ${canVote ? '' : 'disabled'}
        aria-label="${c.voted ? 'Retirer mon vote pour' : 'Voter pour'} ${anticEsc(c.titre)}" data-antic="vote" data-id="${anticEsc(c.id)}" data-on="${!c.voted}">
        <svg aria-hidden="true" width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 9l4-4 4 4"/></svg>
        <span>${c.votes}</span>
      </button>
      <span class="antic-sub">${label}</span>
    </div>`}
    <div class="antic-main">
      <div class="antic-head"><span><span class="ds-badge ${st.cls}">${st.label}</span> <span class="antic-sub">Onglet concerné : ${anticEsc(c.onglet)}</span></span>
        <button type="button" class="antic-pin${pin ? ' is-on' : ''}" aria-pressed="${pin}" data-antic="pin" data-id="${anticEsc(c.id)}"
          title="${pin ? 'Désépingler : la carte retourne dans la liste' : 'Épingler : la carte reste en haut de l\'onglet'}">📌 ${pin ? 'Épinglée' : 'Épingler'}</button></div>
      <h3 class="antic-title">${c.numero ? `<span class="antic-numero" title="Numéro de l'épopée : stable, jamais réutilisé">${anticEsc(c.numero)}</span> · ` : ''}${anticEsc(c.titre)}</h3>
      ${anticRevueHTML(c)}
      <p class="antic-desc">${anticEsc(c.description)}</p>
      ${anticElementsHTML(c.elements)}
      ${anticLinksHTML(c.liens)}
      ${c.statut === 'livree' ? anticCommitsHTML(c.commits) : ''}
      <div class="antic-sub">
        ${c.hasMaquette === false ? '' : `<button type="button" class="ds-btn ds-btn--sm" aria-expanded="${open}" data-antic="maquette" data-id="${anticEsc(c.id)}">${anticEsc(anticLibelleBouton(c, open))}</button>`}
        <span${c.hasMaquette === false ? '' : ' style="margin-left:10px;"'}>${anticLibelleDate(c)} ${anticEsc(anticDate(c.date))}</span>${Number.isInteger(c.featureId) ? ` <span style="margin-left:10px;">${anticEsc(anticOptions.prefixeId)}${c.featureId}</span>` : ''}
      </div>
      ${open ? anticFrameHTML(c, anticOptions) : ''}
    </div>
  </article>`;
}

// Bouton d'ouverture : le libellé de la carte (« Ouvrir le rapport »), « Fermer… » une fois ouverte.
function anticLibelleBouton(c, open) {
  const ouvrir = c.libelleBouton || 'Ouvrir la maquette';
  return open ? ouvrir.replace(/^Ouvrir/, 'Fermer') : ouvrir;
}

// La date d'une carte livrée est celle de sa livraison ; une carte de suivi (revue, audit) dit sa dernière mise à jour.
function anticLibelleDate(c) {
  if (c.statut === 'livree') return 'Livrée le';
  return c.derniereRevue || c.dernierAudit ? 'Mise à jour le' : 'Proposée le';
}

// Dernière revue et dernier audit du code (carte épinglée, champs `derniereRevue` et `dernierAudit`) : date et statut.
// Absent = rien d'affiché, jamais une date inventée.
const ANTIC_REVUE_STATUT = {
  corrigee: { label: 'Constats corrigés', cls: 'ds-badge--success' },
  constats_ouverts: { label: 'Constats ouverts', cls: 'ds-badge--warning' },
  en_cours: { label: 'En cours', cls: 'ds-badge--warning' },
};
function anticRevueHTML(c) {
  const r = c.derniereRevue;
  const a = c.dernierAudit;
  if (!r && !a) return '';
  const commits = (list) => (Array.isArray(list) ? list : []).filter((h) => /^[0-9a-f]{7,40}$/.test(String(h))).map((h) => `<code>${anticEsc(h.slice(0, 7))}</code>`).join(', ');
  const line = (titre, x, badge) => {
    const cm = commits(x.commits);
    return `<li><strong>${titre}</strong> : ${anticEsc(anticDate(x.date))}${badge}${x.portee ? ` <span class="antic-sub">— ${anticEsc(x.portee)}</span>` : ''}${cm ? ` <span class="antic-sub">(${cm})</span>` : ''}${x.resultat ? `<div class="antic-sub">${anticEsc(x.resultat)}</div>` : ''}</li>`;
  };
  const st = r ? ANTIC_REVUE_STATUT[r.statut] : null;
  return `<ul class="antic-revue">${r ? line('Dernière revue du code', r, st ? ` <span class="ds-badge ${st.cls}">${st.label}</span>` : '') : ''}${a ? line('Dernier audit', a, '') : ''}</ul>`;
}

// Références d'une carte (champ `liens`) : affichées HORS de l'iframe de la maquette, qui est sans aucune permission et
// ne pourrait pas ouvrir un lien. Seuls les liens http(s) deviennent cliquables.
function anticLinksHTML(liens) {
  const ok = (Array.isArray(liens) ? liens : []).filter((l) => l && /^https?:\/\//i.test(l.url || ''));
  if (!ok.length) return '';
  return `<div class="antic-links"><div class="antic-sub" style="text-align:left;"><strong>Références</strong> (s'ouvrent dans un nouvel onglet)</div><ul style="margin:4px 0 8px 18px; padding:0;">`
    + ok.map((l) => `<li style="margin-bottom:3px;"><a href="${anticEsc(l.url)}" target="_blank" rel="noopener noreferrer">${anticEsc(l.titre || l.url)}</a>${l.note ? ` <span class="antic-sub">— ${anticEsc(l.note)}</span>` : ''}</li>`).join('')
    + '</ul></div>';
}

// Commits de livraison (champ `commits`) : identifiants courts, affichés seulement sur ce qui est livré. Seuls des
// identifiants hexadécimaux passent ; du texte, pas un lien (le dépôt peut être privé).
function anticCommitsHTML(commits) {
  const ok = (Array.isArray(commits) ? commits : []).filter((h) => /^[0-9a-f]{7,40}$/.test(String(h)));
  if (!ok.length) return '';
  return `<div class="antic-sub antic-commits">Livré${ok.length > 1 ? ' dans les commits' : ' dans le commit'} ${ok.map((h) => `<code>${anticEsc(h.slice(0, 7))}</code>`).join(', ')}</div>`;
}

// Sous-entrées d'une carte qui regroupe un sujet (champ `elements`) : chacune a son statut ; une sous-entrée livrée
// montre ses commits. Le vote reste sur la carte entière.
function anticElementsHTML(elements) {
  const list = Array.isArray(elements) ? elements : [];
  if (!list.length) return '';
  return '<ul class="antic-elements">' + list.map((e) => {
    const st = ANTIC_STATUT[e.statut] || ANTIC_STATUT.maquette;
    const fid = Number.isInteger(e.featureId) ? ` <span class="antic-sub">#${e.featureId}</span>` : '';
    return `<li><div><span class="ds-badge ${st.cls}">${st.label}</span> <strong>${anticEsc(e.titre)}</strong>${fid}</div>
      ${e.onglet ? `<div class="antic-sub">Onglet : ${anticEsc(e.onglet)}</div>` : ''}
      ${e.description ? `<p class="antic-desc">${anticEsc(e.description)}</p>` : ''}
      ${e.statut === 'livree' ? anticCommitsHTML(e.commits) : ''}</li>`;
  }).join('') + '</ul>';
}

function anticSetFilter(k) { anticFilter = k; renderAnticipation(); }
function anticSetSort(v) { anticSort = v; renderAnticipation(); }

async function anticToggleVote(id, on) {
  try {
    anticState = await anticJSON(`${anticOptions.base}/${encodeURIComponent(id)}/vote`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on }),
    });
    renderAnticipation();
  } catch (err) {
    const s = document.getElementById('antic-status');
    if (s) s.textContent = err.message;
    await loadAnticipation(); // recale l'écran sur ce que le serveur a vraiment enregistré
  }
}

function anticToggleMaquette(id) {
  anticOpenId = anticOpenId === id ? null : id;
  renderAnticipation();
}

// Cadre d'une maquette. Par défaut `sandbox=""` : aucune permission. Une carte `scripts: true` (maquette FONCTIONNELLE)
// reçoit `sandbox="allow-scripts"` et RIEN d'autre : jamais `allow-same-origin` (sinon le script lirait les cookies et
// la page du produit), ni formulaire, ni fenêtre, ni navigation de la page. Les maquettes sont des fichiers du dépôt du
// produit, jamais du contenu saisi par un utilisateur.
//
// `maquetteParAdresse: true` : un `srcdoc` hérite de la CSP de la page ; sous une CSP sans 'unsafe-inline', les scripts
// d'une maquette fonctionnelle y seraient bloqués. Elle se charge donc par son adresse, avec sa PROPRE politique (le
// produit envoie les `entetes` rendus par `maquette()`, dont `sandbox allow-scripts`).
function anticParAdresse(c, options) { return c.scripts === true && !!options && options.maquetteParAdresse === true; }
function anticFrameHTML(c, options) {
  const live = c.scripts === true;
  const src = anticParAdresse(c, options) ? ` src="${anticEsc(options.base)}/${encodeURIComponent(c.id)}/maquette"` : '';
  const legende = c.legende || (live
    ? 'Maquette fonctionnelle : vraies données (instantané daté), calcul dans la page, aucune action sur ton compte.'
    : 'Maquette non fonctionnelle, chiffres d\'exemple.');
  return `<div class="antic-frame-wrap"><p class="antic-sub" style="text-align:left;">${anticEsc(legende)}</p>
        <iframe id="antic-frame-${anticEsc(c.id)}" class="antic-frame${live ? ' antic-frame--live' : ''}" sandbox="${live ? 'allow-scripts' : ''}"${src} title="Maquette : ${anticEsc(c.titre)}"></iframe></div>`;
}

// Le HTML de la maquette vient de l'API ; il va dans `srcdoc` d'une iframe isolée (anticFrameHTML).
async function anticLoadFrame(id) {
  const frame = document.getElementById('antic-frame-' + id);
  if (!frame || frame.hasAttribute('src')) return; // chargée par son adresse (anticParAdresse)
  try {
    const res = await fetch(`${anticOptions.base}/${encodeURIComponent(id)}/maquette`, { credentials: 'same-origin' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    frame.srcdoc = anticAvecTheme(await res.text());
  } catch (err) {
    frame.srcdoc = '<p style="font:14px sans-serif;padding:16px;">Maquette indisponible : ' + anticEsc(err.message) + '</p>';
  }
}

// Option `suivreTheme` : un `srcdoc` n'hérite pas du thème de la page. On l'écrit dans <html> de la maquette, et on la
// recharge quand l'utilisateur change de mode (jour, nuit, auto : en auto, la maquette suit d'elle-même le système).
function anticAvecTheme(html) {
  const theme = anticOptions.suivreTheme && document.documentElement.dataset.theme;
  return theme ? html.replace(/<html\b/i, () => `<html data-theme="${anticEsc(theme)}"`) : html;
}
let anticObservateurTheme = null;
function anticSuivreTheme() {
  if (!anticOptions.suivreTheme || anticObservateurTheme || typeof MutationObserver === 'undefined') return;
  anticObservateurTheme = new MutationObserver(() => { if (anticOpenId) anticLoadFrame(anticOpenId); });
  anticObservateurTheme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
}

async function loadAnticipationProposals() {
  const box = document.getElementById('antic-mine');
  if (!box) return;
  try {
    const { proposals } = await anticJSON(`${anticOptions.base}/proposals`);
    box.innerHTML = proposals.length
      ? '<p class="antic-sub" style="text-align:left;"><strong>Vos propositions</strong></p><ul class="antic-sub" style="text-align:left;margin:4px 0 0 18px;">'
        + proposals.map((p) => `<li>${anticEsc(p.titre)} <span class="ds-badge">${anticEsc(p.statut)}</span></li>`).join('') + '</ul>'
      : '';
  } catch { box.innerHTML = ''; }
}

async function anticSubmitProposal(ev) {
  ev.preventDefault();
  const status = document.getElementById('antic-status');
  const f = ev.target;
  const body = { titre: f.titre.value, onglet: f.onglet.value, description: f.description.value };
  if (status) status.textContent = 'Envoi…';
  try {
    await anticJSON(`${anticOptions.base}/proposals`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    f.reset();
    if (status) status.textContent = anticOptions.merci;
    loadAnticipationProposals();
  } catch (err) {
    if (status) status.textContent = err.message;
  }
}
