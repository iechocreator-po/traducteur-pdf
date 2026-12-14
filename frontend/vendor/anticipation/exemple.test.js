// Produit d'exemple : il démarre, sert la page et le composant, et ses routes répondent comme le README le décrit.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { creerServeur } from './exemple/serveur.mjs';
import { validerCartes, cartesDe } from './anticipation-core.js';

test('cartes de l\'exemple valides', () => {
  const data = JSON.parse(readFileSync(new URL('./exemple/cartes/cards.json', import.meta.url), 'utf8'));
  assert.deepEqual(validerCartes(cartesDe(data)), []);
});

test('produit d\'exemple : page, composant, vote, proposition, maquette', async (t) => {
  const serveur = creerServeur();
  await new Promise((ok) => serveur.listen(0, '127.0.0.1', ok));
  t.after(() => serveur.close());
  const base = `http://127.0.0.1:${serveur.address().port}`;
  const req = (chemin, init) => fetch(base + chemin, init);

  const page = await req('/');
  assert.match(page.headers.get('content-type'), /text\/html/);
  assert.match(await page.text(), /anticipationDemarrer/);
  assert.match((await req('/anticipation-ui.js')).headers.get('content-type'), /javascript/);
  assert.match((await req('/anticipation.css')).headers.get('content-type'), /text\/css/);
  assert.equal((await req('/exemple/cartes/cards.json')).status, 404, 'le dossier des cartes n\'est pas servi');

  const etat = await (await req('/api/anticipation')).json();
  assert.equal(etat.remaining, 5);
  const vote = await (await req('/api/anticipation/export-csv/vote', { method: 'PUT', body: JSON.stringify({ on: true }) })).json();
  assert.equal(vote.cards.find((c) => c.id === 'export-csv').votes, 1);
  assert.equal((await req('/api/anticipation/recherche/vote', { method: 'PUT', body: JSON.stringify({ on: true }) })).status, 409, 'carte livrée');

  const p = await req('/api/anticipation/proposals', { method: 'POST', body: JSON.stringify({ titre: 'Idée', description: 'Pourquoi' }) });
  assert.equal(p.status, 201);
  assert.equal((await (await req('/api/anticipation/proposals')).json()).proposals.length, 1);

  const m = await req('/api/anticipation/export-csv/maquette');
  assert.match(m.headers.get('content-type'), /text\/html/);
  assert.equal(m.headers.get('cache-control'), 'no-store');
  assert.equal((await req('/api/anticipation/mode-sombre/maquette')).status, 404);
});
