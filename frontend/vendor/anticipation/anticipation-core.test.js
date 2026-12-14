// Noyau pur : votes, propositions, vue d'une carte, lecture seule, nom de maquette, validation des cartes.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  votesRemaining, checkVote, checkProposal, isOpen, MAX_VOTES, STATUTS,
  carteVue, etat, etatLectureSeule, maquetteFichier, validerCartes, cartesDe,
} from './anticipation-core.js';

const cards = [
  { id: 'a', statut: 'maquette' }, { id: 'b', statut: 'planifiee' }, { id: 'c', statut: 'maquette' },
  { id: 'd', statut: 'maquette' }, { id: 'e', statut: 'maquette' }, { id: 'f', statut: 'maquette' },
  { id: 'livree', statut: 'livree' }, { id: 'rejetee', statut: 'rejetee' },
];

test('cinq votes au départ, un vote en moins par carte ouverte votée', () => {
  assert.equal(votesRemaining(cards, []), MAX_VOTES);
  assert.equal(votesRemaining(cards, ['a', 'b']), 3);
});

test('une carte livrée ou rejetée rend son vote', () => {
  assert.equal(votesRemaining(cards, ['a', 'livree', 'rejetee']), MAX_VOTES - 1);
});

test('voter puis reprendre son vote', () => {
  assert.deepEqual(checkVote(cards, [], 'a', true), { ok: true, noop: false });
  assert.deepEqual(checkVote(cards, ['a'], 'a', false), { ok: true, noop: false });
});

test('voter deux fois pour la même carte est sans effet, pas une erreur', () => {
  assert.deepEqual(checkVote(cards, ['a'], 'a', true), { ok: true, noop: true });
  assert.deepEqual(checkVote(cards, [], 'a', false), { ok: true, noop: true });
});

test('le sixième vote est refusé, et la reprise d\'un vote le rend possible', () => {
  const five = ['a', 'b', 'c', 'd', 'e'];
  assert.equal(checkVote(cards, five, 'f', true).code, 'NO_VOTES_LEFT');
  assert.equal(checkVote(cards, five.slice(1), 'f', true).ok, true);
});

test('nombre de votes réglable par le produit', () => {
  assert.equal(votesRemaining(cards, ['a'], 3), 2);
  assert.equal(checkVote(cards, ['a', 'b', 'c'], 'd', true, 3).code, 'NO_VOTES_LEFT');
  assert.match(checkVote(cards, ['a', 'b', 'c'], 'd', true, 3).error, /vos 3 votes/);
});

test('carte close ou inconnue : aucun vote, mais on peut toujours retirer un vote ancien', () => {
  assert.equal(checkVote(cards, [], 'livree', true).code, 'CLOSED');
  assert.equal(checkVote(cards, [], 'zzz', true).code, 'UNKNOWN_CARD');
  assert.equal(checkVote(cards, ['livree'], 'livree', false).code, 'CLOSED'); // close : plus aucune écriture
  assert.equal(checkVote(cards, [], 'a', 'oui').code, 'BAD_INPUT');
});

test('isOpen : les statuts connus', () => {
  assert.deepEqual(STATUTS.filter((s) => isOpen({ statut: s })), ['idee', 'maquette', 'planifiee', 'en_construction']);
  assert.equal(isOpen(undefined), false);
});

test('proposition : normalise les espaces, exige titre et description', () => {
  const ok = checkProposal({ titre: '  Heure   des résultats ', onglet: 'Option Lab', description: ' Voir avant ouverture ' });
  assert.deepEqual(ok, { ok: true, value: { titre: 'Heure des résultats', onglet: 'Option Lab', description: 'Voir avant ouverture' } });
  assert.equal(checkProposal({ titre: '', description: 'x' }).ok, false);
  assert.equal(checkProposal({ titre: 'x', description: '  ' }).ok, false);
  assert.equal(checkProposal({ titre: 'x', description: 'y' }).value.onglet, 'Autre');
});

test('proposition : bornes de longueur et limite quotidienne', () => {
  assert.equal(checkProposal({ titre: 'x'.repeat(121), description: 'y' }).ok, false);
  assert.equal(checkProposal({ titre: 'x', description: 'y'.repeat(2001) }).ok, false);
  assert.equal(checkProposal({ titre: 'x', description: 'y' }, 5).ok, false);
  assert.equal(checkProposal({ titre: 'x', description: 'y' }, 4).ok, true);
});

test('vue d\'une carte : champs publics seulement, maquette réduite à un booléen', () => {
  const v = carteVue({ id: 'a', titre: 't', description: 'd', onglet: 'o', statut: 'maquette', date: '2026-11-05', maquette: 'a.html', secret: 'x' }, { votes: 2, voted: true });
  assert.equal(v.hasMaquette, true);
  assert.equal('maquette' in v, false, 'le nom de fichier ne sort pas');
  assert.equal('secret' in v, false);
  assert.deepEqual([v.votes, v.voted, v.epingle, v.scripts], [2, true, false, false]);
  assert.deepEqual([v.liens, v.commits, v.elements, v.derniereRevue], [[], [], [], null]);
});

test('état d\'un compte : totaux, mes votes, votes restants', () => {
  const s = etat(cards, { a: 3, livree: 7 }, ['a']);
  assert.equal(s.maxVotes, MAX_VOTES);
  assert.equal(s.remaining, MAX_VOTES - 1);
  assert.deepEqual(s.cards.filter((c) => c.voted).map((c) => c.id), ['a']);
  assert.equal(s.cards.find((c) => c.id === 'b').votes, 0, 'aucun vote = 0, connu');
});

test('lecture seule : aucun nombre de votes (null, jamais 0)', () => {
  const s = etatLectureSeule([{ id: 'a', statut: 'maquette', maquette: 'a.html', epingle: true }, { id: 'b', statut: 'livree' }]);
  assert.equal(s.readOnly, true);
  assert.equal(s.remaining, null);
  assert.equal(s.maxVotes, null);
  assert.equal(s.cards[0].votes, null);
  assert.equal(s.cards[0].voted, false);
  assert.equal(s.cards[0].epingle, true);
  assert.equal(s.cards[1].hasMaquette, false);
});

test('cartesDe : objet { cards }, tableau, ou rien', () => {
  assert.deepEqual(cartesDe({ cards: [{ id: 'a' }] }), [{ id: 'a' }]);
  assert.deepEqual(cartesDe([{ id: 'a' }]), [{ id: 'a' }]);
  assert.deepEqual(cartesDe(null), []);
});

test('maquette : seule une maquette nommée par une carte, au nom simple en .html, peut sortir', () => {
  const data = [
    { id: 'ok', maquette: 'reglages-balayage.html' },
    { id: 'remonte', maquette: '../settings.json' },
    { id: 'xlsx', maquette: 'Copie de NOUVEAU TEMPLATE.xlsx' },
    { id: 'sans' },
  ];
  assert.equal(maquetteFichier(data, 'ok'), 'reglages-balayage.html');
  assert.equal(maquetteFichier(data, 'remonte'), null);
  assert.equal(maquetteFichier(data, 'xlsx'), null);
  assert.equal(maquetteFichier(data, 'sans'), null);
  assert.equal(maquetteFichier(data, 'inconnue'), null);
});

test('validerCartes : doublons, statuts inconnus, nom de maquette refusé', () => {
  assert.deepEqual(validerCartes([{ id: 'a', numero: 'E01', titre: 't', description: 'd', statut: 'maquette', maquette: 'a.html' }]), []);
  const e = validerCartes([
    { id: 'a', numero: 'E01', titre: 't', description: 'd', statut: 'maquette' },
    { id: 'a', numero: 'E01', titre: 't', description: 'd', statut: 'bof', maquette: '../x', elements: [{ titre: 's', statut: 'zz' }] },
    { titre: 'sans id' },
  ]);
  for (const motif of [/Identifiant en double : a/, /Numéro en double : E01/, /statut inconnu « bof »/, /maquette refusé/, /sous-entrée « s »/, /sans identifiant/]) {
    assert.ok(e.some((x) => motif.test(x)), `attendu : ${motif}`);
  }
});

test('1.2.0 : statut « idee », libellé du bouton et légende repris seulement s\'ils sont du texte', () => {
  const base = { id: 'a', titre: 't', description: 'd', onglet: 'o', statut: 'idee', date: '2026-12-14' };
  assert.deepEqual(validerCartes([base]), []);
  assert.equal(carteVue(base).libelleBouton, null);
  assert.equal(carteVue(base).legende, null);
  const v = carteVue({ ...base, libelleBouton: 'Ouvrir le rapport', legende: 'Rapport' });
  assert.equal(v.libelleBouton, 'Ouvrir le rapport');
  assert.equal(v.legende, 'Rapport');
  assert.equal(carteVue({ ...base, libelleBouton: 42, legende: {} }).libelleBouton, null);
});
