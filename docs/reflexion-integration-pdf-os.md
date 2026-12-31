# Réflexion : s'approprier PDF-OS dans Toledo

31/12/2026. Proposition à discuter : rien n'est décidé ni codé. S'appuie sur
[le plan « atelier »](plan-transformation-pdf-os.md) et sur le relevé des 207 fonctions
(`frontend/docs/mapping-pdf-os.html`, carte E19). PDF-OS n'a pas été exécuté pour ce document.

## Recommandation

Ne pas intégrer le code de PDF-OS. S'approprier ses idées : un document au centre, des outils autour, et quelques
fonctions reconstruites dans Toledo, choisies à l'usage.

Pourquoi pas le code :

- **Droits.** Aucune licence trouvée pour l'application (`licences.txt` ne couvre que ses composants). Le dépôt de
  Toledo est public : on ne peut ni le versionner, ni le modifier pour le redistribuer.
- **Entretien.** On n'a que le code compilé (`app.js`, 1,8 Mo, noms réduits). Le modifier ne serait pas tenable.
- **Cloisonnement.** L'onglet actuel tourne sur une autre origine : il ne voit ni vos documents ni la bibliothèque.
  C'est voulu, et c'est ce qui l'empêche d'être plus qu'une vitrine.
- **Confidentialité non vérifiée.** Son code mentionne un script chargé d'un CDN (OCR) et une fonction « Ask » qui
  envoie des pages à Claude. Je n'ai pas vérifié si cela se produit en local.

## Où en est Toledo

- Lots 0 à 4 du plan faits (coquille « planche », vue Document, actions, comparaison, export Word).
- Lot 5 (pivoter, réordonner, compresser, protéger, métadonnées) : présent dans l'onglet **PDF**. Le plan ne le dit
  pas encore ; recadrage non vérifié.
- Chez vous, `interface_planche` et `onglet_pdf_os` sont activés (ils restent désactivés par défaut).

Le principal défaut d'intégration vient de là : **trois endroits pour travailler sur des pages** (Document › « Pages »,
onglet PDF, onglet PDF-OS).

## Étapes proposées

| Étape | Contenu | Taille | Terminé quand |
|---|---|---|---|
| 1. Un seul établi | Document › « Pages » ouvre l'onglet PDF avec le document courant ; retirer la fenêtre `editeur-pages` | P à M | une seule façon de modifier des pages |
| 2. Le document suit partout | l'onglet PDF reprend le document ouvert même quand l'établi contient déjà un autre fichier (avec confirmation) | P | on ne rechoisit jamais un fichier |
| 3. Trouver dans le document | recherche de texte et panneau des signets dans la vue Document | M | on atteint un passage sans feuilleter |
| 4. Interroger le document | questions au modèle Ollama local, réponses citant les pages (lot 8) | M | rien ne sort de la machine |
| 5. Annoter | surlignage et notes, toujours dans une copie (début du lot 6) | G | les notes se relisent dans un autre lecteur |
| 6. Fermer la vitrine | retirer l'onglet PDF-OS ; le relevé E19 suffit comme référence | P | plus de code tiers à lancer |

J'écarterais pour l'instant : mesurer, modifier le texte d'un PDF, formulaires, recettes sur des lots. Ils
s'éloignent de ce qui distingue Toledo (comprendre un document dans sa langue). Le caviardage ne vaut la peine que si
vous en avez un besoin réel : mal fait, il laisse croire que le texte a disparu.

## À décider

1. **Usage réel d'abord.** Travailler une à deux semaines dans la planche et noter les frictions, avant les étapes 3 à 5.
2. **La planche par défaut ?** Si oui, l'ancienne interface peut être retirée après une période d'essai.
3. **Demander une licence à @nebhron ?** Utile seulement pour reprendre des morceaux précis ; cela ne change pas
   la recommandation tant que les sources ne sont pas disponibles.
4. **Suivi.** Si vous retenez des étapes, je les crée comme épopée et features dans bilbao.

L'app macOS reste hors périmètre.
