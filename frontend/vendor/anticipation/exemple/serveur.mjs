// Produit d'exemple du module « anticipation » : node:http, aucune dépendance (Node 20+).
//   node exemple/serveur.mjs        puis ouvrir http://127.0.0.1:4791
// Un seul compte fictif (« demo ») et un stockage en mémoire : un vrai produit tire le compte de SA session et garde
// les votes dans D1 (anticipation-d1.js). Les cartes et la maquette sont dans exemple/cartes/ (sourceDossier).
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { lire, voter, proposer, mesPropositions, maquette } from '../anticipation-serveur.js';
import { sourceDossier } from '../anticipation-dossier.js';
import { stockageMemoire } from '../anticipation-memoire.js';

const COMPTE = 'demo';
// Fichiers servis : une liste explicite, jamais un dossier.
const FICHIERS = {
  '/': ['exemple/index.html', 'text/html; charset=utf-8'],
  '/anticipation-ui.js': ['anticipation-ui.js', 'text/javascript; charset=utf-8'],
  '/anticipation.css': ['anticipation.css', 'text/css; charset=utf-8'],
};

export function creerServeur() {
  const source = sourceDossier(new URL('./cartes/', import.meta.url));
  const stockage = stockageMemoire();
  const json = (res, { statut, corps }) => { res.writeHead(statut, { 'Content-Type': 'application/json; charset=utf-8' }); res.end(JSON.stringify(corps)); };
  const corpsJSON = async (req) => { let t = ''; for await (const b of req) t += b; try { return JSON.parse(t || '{}'); } catch { return {}; } };

  return createServer(async (req, res) => {
    try {
      const { pathname } = new URL(req.url, 'http://x');
      if (req.method === 'GET' && FICHIERS[pathname]) {
        const [fichier, type] = FICHIERS[pathname];
        res.writeHead(200, { 'Content-Type': type });
        return res.end(await readFile(new URL(`../${fichier}`, import.meta.url)));
      }
      if (pathname === '/api/anticipation' && req.method === 'GET') return json(res, await lire(source, stockage, COMPTE));
      // Chemin fixe AVANT /:id/… : « proposals » n'est pas un identifiant de carte.
      if (pathname === '/api/anticipation/proposals') {
        if (req.method === 'GET') return json(res, await mesPropositions(stockage, COMPTE));
        if (req.method === 'POST') return json(res, await proposer(stockage, COMPTE, await corpsJSON(req)));
      }
      const m = pathname.match(/^\/api\/anticipation\/([^/]+)\/(vote|maquette)$/);
      if (m && m[2] === 'vote' && req.method === 'PUT') return json(res, await voter(source, stockage, COMPTE, decodeURIComponent(m[1]), (await corpsJSON(req)).on));
      if (m && m[2] === 'maquette' && req.method === 'GET') {
        const r = await maquette(source, decodeURIComponent(m[1]));
        if (r.html == null) return json(res, r);
        res.writeHead(200, r.entetes);
        return res.end(r.html);
      }
      return json(res, { statut: 404, corps: { error: 'Introuvable.' } });
    } catch (err) {
      return json(res, { statut: 500, corps: { error: err.message } });
    }
  });
}

// Lancé directement (pas importé par un test) : écoute sur 127.0.0.1 seulement.
if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  creerServeur().listen(4791, '127.0.0.1', () => console.log('Anticipation, produit d\'exemple : http://127.0.0.1:4791'));
}
