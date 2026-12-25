"""
Édition des pages d'un PDF : fusionner des documents, ajouter ou retirer des pages. Sans LLM ni OCR.

Une seule opération : composer un NOUVEAU PDF à partir d'une liste ordonnée de pages prises dans un ou plusieurs
PDF. Fusionner, ajouter et supprimer ne sont que des listes différentes.

Règles :
  - les PDF sources ne sont jamais modifiés ni écrasés (pas plus qu'un fichier existant : le nom est numéroté) ;
  - le résultat est écrit à côté de la première source, atomiquement ;
  - les signets des pages conservées suivent : ils donnent ses chapitres à la traduction.
"""

from __future__ import annotations

import os

from app.services.persistance import ecrire_binaire_atomique
from app.services.uploads import assainir_nom

PAGES_MAX = 5000
LARGEUR_VIGNETTE = 180
LARGEUR_PAGE_MAX = 2400
PIXELS_MAX = 12_000_000          # page très allongée ou très grande : l'image reste bornée


class EditionInvalide(Exception):
    """La demande ne permet pas d'écrire un PDF correct."""


def _ouvrir(chemin_pdf: str):
    import pymupdf
    try:
        doc = pymupdf.open(chemin_pdf)
    except Exception as e:
        raise EditionInvalide(f"PDF illisible : {e}")
    if doc.needs_pass:
        doc.close()
        raise EditionInvalide("Ce PDF est protégé par un mot de passe : impossible de le modifier ici.")
    return doc


def infos(chemin_pdf: str) -> dict:
    """`tailles` : [largeur, hauteur] de chaque page en points, pour les règles et le zoom de la vue Document."""
    with _ouvrir(chemin_pdf) as doc:
        tailles = [[round(p.rect.width, 1), round(p.rect.height, 1)] for p in doc]
        return {"chemin": chemin_pdf, "nom": os.path.basename(chemin_pdf), "nb_pages": doc.page_count,
                "tailles": tailles}


def vignette(chemin_pdf: str, page: int, largeur: int = LARGEUR_VIGNETTE) -> bytes:
    """La page en PNG, `largeur` pixels de large au plus (vignette par défaut)."""
    import pymupdf
    with _ouvrir(chemin_pdf) as doc:
        if not 1 <= page <= doc.page_count:
            raise EditionInvalide(f"Page {page} absente (le document en a {doc.page_count}).")
        p = doc[page - 1]
        surface = max(p.rect.width * p.rect.height, 1)
        zoom = min(largeur / max(p.rect.width, 1), (PIXELS_MAX / surface) ** 0.5)
        return p.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")


def _chemin_libre(dossier: str, nom: str) -> str:
    """`nom.pdf`, sinon `nom_2.pdf`, `nom_3.pdf`… : on n'écrase jamais un fichier."""
    base = assainir_nom(nom)
    if base.lower().endswith(".pdf"):   # seul « .pdf » s'enlève : « Tome 2.5 » garde son point
        base = base[:-4]
    chemin = os.path.join(dossier, f"{base}.pdf")
    n = 2
    while os.path.exists(chemin):
        chemin = os.path.join(dossier, f"{base}_{n}.pdf")
        n += 1
    return chemin


def _series(pages: list[tuple[str, int]]):
    """Regroupe les pages consécutives d'une même source : (chemin, première, dernière)."""
    series: list[list] = []
    for chemin, page in pages:
        if series and series[-1][0] == chemin and series[-1][2] + 1 == page:
            series[-1][2] = page
        else:
            series.append([chemin, page, page])
    return series


def _signets(tocs: dict[str, list], pages: list[tuple[str, int]]) -> list[list]:
    """Signets des pages conservées, renumérotés. Niveaux resserrés : PyMuPDF refuse un saut de niveau."""
    signets: list[list] = []
    niveau_precedent = 0
    for position, (chemin, page) in enumerate(pages, start=1):
        for niveau, titre, cible, *_ in tocs[chemin]:
            if cible == page:
                niveau_precedent = min(niveau, niveau_precedent + 1)
                signets.append([niveau_precedent, titre, position])
    return signets


def composer(pages: list[tuple[str, int]], nom: str = "") -> dict:
    """Écrit le PDF fait des `pages` (chemin, numéro à partir de 1), dans cet ordre."""
    import pymupdf

    if not pages:
        raise EditionInvalide("Il faut garder au moins une page.")
    if len(pages) > PAGES_MAX:
        raise EditionInvalide(f"Plus de {PAGES_MAX} pages : découpez d'abord le document.")

    sources: dict = {}
    sortie = pymupdf.open()
    try:
        for chemin, page in pages:
            if chemin not in sources:
                sources[chemin] = _ouvrir(chemin)
            if not 1 <= page <= sources[chemin].page_count:
                raise EditionInvalide(f"Page {page} absente de {os.path.basename(chemin)}.")
        for chemin, debut, fin in _series(pages):
            sortie.insert_pdf(sources[chemin], from_page=debut - 1, to_page=fin - 1)
        if sortie.page_count != len(pages):
            raise EditionInvalide(f"{sortie.page_count} page(s) copiée(s) sur {len(pages)}.")
        signets = _signets({c: d.get_toc() for c, d in sources.items()}, pages)
        if signets:
            sortie.set_toc(signets)
        premiere = pages[0][0]
        nom = nom.strip() or f"{os.path.splitext(os.path.basename(premiere))[0]}_modifie"
        chemin_sortie = _chemin_libre(os.path.dirname(premiere), nom)
        ecrire_binaire_atomique(chemin_sortie, sortie.tobytes(garbage=3, deflate=True))
    finally:
        sortie.close()
        for doc in sources.values():
            doc.close()
    return {"chemin": chemin_sortie, "nom": os.path.basename(chemin_sortie), "nb_pages": len(pages)}
