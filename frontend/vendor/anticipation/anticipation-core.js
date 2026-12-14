// Module « anticipation » : noyau PUR (module ES), sans base, sans réseau, sans fichier.
// Un tableau de cartes (fonctionnalités à venir, chacune avec une maquette facultative), des votes limités par compte
// et des propositions libres. Les stockages (anticipation-d1.js, anticipation-memoire.js) et la logique des routes
// (anticipation-serveur.js) appliquent ces règles ; ils ne les redéfinissent pas.
//
// Une carte (cards.json du produit) : { id, numero?, featureId?, titre, description, onglet, statut, date,
// maquette?, scripts?, libelleBouton?, legende?, liens?, commits?, elements?, epingle?, derniereRevue?, dernierAudit? }.

export const MAX_VOTES = 5;               // votes actifs par compte (réglable : options.maxVotes)
export const CLOSED_STATUTS = ['livree', 'rejetee']; // une carte close n'accepte plus de vote et rend ses votes
export const STATUTS = ['idee', 'maquette', 'planifiee', 'en_construction', 'livree', 'rejetee'];
export const PROPOSAL_LIMITS = { titre: 120, onglet: 40, description: 2000, perDay: 5 };
export const MAQUETTE_NAME = /^[a-z0-9][a-z0-9-]*\.html$/;

export function isOpen(card) {
  return !!card && !CLOSED_STATUTS.includes(card.statut);
}

// Votes encore disponibles : seuls comptent les votes posés sur des cartes OUVERTES.
export function votesRemaining(cards, myVotedIds, maxVotes = MAX_VOTES) {
  const open = new Set(cards.filter(isOpen).map((c) => c.id));
  const used = [...new Set(myVotedIds)].filter((id) => open.has(id)).length;
  return Math.max(0, maxVotes - used);
}

// { ok:true, noop } ou { ok:false, code, error } — jamais une exception pour un cas normal.
export function checkVote(cards, myVotedIds, cardId, on, maxVotes = MAX_VOTES) {
  const card = cards.find((c) => c.id === cardId);
  if (!card) return { ok: false, code: 'UNKNOWN_CARD', error: `Carte inconnue : ${cardId}` };
  if (typeof on !== 'boolean') return { ok: false, code: 'BAD_INPUT', error: '`on` doit être un booléen.' };
  const already = myVotedIds.includes(cardId);
  if (on === already) return { ok: true, noop: true }; // idempotent
  if (!isOpen(card)) return { ok: false, code: 'CLOSED', error: 'Cette carte est close : elle n\'accepte plus de vote.' };
  if (on && votesRemaining(cards, myVotedIds, maxVotes) <= 0) {
    return { ok: false, code: 'NO_VOTES_LEFT', error: `Vous avez utilisé vos ${maxVotes} votes : reprenez-en un pour voter ailleurs.` };
  }
  return { ok: true, noop: false };
}

// Valide et nettoie une proposition. Renvoie { ok, value } ou { ok:false, error }.
export function checkProposal(body, recentCount = 0, limits = PROPOSAL_LIMITS) {
  const clean = (v) => String(v ?? '').replace(/\s+/g, ' ').trim();
  const titre = clean(body?.titre);
  const onglet = clean(body?.onglet) || 'Autre';
  const description = String(body?.description ?? '').trim();
  if (!titre) return { ok: false, error: 'Le titre est requis.' };
  if (titre.length > limits.titre) return { ok: false, error: `Le titre dépasse ${limits.titre} caractères.` };
  if (onglet.length > limits.onglet) return { ok: false, error: `L'onglet dépasse ${limits.onglet} caractères.` };
  if (!description) return { ok: false, error: 'La description est requise : quelle décision cela vous aiderait-il à prendre ?' };
  if (description.length > limits.description) return { ok: false, error: `La description dépasse ${limits.description} caractères.` };
  if (recentCount >= limits.perDay) return { ok: false, error: `Limite de ${limits.perDay} propositions par jour atteinte.` };
  return { ok: true, value: { titre, onglet, description } };
}

/** Pure : cartes du fichier du produit ({ cards: [...] } ou un tableau) → tableau, jamais d'exception. */
export function cartesDe(cardsData) {
  if (Array.isArray(cardsData)) return cardsData;
  return Array.isArray(cardsData?.cards) ? cardsData.cards : [];
}

/** Pure : ce que le navigateur reçoit d'une carte. `votes: null` = inconnu (lecture seule), jamais 0 inventé. */
export function carteVue(c, { votes = null, voted = false } = {}) {
  return {
    id: c.id, numero: c.numero, featureId: c.featureId, titre: c.titre, description: c.description, onglet: c.onglet,
    statut: c.statut, date: c.date, liens: c.liens || [], commits: c.commits || [], elements: c.elements || [],
    // Carte épinglée : en haut de l'onglet, avec la dernière revue et le dernier audit du code.
    epingle: c.epingle === true, derniereRevue: c.derniereRevue || null, dernierAudit: c.dernierAudit || null,
    hasMaquette: Boolean(c.maquette), scripts: c.scripts === true, votes, voted,
    // Textes facultatifs de la carte : libellé du bouton d'ouverture et phrase sous la maquette (sinon ceux du module).
    libelleBouton: typeof c.libelleBouton === 'string' ? c.libelleBouton : null,
    legende: typeof c.legende === 'string' ? c.legende : null,
  };
}

/** Pure : état complet pour un compte. `totaux` = { idCarte: nombre de votes }, `mesVotes` = identifiants votés. */
export function etat(cards, totaux, mesVotes, maxVotes = MAX_VOTES) {
  return {
    maxVotes,
    remaining: votesRemaining(cards, mesVotes, maxVotes),
    cards: cards.map((c) => carteVue(c, { votes: totaux[c.id] || 0, voted: mesVotes.includes(c.id) })),
  };
}

/** Pure : état SANS comptes ni votes (une app locale, une démo) : mêmes cartes, aucun nombre de votes affiché. */
export function etatLectureSeule(cards) {
  return { readOnly: true, maxVotes: null, remaining: null, cards: cards.map((c) => carteVue(c)) };
}

/** Pure : nom du fichier de maquette d'une carte, ou null (carte inconnue, sans maquette, ou nom refusé). */
export function maquetteFichier(cards, cardId) {
  const card = cards.find((c) => c.id === cardId);
  if (!card || typeof card.maquette !== 'string' || !MAQUETTE_NAME.test(card.maquette)) return null;
  return card.maquette;
}

/**
 * Pure : erreurs de forme d'un fichier de cartes (tableau vide = valide). Ce que le module exige pour fonctionner ;
 * le produit garde ses propres vérifications (maquette présente sur disque, commits qui existent…).
 */
export function validerCartes(cards) {
  const erreurs = [];
  const ids = new Set();
  const numeros = new Set();
  for (const c of cards) {
    const nom = c && c.id ? c.id : '(sans id)';
    if (!c || typeof c.id !== 'string' || !c.id) { erreurs.push('Carte sans identifiant.'); continue; }
    if (ids.has(c.id)) erreurs.push(`Identifiant en double : ${c.id}`);
    ids.add(c.id);
    if (c.numero != null) {
      if (numeros.has(c.numero)) erreurs.push(`Numéro en double : ${c.numero}`);
      numeros.add(c.numero);
    }
    if (!STATUTS.includes(c.statut)) erreurs.push(`${nom} : statut inconnu « ${c.statut} »`);
    if (!c.titre || !c.description) erreurs.push(`${nom} : titre et description requis`);
    if (c.maquette != null && !MAQUETTE_NAME.test(String(c.maquette))) erreurs.push(`${nom} : nom de maquette refusé « ${c.maquette} »`);
    for (const e of Array.isArray(c.elements) ? c.elements : []) {
      if (!STATUTS.includes(e.statut)) erreurs.push(`${nom} : sous-entrée « ${e.titre} » au statut inconnu « ${e.statut} »`);
    }
  }
  return erreurs;
}
