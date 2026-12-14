# anticipation — module partagé (cartes à venir, maquettes, votes, propositions)

> **Module**, pas un produit : pas de nom de code, pas de déploiement. Dossier `2000_DigitalProducts/modules/anticipation/`,
> dépôt commun `iechocreator-po/modules-communs` (tags `anticipation/vX.Y.Z`). Contexte : `../CLAUDE.md` et le
> `CLAUDE.md` racine du portfolio, section « Modules partagés ». Mode d'emploi : [`README.md`](README.md).
> Versions : [`CHANGELOG.md`](CHANGELOG.md).

## Ce que le module est, ce qu'il n'est pas

- Il applique les règles (votes limités et reprenables, cartes closes, propositions bornées) et affiche les cartes.
- Il ne connaît **aucun produit** : ni comptes, ni drapeaux, ni outil de suivi, ni cartes réelles. Le produit lui passe
  sa source de cartes, son stockage, l'identifiant du compte (tiré de la session) et ses textes (options de l'UI).
- Ce qui reste dans chaque produit : `cards.json` et les maquettes, le contrôle d'accès (drapeau…), la vue
  d'administration (propositions avec le nom des comptes), la purge des lignes d'un compte supprimé.

## Commandes

```bash
npm test              # depuis anticipation/ : node --test, aucune dépendance
npm run exemple       # produit d'exemple sur http://127.0.0.1:4791
```

## À ne pas relâcher

- Règles du README (« Règles à ne pas relâcher ») : aucun nombre de votes inventé, maquette jamais injectée (iframe
  `sandbox`, jamais `allow-same-origin`), seule une maquette nommée par une carte sort, aucun nom de compte exposé.
- `anticipation-ui.js` est un **script classique** (portée globale partagée avec le produit) : tout nom de premier
  niveau contient « antic » (un test le vérifie).
- `anticipation-source.js` et le noyau n'importent **jamais** `node:` : ils tournent dans un Worker. Ce qui lit le disque
  va dans `anticipation-dossier.js`.
- Aucune dépendance npm.
- Un changement de `schema.sql`, d'une signature exportée, du contrat de source ou de stockage, ou des éléments de page
  attendus par l'UI est une **version majeure**, avec notes de migration dans `CHANGELOG.md`.

## Produits qui l'embarquent

| Produit | Dossier | Version |
|---|---|---|
| castellana | `trading-assistant/vendor/anticipation/` | `anticipation/v1.1.0` |
| duncan (assistant-perso) | `assistant-perso/vendor/anticipation/` | `anticipation/v1.0.0` |
