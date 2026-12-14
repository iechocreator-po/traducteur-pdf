// Logique des routes avec la source statique, la source dossier et le stockage en mémoire.
import test from 'node:test';
import assert from 'node:assert/strict';
import { lire, lireSeul, voter, proposer, mesPropositions, maquette } from './anticipation-serveur.js';
import { sourceStatique } from './anticipation-source.js';
import { sourceDossier } from './anticipation-dossier.js';
import { stockageMemoire } from './anticipation-memoire.js';

const cartes = { cards: [
  { id: 'a', titre: 'A', description: 'd', onglet: 'o', statut: 'maquette', date: '2026-11-01', maquette: 'a.html' },
  { id: 'b', titre: 'B', description: 'd', onglet: 'o', statut: 'planifiee', date: '2026-11-02' },
  { id: 'close', titre: 'C', description: 'd', onglet: 'o', statut: 'livree', date: '2026-10-01', maquette: 'absente.html' },
] };
const source = sourceStatique(cartes, { 'a.html': '<!doctype html><p>A</p>' });

test('lire : totaux de tous les comptes, ce que CE compte a voté', async () => {
  const st = stockageMemoire();
  await voter(source, st, 1, 'a', true);
  await voter(source, st, 2, 'a', true);
  const r = await lire(source, st, 1);
  assert.equal(r.statut, 200);
  const a = r.corps.cards.find((c) => c.id === 'a');
  assert.deepEqual([a.votes, a.voted], [2, true]);
  assert.equal(r.corps.remaining, 4);
});

test('voter : idempotent, reprise, erreurs avec leur statut HTTP', async () => {
  const st = stockageMemoire();
  assert.equal((await voter(source, st, 1, 'a', true)).corps.remaining, 4);
  assert.equal((await voter(source, st, 1, 'a', true)).corps.remaining, 4, 'deux fois = une fois');
  assert.equal((await voter(source, st, 1, 'a', false)).corps.remaining, 5);
  assert.deepEqual(await voter(source, st, 1, 'zzz', true), { statut: 404, corps: { error: 'Carte inconnue : zzz', code: 'UNKNOWN_CARD' } });
  assert.equal((await voter(source, st, 1, 'close', true)).statut, 409);
  assert.equal((await voter(source, st, 1, 'a', 'oui')).statut, 400);
  assert.equal((await voter(source, st, 1, 'b', true, { maxVotes: 0 })).corps.code, 'NO_VOTES_LEFT');
});

test('proposer : nettoie, limite par jour, liste du compte seulement', async () => {
  const st = stockageMemoire();
  const r = await proposer(st, 1, { titre: '  Une  idée ', description: 'Pourquoi' });
  assert.equal(r.statut, 201);
  assert.deepEqual(r.corps.proposal, { id: 1, titre: 'Une idée', onglet: 'Autre', statut: 'nouvelle' });
  assert.equal((await proposer(st, 1, { titre: '', description: 'x' })).statut, 400);
  for (let i = 0; i < 4; i++) await proposer(st, 1, { titre: `t${i}`, description: 'd' });
  assert.match((await proposer(st, 1, { titre: 'trop', description: 'd' })).corps.error, /Limite de 5/);
  assert.equal((await mesPropositions(st, 1)).corps.proposals.length, 5);
  assert.equal((await mesPropositions(st, 2)).corps.proposals.length, 0, 'jamais les propositions d\'un autre compte');
});

test('maquette : HTML d\'une carte, 404 si inconnue ou absente', async () => {
  const a = await maquette(source, 'a');
  assert.equal(a.statut, 200);
  assert.equal(a.html, '<!doctype html><p>A</p>');
  assert.match(a.entetes['Content-Type'], /^text\/html/);
  assert.match(a.entetes['Content-Security-Policy'], /^sandbox; default-src 'none'/, 'sans scripts: true, aucun script');
  assert.doesNotMatch(a.entetes['Content-Security-Policy'], /script-src/);
  assert.equal((await maquette(source, 'b')).statut, 404);
  assert.equal((await maquette(source, 'close')).corps.error, 'Maquette absente.');
  assert.equal((await maquette(source, 'zzz')).corps.error, 'Maquette inconnue.');
});

test('lecture seule : readOnly, aucun nombre de votes', async () => {
  const r = await lireSeul(source);
  assert.equal(r.corps.readOnly, true);
  assert.ok(r.corps.cards.every((c) => c.votes === null));
});

test('source dossier : cartes et maquettes du produit d\'exemple, nom refusé hors liste', async () => {
  const src = sourceDossier(new URL('./exemple/cartes/', import.meta.url));
  const cards = await src.cartes();
  assert.ok(cards.length >= 2);
  const avec = cards.find((c) => c.maquette);
  const r = await maquette(src, avec.id);
  assert.equal(r.statut, 200);
  assert.match(r.html, /<!doctype html>/i);
  assert.equal(await src.maquette('inexistante.html'), null);
});

test('maquette à scripts : politique propre, isolée, sans accès au réseau', async () => {
  const csp = (scripts) => maquette({ cartes: async () => [{ id: 'x', maquette: 'x.html', scripts }], maquette: async () => '<p>x</p>' }, 'x')
    .then((r) => r.entetes['Content-Security-Policy']);
  const live = await csp(true);
  assert.match(live, /^sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline';/);
  assert.doesNotMatch(live, /allow-same-origin|connect-src|allow-forms|allow-popups/);
  assert.doesNotMatch(await csp('true'), /allow-scripts|script-src/, 'seul le booléen true ouvre les scripts');
});
