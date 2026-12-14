"""Onglet Anticipation : lecture des cartes (frontend/anticipation/cards.json) et de leurs pages.

Le module partagé `anticipation` (copie vendorée dans frontend/vendor/anticipation/) est écrit en JavaScript ; le backend
de toledo est en Python. Ce fichier reproduit donc, en lecture seule, ce que `etatLectureSeule` et `maquette()` du module
renvoient. Deux écarts voulus par rapport au module :
  - une carte de toledo nomme sa page par `page` (chemin sous frontend/docs/), pas par `maquette` : les pages existent
    déjà et servent aussi hors de l'onglet ;
  - toledo n'a qu'un utilisateur : ni votes ni propositions (`readOnly: true`, jamais un 0 inventé).
`tests/test_anticipation_parite.py` compare ces sorties à celles du noyau JS vendoré : un changement du module qui ne
serait pas répercuté ici fait échouer ce test.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[3] / "frontend"
FICHIER_CARTES = FRONTEND / "anticipation" / "cards.json"
DOSSIER_DOCS = FRONTEND / "docs"

# Même garde que le test de cards.json et que l'écran : sous docs/, sans « .. » ni « // ».
PAGE_VALIDE = re.compile(r"docs/[a-z0-9][a-z0-9/-]*\.html")
LIEN_CSS = re.compile(r'<link\b[^>]*rel="stylesheet"[^>]*href="([^"]+)"[^>]*>', re.IGNORECASE)

LEGENDE_MAQUETTE = "Maquette non fonctionnelle, chiffres d'exemple."
LEGENDE_PAGE = "Page du projet affichée telle quelle : consultation seule, aucune action sur vos documents."


def lire_cartes() -> list[dict]:
    """Cartes du fichier, ou [] s'il est illisible (jamais d'exception, comme `cartesDe` du module)."""
    try:
        data = json.loads(FICHIER_CARTES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    cartes = data.get("cards") if isinstance(data, dict) else data
    return [c for c in cartes if isinstance(c, dict)] if isinstance(cartes, list) else []


def page_valide(page: object) -> bool:
    return isinstance(page, str) and PAGE_VALIDE.fullmatch(page) is not None and "//" not in page


def _legende(carte: dict) -> str | None:
    if isinstance(carte.get("legende"), str):
        return carte["legende"]
    if not page_valide(carte.get("page")):
        return None
    return LEGENDE_MAQUETTE if "/maquettes-flux/" in carte["page"] else LEGENDE_PAGE


def carte_vue(c: dict) -> dict:
    """Ce que le navigateur reçoit d'une carte (même forme que `carteVue` du module, sans compte)."""
    avec_page = page_valide(c.get("page"))
    return {
        "id": c.get("id"), "numero": c.get("numero"), "featureId": c.get("featureId"), "titre": c.get("titre"),
        "description": c.get("description"), "onglet": c.get("onglet"), "statut": c.get("statut"), "date": c.get("date"),
        "liens": c.get("liens") or [], "commits": c.get("commits") or [], "elements": c.get("elements") or [],
        "epingle": c.get("epingle") is True,
        "derniereRevue": c.get("derniereRevue") or None, "dernierAudit": c.get("dernierAudit") or None,
        "hasMaquette": avec_page,
        # Les pages de toledo portent leurs propres scripts (cartographie interactive) : même bac à sable que le module.
        "scripts": avec_page,
        "votes": None, "voted": False,
        "libelleBouton": c["libelleBouton"] if isinstance(c.get("libelleBouton"), str) else None,
        "legende": _legende(c),
    }


def etat_lecture_seule() -> dict:
    return {"readOnly": True, "maxVotes": None, "remaining": None, "cards": [carte_vue(c) for c in lire_cartes()]}


def entetes_maquette() -> dict[str, str]:
    """Mêmes en-têtes que `entetesMaquette(true)` du module : bac à sable à scripts, aucune requête sortante."""
    csp = "; ".join([
        "sandbox allow-scripts", "default-src 'none'", "script-src 'unsafe-inline'",
        "style-src 'unsafe-inline' https://fonts.googleapis.com", "font-src data: https://fonts.gstatic.com",
        "img-src data:", "base-uri 'none'", "form-action 'none'", "frame-ancestors 'self'",
    ])
    return {"Cache-Control": "no-store", "X-Frame-Options": "SAMEORIGIN", "Content-Security-Policy": csp}


def _sous(dossier: Path, chemin: Path) -> bool:
    try:
        chemin.resolve().relative_to(dossier.resolve())
    except ValueError:
        return False
    return True


def html_page(id_carte: str) -> str | None:
    """HTML autonome de la page d'une carte (feuilles de style intégrées), ou None : carte ou page inconnue.

    Seule la page nommée par une carte sort. Une feuille de style n'est lue que sous frontend/ : une iframe en
    `srcdoc` ne résout pas les chemins relatifs, et la page n'a droit à aucune requête (CSP).
    """
    carte = next((c for c in lire_cartes() if c.get("id") == id_carte), None)
    if carte is None or not page_valide(carte.get("page")):
        return None
    fichier = FRONTEND / carte["page"]
    if not _sous(DOSSIER_DOCS, fichier) or not fichier.is_file():
        return None
    html = fichier.read_text(encoding="utf-8")

    def integrer(m: re.Match) -> str:
        feuille = (fichier.parent / m.group(1)).resolve()
        if not _sous(FRONTEND, feuille) or not feuille.is_file():
            return m.group(0)
        return f"<style>{feuille.read_text(encoding='utf-8')}</style>"

    return LIEN_CSS.sub(integrer, html)
