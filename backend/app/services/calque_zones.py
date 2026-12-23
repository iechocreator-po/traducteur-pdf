"""
Zones du calque, dessinées à la main sur l'aperçu d'une page : ce que la détection n'a pas bien fait.

  conserver : la zone garde l'original (rien n'y est lu, effacé ni posé) : logo, numéro, ornement ;
  bloc      : la zone est relue seule et posée comme UN paragraphe (PDF scannés seulement).

Rectangles en fractions de la page (0 à 1) : indépendants de la résolution de l'aperçu et du rendu. Écrites dans
`<source>_calque_zones.json`, à côté du PDF, qui n'est jamais modifié.
"""

from __future__ import annotations

import os
import threading

from app.services.persistance import ecrire_json_atomique, lire_json_tolerant

TYPES = ("conserver", "bloc")
NB_MAX_ZONES = 60
COTE_MIN = 0.005
_VERROU = threading.Lock()     # deux enregistrements rapprochés ne doivent pas s'écraser


def chemin_zones(source_path: str) -> str:
    return f"{os.path.splitext(source_path)[0]}_calque_zones.json"


def normaliser(zones) -> list[dict]:
    """Les zones valides, rognées à la page. Ce qui est mal formé ou minuscule est écarté."""
    sortie: list[dict] = []
    for z in zones if isinstance(zones, list) else []:
        try:
            x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in z["rect"])
            genre = z["type"]
        except (KeyError, TypeError, ValueError):
            continue
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
        if genre in TYPES and x1 - x0 >= COTE_MIN and y1 - y0 >= COTE_MIN:
            sortie.append({"type": genre, "rect": [round(v, 5) for v in (x0, y0, x1, y1)]})
    return sortie[:NB_MAX_ZONES]


def lire(source_path: str) -> dict[int, list[dict]]:
    """{numéro de page (à partir de 1) : zones}. Fichier absent ou illisible : aucune zone."""
    data = lire_json_tolerant(chemin_zones(source_path))
    pages = data.get("pages") if isinstance(data, dict) else None
    sortie = {}
    for cle, zones in (pages or {}).items():
        if str(cle).isdigit() and (valides := normaliser(zones)):
            sortie[int(cle)] = valides
    return sortie


def enregistrer(source_path: str, page: int, zones) -> list[dict]:
    """Remplace les zones d'une page ; liste vide : la page revient à la détection seule."""
    valides = normaliser(zones)
    with _VERROU:
        toutes = lire(source_path)
        if valides:
            toutes[page] = valides
        else:
            toutes.pop(page, None)
        ecrire_json_atomique(chemin_zones(source_path), {"pages": {str(k): v for k, v in sorted(toutes.items())}})
    return valides


def contient(zone: dict, x: float, y: float) -> bool:
    x0, y0, x1, y1 = zone["rect"]
    return x0 <= x <= x1 and y0 <= y <= y1
