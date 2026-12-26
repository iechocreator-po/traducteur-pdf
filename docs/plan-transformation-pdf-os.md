# Plan de transformation — Toledo « atelier » (inspiré de PDF-OS)

Rédigé le 24/12/2026 ; lots 0 à 4 codés le 25/12/2026 (état plus bas). Aucune épopée ni feature n'est créée dans bilbao.

Référence observée : PDF-OS (@nebhron), https://claude.ai/artifact/G59RbKzZ7PgxdMpYQonYPu. Analyse faite à partir de son
code compilé, de sa feuille de style et de sa vignette ; **l'éditeur n'a pas été exécuté**.

## 1. Règles de départ

- **Réécriture.** Aucune licence n'a été trouvée pour le code de PDF-OS : on n'en copie ni `app.js`, ni `style.css`, ni
  icônes, ni nom, ni logo. On reproduit des idées d'interface et des fonctions.
- **100 % local**, sans CDN, sans build, comme aujourd'hui.
- **L'ancienne interface reste disponible** derrière un flag (`interface_planche`, off par défaut) jusqu'à la parité.
- **macOS hors périmètre** jusqu'à la fin du lot 3 (écart volontaire, comme celui du 7/11/2026).

## 2. Le changement de fond

Toledo est organisé **par module** (on va dans un onglet, puis on choisit un document). PDF-OS est organisé **par
document** (le document est ouvert au centre, on change d'outil autour). C'est ce changement qui donne la signature, plus
que les couleurs.

```
┌──────────────────────────────────────────────────────────────────┐
│ Toledo   [document ouvert ×]      Chercher un outil ⌘K   Exporter │
├───────┬──────────────────────────────────────────────────────────┤
│ Lire  │ [ barre d'outils de la tâche choisie ]                    │
│Traduire├──────────┬──────────────────────────────┬────────────────┤
│Comparer│ vignettes│  règle                        │ panneau de     │
│ Pages │ des pages│  planche quadrillée + feuille │ détails        │
│ Signer│          │                               │ (titre serif)  │
│ …     │          │  [page 3/6  − 46 % +] [étapes]│                │
└───────┴──────────┴──────────────────────────────┴────────────────┘
```

| Onglet actuel | Devient |
|---|---|
| Accueil, Parcours | écran de départ (4 travaux rapides) + tâche **Traduire** ; les étapes Déposer → Vérifier → Traduire → Utiliser forment le fil en pied |
| Bibliothèque | tâche **Lire** (texte, audio, résumé et quiz dans le panneau de détails) |
| Glossaire, Illustrations | tâches du rail |
| Laboratoire › Découper, Modifier les pages | tâche **Pages** |
| Laboratoire › Documents complexes, redressement | tâche **Scan** |
| Signature (bandeau Bibliothèque) | tâche **Signer** |
| Exports | tâche **Convertir** |
| Chronique, Anticipation, Réglages | bas du rail |

## 3. Signature visuelle

Huit marques à reproduire, par ordre d'effet :

1. **Planche quadrillée éclairée** : fond vert d'eau, grille 24 px et 120 px, halo lumineux, grain léger.
2. **Plateaux de papier** : rail, barre d'outils, détails et pied sont des cartes blanches flottantes à ombre douce.
3. **Feuille au centre** avec ombre portée, repères de coupe et légende en capitales à chasse fixe (« FIG. 3 · NOM »).
4. **Titres en serif**, interface en sans, compteurs en mono.
5. **Accent vert d'eau** de Toledo pour ce qui est actif ; rouge rubis réservé à ce qui supprime.
6. **Fond blanc de la tâche active qui glisse** dans le rail.
7. **La lumière de la planche se déplace** selon la tâche.
8. Gestes : arrivée douce des pages, pastilles de couleur, plus tard roue d'outils au clic droit.

Palette proposée (valeurs à nous, proches de la référence) :

| Jeton | Clair | Sombre |
|---|---|---|
| planche | `#9ed6c8` | `#0f3b35` |
| planche, creux | `#6fb9a8` | `#08221e` |
| grille fine / forte | blanc 24 % / 42 % | vert pâle 8 % / 17 % |
| panneau | `#ffffff` | `#0c1a21` |
| puits | `#eef4f8` | `#152933` |
| encre / encre douce | `#0d202c` / `#455a6a` | `#e7f2f7` / `#a2b9c5` |
| accent | `#0f766e` | `#2dd4bf` |
| suppression | `#c51431` | `#ff7585` |

Rayons : 10 px (contrôles), 14 px (plateaux). Transition : `cubic-bezier(.2,.7,.2,1)`.

**Polices** : Newsreader (ou Hedvig Letters Serif), Geist, Geist Mono, sous licence OFL, hébergées dans
`frontend/fonts/` depuis leurs sources officielles. C'est une exception à la règle « polices système seulement » ;
sans elle : Iowan Old Style, système, SF Mono.

**Où** : `frontend/css/planche/` (palette, coquille, composants), chargé seulement avec le flag. La palette y surcharge
les variables sémantiques (`--accent`, `--surface`…) sans toucher à `tokens.css`. Le style actuel `atelier` porte déjà
ce nom dans `STYLES_IDS` : nommer le nouveau habillage `planche` pour éviter la collision.

## 4. Lots

Tailles relatives : P petite, M moyenne, G grande. Chaque lot est livrable seul.

| Lot | Contenu | Taille | Terminé quand |
|---|---|---|---|
| **0. Maquette** | page HTML statique : coquille et signature, clair et sombre, écrans Lire, Traduire, Pages | P | vous validez le look |
| **1. Coquille** | flag, rail, barre d'outils, panneau, pied, palette et polices ; les modules actuels sont logés dedans | G | tout ce qui marche aujourd'hui marche dans la coquille |
| **2. Document au centre** | document ouvert unique, vignettes, feuille sur la planche, zoom, navigation, règles, écran de départ | G | on ouvre un PDF et on change de tâche sans le rechoisir |
| **3. Ce que Toledo sait déjà** | brancher Traduire, Lire, Pages, Signer, Scan, Convertir, Glossaire, Illustrer ; recherche d'outil ⌘K | G | parité ; le flag peut passer à on |
| **4. Comparer et exporter** | original et traduction côte à côte, superposition ; export Word | M | un chapitre se relit page en face de page |
| **5. Pages et protection** | pivoter, réordonner par glisser, recadrer, extraire ; compression, mot de passe, métadonnées | M | le résultat est toujours un nouveau fichier |
| **6. Annoter et caviarder** | surlignage, notes, dessin, tampons ; caviardage réel avec vérification que le texte a disparu | G | relu par extraction du fichier produit |
| **7. Formulaires et vérifications** | remplir, aplatir ; rapport d'accessibilité de base ; recettes sur un lot de fichiers | M | — |
| **8. Demander** | questions sur le document avec le modèle Ollama local, réponses citant les pages | M | aucune donnée ne sort de la machine |
| **9. À décider** | modifier le texte du PDF, mesurer sur plan, signature par certificat, roue d'outils | G | seulement si vous en avez l'usage |

### État du lot 1 (25/12/2026)

Livré derrière `interface_planche` (off) : rail des modules, barre d'outils listant les sections de la page, planche
verte, plateaux, polices embarquées, voyants API et Ollama en pied. **Reporté au lot 2**, faute de document ouvert à
décrire : panneau de détails, onglet du document, pied avec pagination et étapes.

Pour l'activer : `"interface_planche": true` dans `backend/app/config/feature_flags.json` (local), ou la Console de bilbao.

### État du lot 2 (25/12/2026)

Livré derrière le même flag : onglet « Document », écran de départ (dépôt, quatre travaux, documents déjà traduits),
vignettes, feuille avec règles en centimètres, zoom, navigation (boutons et flèches), panneau de détails et pastille du
document dans la barre du haut. Le document ouvert suit vers Parcours, Bibliothèque, Glossaire et Illustrations
(`js/planche-document.js`). Un Markdown s'affiche en texte, sans pages. Le rendu des pages réutilise
`/api/edition-pdf/info` et `/vignette` (tailles des pages et largeur demandée ajoutées).

**Reporté au lot 3** : transmettre le document à Accueil, Laboratoire (Pages, Scan), Signer et Convertir ; onglet
Document comme vue d'ouverture par défaut. Sur écran étroit, la pastille est masquée.

### État des lots 3 et 4 (25/12/2026)

**Lot 3.** La vue Document propose ses actions par groupe : Travailler (Traduire, Lire, Comparer, Ajouter au lot,
Glossaire, Illustrer), Document (Pages, Découper, Nettoyer un scan, Signer) et Exporter. Signer marche aussi sur un
document non traduit. Recherche d'outil ⌘K (`js/planche-recherche.js`, commandes fournies par l'événement
« planche-commandes »). Document est la vue d'ouverture à la première utilisation. L'Accueil ne reçoit le document
que sur demande (« Ajouter au lot »), pour ne pas lancer d'analyse à chaque passage.

**Lot 4.** « Comparer les pages » met l'original et le PDF calque côte à côte ou superposés ; sans calque, l'écran
propose de le créer ou de comparer le texte par chapitre (Bibliothèque). Export Word
(`services/export_word.py`, `/reconstruction/docx`), écrit avec la bibliothèque standard à la place de `python-docx` :
aucune dépendance ajoutée.

**Reste** : décider de passer le flag à on ; quand le serveur est éteint au chargement, l'onglet Document n'apparaît
qu'à la reconnexion.

## 5. Couverture des grandes fonctions de PDF-OS

| Fonction | Toledo aujourd'hui | Moyen | Lot |
|---|---|---|---|
| Read | lecture du texte traduit, audio | rendu des pages par PyMuPDF | 2, 3 |
| Comment | rien | annotations PyMuPDF, puis pdf.js pour la sélection | 6 |
| Measure | rien | côté navigateur | 9 |
| Edit | rien | PyMuPDF, limité (la mise en page ne se réécoule pas) | 9 |
| Pages | retirer, fusionner, découper | étendre `services/edition_pages.py` | 3, 5 |
| Fill & sign | signature visuelle | champs PyMuPDF ; pyHanko pour le certificat | 3, 7, 9 |
| Protect | rien | PyMuPDF (chiffrement, caviardage) | 5, 6 |
| Scan | OCR, colonnes, redressement, reconstruction | existant | 3 |
| Compare | rien | pages côte à côte, différence de texte | 4 |
| Convert | PDF, HTML, Markdown | `python-docx` pour Word | 3, 4 |
| Check | rien | contrôles maison, partiels | 7 |
| Batch | lot et planification de traductions | étendre à d'autres opérations | 7 |
| Ask | rien | Ollama local | 8 |

Les fonctions propres à Toledo (traduction par chapitres, glossaire, fiches, voix, calque, illustrations) restent sur le
moteur actuel : **le backend de traduction n'est pas touché**.

## 6. Contraintes et risques

- La Bibliothèque calcule sa hauteur avec `--hauteur-barre`, et la règle « barre supérieure sur une rangée » est à
  réécrire pour la coquille.
- `frontend/js/` compte environ 9 700 lignes liées au DOM actuel : loger les modules (lot 1) avant de les réécrire.
- Incrémenter `?v=N` à chaque changement de CSS ou JS.
- PyMuPDF est sous AGPL : à régler avant toute distribution.
- Une apparence très proche d'un produit tiers convient à un usage personnel ; avant une diffusion, s'en démarquer.

## 7. Décisions à prendre

1. **Accent** : décidé le 24/12/2026, vert d'eau de Toledo, planche verte comprise.
2. **Polices** : embarquer les trois polices OFL (proposé) ou rester sur les polices système.
3. **Périmètre** : s'arrêter après le lot 4 pour juger à l'usage (proposé) ou viser les 13 fonctions.
