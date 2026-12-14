// Module « anticipation » : logique des routes, SANS framework. Chaque fonction renvoie { statut, corps } (JSON) ou,
// pour une maquette, { statut, html } : le produit les branche sur Express, Hono ou node:http (README, étape 4).
//
// `source`   : { cartes(): Promise<Carte[]>, maquette(nomFichier): Promise<string|null> }
//              (anticipation-source.js pour un Worker, anticipation-dossier.js pour Node)
// `stockage` : { mesVotes, totaux, voter, retirer, propositionsDuJour, ajouterProposition, propositions }
//              (anticipation-d1.js, anticipation-memoire.js)
// `compte`   : identifiant du compte, tiré de la SESSION du produit, jamais du corps de la requête.
// `options`  : { maxVotes, limites } (facultatif ; défauts du noyau).
import {
  etat, etatLectureSeule, checkVote, checkProposal, maquetteFichier, MAX_VOTES, PROPOSAL_LIMITS,
} from './anticipation-core.js';

const STATUT_ERREUR = { UNKNOWN_CARD: 404, BAD_INPUT: 400, CLOSED: 409, NO_VOTES_LEFT: 409 };
const erreur = (code, error) => ({ statut: STATUT_ERREUR[code] || 500, corps: { error, code } });

export async function lire(source, stockage, compte, options = {}) {
  const [cartes, totaux, mes] = await Promise.all([source.cartes(), stockage.totaux(), stockage.mesVotes(compte)]);
  return { statut: 200, corps: etat(cartes, totaux, mes, options.maxVotes ?? MAX_VOTES) };
}

/** Sans compte ni stockage : mêmes cartes, `readOnly: true`, aucun nombre de votes (afficher 0 mentirait). */
export async function lireSeul(source) {
  return { statut: 200, corps: etatLectureSeule(await source.cartes()) };
}

export async function voter(source, stockage, compte, cardId, on, options = {}) {
  const maxVotes = options.maxVotes ?? MAX_VOTES;
  const [cartes, mes] = await Promise.all([source.cartes(), stockage.mesVotes(compte)]);
  const check = checkVote(cartes, mes, cardId, on, maxVotes);
  if (!check.ok) return erreur(check.code, check.error);
  if (!check.noop) {
    if (on) await stockage.voter(compte, cardId);
    else await stockage.retirer(compte, cardId);
  }
  return lire(source, stockage, compte, options);
}

export async function proposer(stockage, compte, body, options = {}) {
  const check = checkProposal(body, await stockage.propositionsDuJour(compte), options.limites ?? PROPOSAL_LIMITS);
  if (!check.ok) return erreur('BAD_INPUT', check.error);
  const { titre, onglet, description } = check.value;
  const id = await stockage.ajouterProposition(compte, { titre, onglet, description });
  return { statut: 201, corps: { proposal: { id: id ?? null, titre, onglet, statut: 'nouvelle' } } };
}

export async function mesPropositions(stockage, compte) {
  return { statut: 200, corps: { proposals: await stockage.propositions(compte) } };
}

// En-têtes d'une maquette. `sandbox` dans la CSP isole la maquette même ouverte directement par son adresse (hors de
// l'iframe) : origine opaque, donc ni cookies ni API du produit. Aucune requête possible, sauf les polices Google.
// X-Frame-Options : SAMEORIGIN, pour qu'un produit qui envoie DENY partout ne bloque pas son propre cadre.
export function entetesMaquette(scripts) {
  return {
    'Content-Type': 'text/html; charset=utf-8',
    'Cache-Control': 'no-store',
    'X-Frame-Options': 'SAMEORIGIN',
    'Content-Security-Policy': [
      scripts ? 'sandbox allow-scripts' : 'sandbox', "default-src 'none'", ...(scripts ? ["script-src 'unsafe-inline'"] : []),
      "style-src 'unsafe-inline' https://fonts.googleapis.com", 'font-src data: https://fonts.gstatic.com', 'img-src data:',
      "base-uri 'none'", "form-action 'none'", "frame-ancestors 'self'",
    ].join('; '),
  };
}

/**
 * HTML autonome de la maquette d'une carte, à afficher dans une iframe `sandbox` (jamais injecté dans la page).
 * Seule une maquette nommée par une carte, au nom simple en .html, peut sortir. Le produit l'envoie avec les `entetes`
 * rendus : type, pas de cache, et une politique propre à la maquette.
 */
export async function maquette(source, cardId) {
  const cartes = await source.cartes();
  const fichier = maquetteFichier(cartes, cardId);
  if (!fichier) return { statut: 404, corps: { error: 'Maquette inconnue.' } };
  const html = await source.maquette(fichier);
  if (html == null) return { statut: 404, corps: { error: 'Maquette absente.' } };
  return { statut: 200, html, entetes: entetesMaquette(cartes.find((c) => c.id === cardId)?.scripts === true) };
}
