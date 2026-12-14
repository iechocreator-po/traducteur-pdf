// Composant du navigateur (script classique), testé par morceaux dans un contexte vm : échappement, iframe isolée,
// liens, revue, noms de premier niveau.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const src = readFileSync(new URL('./anticipation-ui.js', import.meta.url), 'utf8');
const pick = (name) => src.slice(src.indexOf(`function ${name}(`), src.indexOf('\n}\n', src.indexOf(`function ${name}(`)) + 3);
const bloc = (nom) => src.slice(src.indexOf(`const ${nom}`), src.indexOf('};', src.indexOf(`const ${nom}`)) + 2).replace('const ', 'var ');

test('le script se charge seul, sans document ni produit, et ne déclare que des noms « antic »', () => {
  const ctx = vm.createContext({});
  vm.runInContext(src, ctx);
  assert.equal(typeof ctx.anticipationDemarrer, 'function');
  const noms = [...src.matchAll(/^(?:async\s+)?(?:function|const|let|var)\s+([A-Za-z_$][\w$]*)/gm)].map((m) => m[1]);
  for (const n of noms) assert.match(n, /antic/i, `nom de premier niveau sans « antic » : ${n}`);
});

test('sous-entrées et commits échappés, commits seulement sur ce qui est livré', () => {
  const ctx = vm.createContext({});
  vm.runInContext(`${bloc('ANTIC_STATUT')}\n${pick('anticEsc')}\n${pick('anticCommitsHTML')}\n${pick('anticElementsHTML')}`, ctx);
  assert.match(ctx.anticCommitsHTML(['31a3873']), /dans le commit <code>31a3873<\/code>/);
  assert.match(ctx.anticCommitsHTML(['1395e47', '31a3873abcdef']), /dans les commits <code>1395e47<\/code>, <code>31a3873<\/code>/);
  assert.equal(ctx.anticCommitsHTML(['<b>x</b>', 'zz']), '');
  assert.equal(ctx.anticCommitsHTML(undefined), '');
  const html = ctx.anticElementsHTML([
    { titre: 'Fait <i>x</i>', statut: 'livree', featureId: 470, commits: ['1395e47'] },
    { titre: 'À faire', statut: 'planifiee', commits: ['abcdef1'] },
  ]);
  assert.match(html, /Livrée.*Fait &lt;i&gt;x&lt;\/i&gt;.*#470/s);
  assert.match(html, /1395e47/);
  assert.doesNotMatch(html, /abcdef1/, 'pas de commit sur une sous-entrée non livrée');
  assert.equal(ctx.anticElementsHTML(undefined), '');
});

test('maquetteParAdresse : seule une carte à scripts se charge par son adresse, toujours dans un bac à sable', () => {
  const ctx = vm.createContext({});
  vm.runInContext(`${pick('anticEsc')}\n${src.match(/^function anticParAdresse.*$/m)[0]}\n${pick('anticFrameHTML')}`, ctx);
  const o = { base: '/api/anticipation', maquetteParAdresse: true };
  const html = ctx.anticFrameHTML({ id: 'a"b', titre: 't', scripts: true }, o);
  assert.match(html, /sandbox="allow-scripts" src="\/api\/anticipation\/a%22b\/maquette"/);
  assert.doesNotMatch(ctx.anticFrameHTML({ id: 'a', titre: 't' }, o), / src=/);
  assert.doesNotMatch(ctx.anticFrameHTML({ id: 'a', titre: 't', scripts: true }, { ...o, maquetteParAdresse: false }), / src=/);
});

test('iframe sans permission, scripts seuls pour une carte `scripts: true`, jamais allow-same-origin', () => {
  const ctx = vm.createContext({});
  vm.runInContext(`${pick('anticEsc')}\n${src.match(/^function anticParAdresse.*$/m)[0]}\n${pick('anticFrameHTML')}`, ctx);
  assert.match(ctx.anticFrameHTML({ id: 'a', titre: 't' }), /sandbox=""/);
  assert.match(ctx.anticFrameHTML({ id: 'a', titre: 't', scripts: 'true' }), /sandbox=""/, 'seul le booléen true ouvre les scripts');
  assert.match(ctx.anticFrameHTML({ id: 'a', titre: 't', scripts: true }), /sandbox="allow-scripts"/);
  assert.doesNotMatch(pick('anticFrameHTML'), /allow-same-origin|allow-forms|allow-top-navigation|allow-popups/);
  assert.equal((src.match(/<iframe/g) || []).length, 1, 'une seule iframe, construite par anticFrameHTML');
});

test('références cliquables seulement en http(s), échappées, ouvertes dans un nouvel onglet', () => {
  const ctx = vm.createContext({});
  vm.runInContext(`${pick('anticEsc')}\n${pick('anticLinksHTML')}`, ctx);
  const html = ctx.anticLinksHTML([
    { titre: 'Bon <b>lien</b>', url: 'https://example.com/a?x=1&y=2', note: 'note "x"' },
    { titre: 'Piège', url: 'javascript:alert(1)' },
    { titre: 'Autre piège', url: 'data:text/html,<script>' },
  ]);
  assert.match(html, /href="https:\/\/example\.com\/a\?x=1&amp;y=2"/);
  assert.match(html, /target="_blank" rel="noopener noreferrer"/);
  assert.doesNotMatch(html, /javascript:|data:text/);
  assert.doesNotMatch(html, /<b>lien<\/b>/);
  assert.equal(ctx.anticLinksHTML(undefined), '');
  assert.equal(ctx.anticLinksHTML([{ url: 'ftp://x' }]), '');
});

test('dernière revue et dernier audit affichés, échappés ; rien sans données', () => {
  const ctx = vm.createContext({});
  vm.runInContext(`${bloc('ANTIC_REVUE_STATUT')}\n${pick('anticEsc')}\n${pick('anticDate')}\n${pick('anticRevueHTML')}`, ctx);
  const html = ctx.anticRevueHTML({
    derniereRevue: { date: '2026-10-31', statut: 'corrigee', portee: 'Revue <b>x</b>', commits: ['6cda4cf', 'pas-un-commit'] },
    dernierAudit: { date: '2026-10-22', portee: 'Audit pages', commits: ['d38fb80'] },
  });
  assert.match(html, /Dernière revue du code/);
  assert.match(html, /Constats corrigés/);
  assert.match(html, /Revue &lt;b&gt;x&lt;\/b&gt;/);
  assert.match(html, /<code>6cda4cf<\/code>/);
  assert.doesNotMatch(html, /pas-un-commit/);
  assert.match(html, /Dernier audit.*d38fb80/s);
  assert.equal(ctx.anticRevueHTML({}), '');
});

test('carte : préfixe d\'identifiant du produit, échappé ; lecture seule sans bouton de vote', () => {
  const ctx = vm.createContext({});
  vm.runInContext(src, ctx);
  vm.runInContext("anticOptions = { ...ANTIC_DEFAUTS, prefixeId: 'suivi <#' };", ctx);
  const carte = { id: 'a', titre: 't', description: 'd', onglet: 'o', statut: 'maquette', date: '2026-11-01', featureId: 7, votes: 1, voted: false, hasMaquette: false };
  const html = ctx.anticCardHTML(carte, { remaining: 5 });
  assert.match(html, /suivi &lt;#7/);
  assert.match(html, /data-antic="vote"/);
  assert.doesNotMatch(ctx.anticCardHTML(carte, { readOnly: true }), /data-antic="vote"/);
});

test('1.2.0 : libellé du bouton, légende, date et thème de la maquette', () => {
  const ctx = vm.createContext({ document: { documentElement: { dataset: { theme: 'dark"x' } } } });
  vm.runInContext(src, ctx);
  vm.runInContext("anticOptions = { ...ANTIC_DEFAUTS, suivreTheme: true };", ctx);
  assert.equal(ctx.anticLibelleBouton({}, false), 'Ouvrir la maquette');
  assert.equal(ctx.anticLibelleBouton({ libelleBouton: 'Ouvrir le rapport' }, false), 'Ouvrir le rapport');
  assert.equal(ctx.anticLibelleBouton({ libelleBouton: 'Ouvrir le rapport' }, true), 'Fermer le rapport');
  assert.equal(ctx.anticLibelleDate({ statut: 'livree' }), 'Livrée le');
  assert.equal(ctx.anticLibelleDate({ statut: 'planifiee', dernierAudit: {} }), 'Mise à jour le');
  assert.equal(ctx.anticLibelleDate({ statut: 'idee' }), 'Proposée le');
  const cadre = ctx.anticFrameHTML({ id: 'a', titre: 't', scripts: true, legende: 'Rapport <b>x</b>' }, ctx.anticOptions);
  assert.match(cadre, /Rapport &lt;b&gt;x&lt;\/b&gt;/);
  assert.doesNotMatch(cadre, /vraies données/);
  assert.equal(ctx.anticAvecTheme('<html lang="fr"><body></body></html>'), '<html data-theme="dark&quot;x" lang="fr"><body></body></html>');
  vm.runInContext("anticOptions = { ...ANTIC_DEFAUTS };", ctx);
  assert.equal(ctx.anticAvecTheme('<html>'), '<html>', 'sans l\'option, la maquette reste telle quelle');
});
