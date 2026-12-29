"""
Feature flags simples, lus depuis plusieurs sources fusionnées.

Ordre de priorité (bas → haut) :
1. FLAGS_PAR_DEFAUT (ci-dessous, codé en dur) ;
2. bilbao.features.json à la RACINE du repo produit — artefact géré par la
   console bilbao (feature-factory), committé dans le repo (voir la clé
   "flags"). C'est le contrat d'intégration portfolio : bilbao émet ce fichier,
   JP le committe, et le produit l'honore ici ;
3. feature_flags.json (même dossier que ce module) — override local de dev, JAMAIS
   versionné (.gitignore) : committé, il masquait bilbao sur toutes les machines ;
4. variables d'environnement FEATURE_<NOM> — override ponctuel (CI, tests).
"""

import json
import os
import shutil
from pathlib import Path

CHEMIN_FLAGS_DEFAUT = Path(__file__).parent / "feature_flags.json"
# Racine du repo produit : config → app → backend → traducteur-pdf/
CHEMIN_FLAGS_BILBAO = Path(__file__).parents[3] / "bilbao.features.json"

FLAGS_PAR_DEFAUT = {
    "pause_reprise": True,
    "analyse_preliminaire": True,
    "extraction_urls": True,
    "agents_ia": False,
    "planification_differee": False,
    # Affichage du bouton « mode avancé » (barre supérieure). Off → le toggle
    # disparaît et le contenu avancé (Laboratoire, Résumé & Quiz) reste masqué.
    "mode_avance": True,
    # Bouton d'export HTML de la fiche d'étude (Bibliothèque, section avancée).
    "export_fiche_html": True,
    # Teasers (refonte Workflow) : fonctionnalités futures affichées dans le
    # Laboratoire avec capture d'intérêt (POST /api/interet).
    # Note : "voix personnalisées" n'est plus un teaser depuis l'ajout du
    # clonage vocal réel (moteur "openvoice") — sa carte est désormais pilotée
    # par la disponibilité du moteur (GET /tts/moteurs), pas par un flag.
    "teaser_export_pdf": True,
    # Extraction des images du PDF (pymupdf4llm) + affichage en Bibliothèque +
    # export HTML du document traduit avec images. Off par défaut (contrairement
    # aux autres flags) : touche l'extraction PDF et le chunking envoyé à Ollama,
    # rollout prudent le temps de valider sur un document réel.
    "extraction_images_pdf": False,
    # Laboratoire › onglet « Scan multi-colonnes » : nettoyage d'un PDF scanné (OCR refait
    # par colonne, sans LLM). N'affecte aucun flux existant — c'est un outil à part, déjà
    # derrière le mode avancé — d'où « on » par défaut, contrairement à extraction_images_pdf.
    "extraction_scan_colonnes": True,
    # Bibliothèque : boutons « PDF mis en page » et « HTML interactif ». Scan multi-colonnes : format d'origine,
    # illustrations replacées (services/reconstruction.py) ; autre document : texte recomposé, PDF A4 ou page
    # interactive avec l'original en regard (services/export_document.py).
    # Lecture seule sur le scan, écrit seulement à côté de la traduction → « on » par défaut.
    "reconstruction_scan": True,
    # Bibliothèque : « ✍ Signer un PDF » — signature visuelle apposée sur une copie `_signe.pdf`
    # (services/signature.py). Le PDF d'origine n'est jamais modifié.
    "signature_pdf": True,
    # Laboratoire › « Découper un PDF » : sections de N pages écrites à côté de la source
    # (services/decoupe.py). La source n'est jamais modifiée → « on » par défaut.
    "decoupe_pdf": True,
    # Épopée E16 « Illustrer un récit traduit » : extraction des scènes d'un chapitre traduit, prompts d'image et export
    # pour Midjourney (services/illustration*.py). Lit des chapitres déjà traduits et n'écrit qu'à côté (`.scenes.json`),
    # mais l'épopée est en cours de construction → « off » par défaut, activé par la Console de bilbao.
    "illustration_recit": False,
    # Épopée E17 « Calque » : le texte d'un PDF à couche texte est retiré de chaque page et la traduction reposée au même
    # endroit, fond et images intacts (services/calque*.py). Écrit `_calque.pdf` à côté de la traduction, ne modifie jamais
    # la source. Couvre aussi les scans (texte effacé dans l'image, services/calque_scan.py) → « on » partout (JP, 22/12/2026).
    "export_calque": True,
    # Habillage « planche » (docs/plan-transformation-pdf-os.md, lot 1) : rail des modules à gauche, planche quadrillée
    # verte, plateaux blancs, polices embarquées. Remplace les styles visuels tant qu'il est actif. Frontend seulement
    # (js/planche.js, css/planche/) → « off » par défaut jusqu'à la parité.
    "interface_planche": False,
    # Essai local : PDF-OS (@nebhron) affiché tel quel dans un onglet, depuis frontend/vendor/pdf-os/. Ce dossier n'est
    # pas versionné (aucune licence trouvée) : ne pas l'ajouter au dépôt ni le distribuer sans l'accord de l'auteur.
    "onglet_pdf_os": False,
}

EXTRACTEURS_PDF = [
    {"id": "pymupdf4llm",  "nom": "PyMuPDF4LLM",  "disponible": True},
    {"id": "marker",       "nom": "Marker",         "disponible": True},
    # OCR — pour les PDF sans couche texte exploitable (scans, exports Aperçu).
    # Nécessite le binaire système : brew install tesseract
    {"id": "tesseract",    "nom": "Tesseract (OCR)", "disponible": shutil.which("tesseract") is not None},
    {"id": "llamaparse",   "nom": "LlamaParse",     "disponible": False},
    {"id": "unstructured", "nom": "Unstructured",   "disponible": False},
]

EXTRACTEUR_PAR_DEFAUT = "pymupdf4llm"


def _seulement_booleens(flags) -> dict[str, bool]:
    """Un flag n'est qu'un booléen JSON. `"false"` (chaîne) était lu comme VRAI par `_exiger_flag` alors que
    /feature-flags l'affichait faux : l'interface masquait la fonction, la route restait ouverte."""
    if not isinstance(flags, dict):
        return {}
    return {k: v for k, v in flags.items() if isinstance(k, str) and isinstance(v, bool)}


def _lire_json_tolerant(chemin: Path):
    """Fichier absent ou invalide → None, jamais d'erreur : un JSON tronqué faisait répondre 500 à toutes les
    routes gardées par un flag, et casser l'extraction (est_active est appelé par pdf_extractor)."""
    if not chemin.exists():
        return None
    try:
        with open(chemin, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None


def _flags_bilbao() -> dict:
    """
    Flags gérés par bilbao (bilbao.features.json à la racine du repo). On ne lit
    que la clé "flags" ({str: bool}) ; les métadonnées (genere_par, produit…)
    sont ignorées. Fichier absent ou invalide → dict vide (jamais d'erreur).
    """
    data = _lire_json_tolerant(CHEMIN_FLAGS_BILBAO)
    return _seulement_booleens(data.get("flags") if isinstance(data, dict) else None)


VALEURS_VRAIES_ENV = ("1", "true", "yes", "on")


def charger_flags() -> dict[str, bool]:
    """
    Fusionne les feature flags selon l'ordre de priorité documenté en tête de
    module : défauts < artefact bilbao < feature_flags.json local < env FEATURE_*.
    Seules les valeurs booléennes comptent ; un fichier invalide est ignoré.
    """
    flags = dict(FLAGS_PAR_DEFAUT)

    flags.update(_flags_bilbao())
    flags.update(_seulement_booleens(_lire_json_tolerant(CHEMIN_FLAGS_DEFAUT)))

    for nom in flags:
        env_var = f"FEATURE_{nom.upper()}"
        if env_var in os.environ:
            flags[nom] = os.environ[env_var].strip().lower() in VALEURS_VRAIES_ENV

    return flags


def est_active(nom_flag: str) -> bool:
    return charger_flags().get(nom_flag, False)
