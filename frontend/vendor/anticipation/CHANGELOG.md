# Journal des versions — anticipation

Versions sémantiques : **majeure** = un produit doit changer son code ou migrer sa base (signature, contrat de source
ou de stockage, `schema.sql`, éléments de page attendus par `anticipation-ui.js`) ; **mineure** = ajout compatible ;
**correctif** = rien à changer côté produit.

## 1.2.0 — 14/12/2026

Textes et thème d'une carte, statut « idée ». Rien à changer pour un produit existant.

- Statut `idee` (avant `maquette`) : une carte proposée sans maquette ; elle reste ouverte aux votes.
- Champs facultatifs `libelleBouton` (« Ouvrir le rapport » ; « Fermer… » une fois ouverte) et `legende` (phrase sous la
  maquette, à la place des deux phrases du module). Rendus par `carteVue`, échappés par l'écran.
- La date d'une carte dit « Livrée le » (livrée), « Mise à jour le » (carte de suivi : revue ou audit) ou « Proposée le ».
- Option d'écran `suivreTheme` (défaut `false`) : le `data-theme` de `<html>` est écrit dans la maquette, rechargée quand
  il change.

## 1.1.0 — 12/12/2026

Maquettes fonctionnelles sous une CSP stricte (sans `'unsafe-inline'`). Rien à changer pour un produit existant.

- `maquette()` rend aussi `entetes` : type, pas de cache et une politique propre à la maquette (`sandbox`, aucune
  requête, scripts seulement pour une carte `scripts: true`), valable même si l'adresse est ouverte directement.
- Option d'écran `maquetteParAdresse` (défaut `false`) : une maquette à scripts se charge par son adresse, pas en `srcdoc`.

## 1.0.0 — 08/12/2026

Première version autonome (tag `anticipation/v1.0.0` du dépôt `modules-communs`), découpée depuis l'onglet Anticipation
de castellana (bilbao #418) : mêmes règles, mêmes tables, même écran.

- Noyau pur `anticipation-core.js` : votes (nombre réglable), cartes closes, propositions, vue d'une carte, lecture
  seule, nom de maquette, `validerCartes`.
- Logique des routes sans framework `anticipation-serveur.js`.
- Sources de cartes : `sourceStatique` (Workers) et `sourceDossier` (Node).
- Stockages : `stockageD1`, `stockageMemoire`. Tables `anticipation_votes` et `anticipation_proposals` (`schema.sql`).
- UI en script classique `anticipation-ui.js` (`anticipationDemarrer(options)`) et `anticipation.css`.
- Produit d'exemple sans dépendance.
