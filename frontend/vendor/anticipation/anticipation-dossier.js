// Module « anticipation » : source de cartes lue dans un DOSSIER du produit (Node seulement : node:fs).
// cards.json et les maquettes sont relus à chaque appel (fichiers du dépôt, petits) : une carte ajoutée apparaît au
// rechargement de la page, sans redémarrer le service. Le dossier n'est jamais servi comme fichiers statiques : seule
// une maquette nommée par une carte, au nom simple en .html, sort par l'API (anticipation-serveur.js, maquette()).
import { readFile } from 'node:fs/promises';
import { cartesDe } from './anticipation-core.js';

/** @param dir URL du dossier, terminée par « / » (ex. new URL('../anticipation/', import.meta.url)). */
export function sourceDossier(dir, { fichierCartes = 'cards.json' } = {}) {
  return {
    async cartes() { return cartesDe(JSON.parse(await readFile(new URL(fichierCartes, dir), 'utf8'))); },
    async maquette(fichier) {
      try { return await readFile(new URL(fichier, dir), 'utf8'); } catch (err) { if (err.code === 'ENOENT') return null; throw err; }
    },
  };
}
