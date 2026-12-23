"""
Redressement des pages croches d'un scan (photographiées de biais), proposé à l'utilisateur et appliqué par le calque.

La mesure est celle du Scan multi-colonnes (`scan_colonnes.redresser_et_mesurer`) : inclinaison et cisaillement par
demi-page. Une marge couleur papier est ajoutée AVANT la rotation pour que les coins ne soient pas rognés : la page
redressée est donc un peu plus grande que l'originale. Rien n'est redressé sans un choix de l'utilisateur, écrit dans
`<source>_redressement.json` ; le PDF n'est jamais modifié.
"""

from __future__ import annotations

import math
import os
import threading
from typing import Callable

import fitz
import numpy as np
from PIL import Image

from app.services import scan_colonnes
from app.services.persistance import ecrire_json_atomique, lire_json_tolerant

MARGE = 0.04        # part de la hauteur ajoutée sur chaque bord (suffit à INCLINAISON_MAX sur une demi-page)
_VERROU = threading.Lock()     # deux cases cochées vite ne doivent pas s'écraser


def redresser_page(page: fitz.Page, mesures: dict | None = None) -> tuple[np.ndarray, list[float], bool]:
    """(image RGB, angle par demi-page, croche). Page droite : le rendu tel quel, sans marge. `mesures` : voir
    `replacer`."""
    pix = page.get_pixmap(dpi=scan_colonnes.DPI_RENDU, colorspace=fitz.csRGB, alpha=False)
    brut = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    marge = round(MARGE * pix.height)
    papier = tuple(int(v) for v in np.percentile(brut, 85, axis=(0, 1)))
    grande = Image.new("RGB", (pix.width + 2 * marge, pix.height + 2 * marge), papier)
    grande.paste(Image.fromarray(brut), (marge, marge))
    if mesures is not None:
        mesures.update(marge=marge, hauteur=grande.height)
    sortie, angles = scan_colonnes.redresser_et_mesurer(grande, mesures=mesures)
    if sortie is grande:
        return brut.copy(), angles, False
    return np.array(sortie), angles, True


def replacer(mesures: dict) -> Callable[[float, float], tuple[float, float]]:
    """Point (px du rendu d'origine) → le même point sur l'image redressée : marge, rotation, puis cisaillement."""
    marge, hauteur = mesures["marge"], mesures["hauteur"]

    def point(x: float, y: float) -> tuple[float, float]:
        x, y = x + marge, y + marge
        for (x0, x1), angle, k in zip(mesures["moities"], mesures["angles"], mesures["cisaillements"]):
            if x0 <= x < x1:
                cx, cy = (x0 + x1) / 2, hauteur / 2
                cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
                dx, dy = x - cx, y - cy
                x, y = cx + cos * dx + sin * dy, cy - sin * dx + cos * dy
                return x - k * (y - hauteur / 2), y
        return x, y

    return point


def chemin_choix(source_path: str) -> str:
    return f"{os.path.splitext(source_path)[0]}_redressement.json"


def lire(source_path: str) -> list[int]:
    """Numéros (à partir de 1) des pages que l'utilisateur a demandé de redresser."""
    data = lire_json_tolerant(chemin_choix(source_path))
    pages = data.get("pages") if isinstance(data, dict) else None
    return sorted({p for p in pages or [] if isinstance(p, int) and p >= 1})


def choisir(source_path: str, page: int, redresser: bool) -> list[int]:
    with _VERROU:
        pages = set(lire(source_path))
        pages.add(page) if redresser else pages.discard(page)
        ecrire_json_atomique(chemin_choix(source_path), {"pages": sorted(pages)})
    return sorted(pages)
