// Module « anticipation » : source de cartes STATIQUE, sans aucun accès disque (Cloudflare Workers, navigateur, tests).
// Le produit importe son cards.json et ses maquettes au build (Wrangler : règle `Text` pour les .html) et les passe ici.
import { cartesDe } from './anticipation-core.js';

/**
 * @param cardsData  contenu de cards.json ({ cards: [...] } ou un tableau)
 * @param maquettes  { 'nom-de-fichier.html': '<!doctype html>…' }
 */
export function sourceStatique(cardsData, maquettes = {}) {
  const cartes = cartesDe(cardsData);
  return {
    async cartes() { return cartes; },
    async maquette(fichier) { return Object.prototype.hasOwnProperty.call(maquettes, fichier) ? maquettes[fichier] : null; },
  };
}
