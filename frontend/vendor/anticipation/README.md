# Module « anticipation » — ce que le produit pourrait devenir

Module autonome, sans dépendance, né dans castellana (onglet Anticipation, bilbao #418, 12/10/2026). Il montre aux
utilisateurs des **cartes** de fonctionnalités à venir, chacune avec une **maquette** facultative (HTML autonome affiché
dans une iframe isolée). Chaque compte dispose de **votes limités** (5 par défaut), qu'il reprend quand il veut ; une
carte livrée ou rejetée rend ses votes. On peut aussi **proposer** une amélioration (5 par jour au plus).

Les cartes ne sont **pas** en base : elles vivent dans un `cards.json` du produit, versionné avec son code. Seuls les
choix des comptes (votes, propositions) sont stockés.

## Démarrer en cinq minutes

```bash
node exemple/serveur.mjs      # Node 20+, aucune dépendance ; puis ouvrir http://127.0.0.1:4791
```

Le produit d'exemple (`exemple/`) branche les étapes ci-dessous : trois cartes, une maquette, votes et propositions en
mémoire pour un compte fictif.

## Contenu du dossier

| Fichier | Rôle |
|---|---|
| `anticipation-core.js` | Noyau pur (module ES) : `checkVote`, `votesRemaining`, `checkProposal`, `etat`, `etatLectureSeule`, `carteVue`, `maquetteFichier`, `validerCartes`. Aucun accès réseau, base ni fichier. |
| `anticipation-serveur.js` | Logique des routes, sans framework : `lire`, `lireSeul`, `voter`, `proposer`, `mesPropositions`, `maquette`. |
| `anticipation-source.js` | Source de cartes **statique** (`sourceStatique(cardsData, maquettes)`) : Cloudflare Workers, tests. |
| `anticipation-dossier.js` | Source de cartes lue dans un **dossier** (`sourceDossier(url)`, Node, `node:fs`) : relue à chaque appel. |
| `anticipation-d1.js` | Stockage des votes et propositions dans Cloudflare D1 (ou tout objet qui imite son API). |
| `anticipation-memoire.js` | Stockage en mémoire : tests, exemple, démo. Rien ne survit à un redémarrage. |
| `schema.sql` | Tables `anticipation_votes` et `anticipation_proposals`. |
| `anticipation-ui.js` | Script **classique** pour le navigateur : cartes, filtres, tri, épingles, votes, maquette, propositions. |
| `anticipation.css` | Styles du composant (jetons sémantiques du design system iecho). |
| `*.test.js` | Tests : `npm test` (ou `node --test "*.test.js"`). |
| `exemple/` | Produit d'exemple sans dépendance : `serveur.mjs` (node:http), `index.html`, `cartes/` (cards.json et une maquette). |

## Intégrer le module dans un produit

1. **Copier** une version taguée du module (dépôt `iechocreator-po/modules-communs`, tag `anticipation/vX.Y.Z` ; commande
   dans le `README.md` du dépôt) dans le produit, par exemple `vendor/anticipation/`, avec un fichier `VERSION`. Garder
   `package.json` (`"type": "module"`) dans la copie. Jamais un lien ni un import relatif vers un autre dépôt.
2. **Écrire les cartes** dans un dossier du produit (castellana : `anticipation/`) : un `cards.json` et une maquette HTML
   autonome par carte qui en a une. Une carte :
   ```json
   { "id": "export-csv", "numero": "E01", "titre": "…", "description": "…", "onglet": "Réglages",
     "statut": "maquette", "date": "2026-12-01", "maquette": "export-csv.html" }
   ```
   `statut` : `idee`, `maquette`, `planifiee`, `en_construction`, `livree`, `rejetee`. Facultatifs : `libelleBouton`, `legende`, `featureId` (identifiant
   dans l'outil de suivi), `liens` (`[{ titre, url, note }]`, http(s) seulement), `commits` (identifiants de livraison),
   `elements` (sous-entrées avec leur statut), `epingle`, `scripts: true` (maquette fonctionnelle), `derniereRevue`,
   `dernierAudit`. `validerCartes(cartes)` dit ce qui ne va pas : à mettre dans un test du produit.
3. **Choisir la source et le stockage** :
   - un Worker importe `cards.json` et les maquettes au build (Wrangler : règle `Text` pour `**/*.html`) et appelle
     `sourceStatique(cardsData, { 'export-csv.html': html, … })` ; une app Node appelle `sourceDossier(new URL('…/', import.meta.url))` ;
   - `stockageD1(db)` (créer les tables avec `schema.sql`) ; `stockageMemoire()` pour une démo.
   - **Sans comptes** (app locale, vitrine) : pas de stockage du tout, `lireSeul(source)` renvoie `readOnly: true` et
     l'écran cache les votes.
4. **Brancher les routes** derrière la session du produit, avec l'identifiant du compte tiré de la session, jamais du
   corps. Déclarer `/api/anticipation/proposals` **avant** `/api/anticipation/:id/…`. Exemple Hono :
   ```js
   app.get('/api/anticipation', async (c) => { const r = await lire(source, stockageD1(c.env.DB), c.get('userId')); return c.json(r.corps, r.statut); });
   app.get('/api/anticipation/proposals', async (c) => { const r = await mesPropositions(stockageD1(c.env.DB), c.get('userId')); return c.json(r.corps, r.statut); });
   app.post('/api/anticipation/proposals', async (c) => { const r = await proposer(stockageD1(c.env.DB), c.get('userId'), await c.req.json().catch(() => ({}))); return c.json(r.corps, r.statut); });
   app.put('/api/anticipation/:id/vote', async (c) => { const b = await c.req.json().catch(() => ({})); const r = await voter(source, stockageD1(c.env.DB), c.get('userId'), c.req.param('id'), b.on); return c.json(r.corps, r.statut); });
   app.get('/api/anticipation/:id/maquette', async (c) => { const r = await maquette(source, c.req.param('id'));
     return r.html == null ? c.json(r.corps, r.statut) : c.body(r.html, 200, r.entetes); });
   ```
   Le produit décide **qui** voit l'onglet (drapeau, rôle…) et le vérifie côté serveur sur chaque route : cacher l'onglet
   dans le navigateur ne protège rien. `options` (dernier argument) : `{ maxVotes, limites }`.
5. **Afficher l'écran** : `anticipation.css` et `anticipation-ui.js` dans la page, les éléments `#antic-content`
   (obligatoire), `#antic-mine` et `#antic-status`, un formulaire `onsubmit="anticSubmitProposal(event)"` (champs
   `titre`, `onglet`, `description`), puis, quand l'onglet doit apparaître :
   ```html
   <script> anticipationDemarrer({ fetchJSON, cleEpingles: 'mon-produit-epingles', merci: 'Merci !', prefixeId: '#' }); </script>
   ```
   Toutes les options sont facultatives (`base`, `fetchJSON`, `cleEpingles`, `merci`, `lectureSeule`, `prefixeId`, `suivreTheme`, `maquetteParAdresse`).
6. **Supprimer un compte** : effacer ses lignes de `anticipation_votes` et `anticipation_proposals` (le module ne connaît
   pas les comptes du produit).

## Règles à ne pas relâcher

- **Jamais un chiffre qui ment** : sans comptes, aucun nombre de votes (`null`, jamais 0).
- **Une maquette n'est jamais injectée dans la page** : `srcdoc` d'une iframe `sandbox=""` ; `allow-scripts` seulement
  pour une carte `scripts: true`, et jamais `allow-same-origin`. Les maquettes sont des fichiers du dépôt du produit,
  jamais du contenu saisi par un utilisateur.
- **Page à CSP stricte** (sans `'unsafe-inline'`) : passer `maquetteParAdresse: true` à `anticipationDemarrer` et envoyer
  les `entetes` rendus par `maquette()`. Un `srcdoc` hérite de la CSP de la page, qui bloquerait les scripts de la
  maquette ; chargée par son adresse, elle a sa propre politique (`sandbox allow-scripts`, aucune requête). L'API doit
  être authentifiée par cookie : une iframe n'envoie pas d'en-tête `Authorization`.
- **Seule une maquette nommée par une carte**, au nom simple en `.html`, sort par l'API ; le dossier des cartes n'est
  jamais servi comme fichiers statiques.
- **Les règles de vote sont côté serveur** (noyau) ; l'écran ne fait que les afficher.
- **Aucun nom de compte** ne sort des routes : totaux par carte seulement.
