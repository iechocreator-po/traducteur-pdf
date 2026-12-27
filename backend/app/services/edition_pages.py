"""
Édition des pages d'un PDF : fusionner des documents, ajouter, retirer, réordonner et pivoter des pages, compresser,
protéger par mot de passe et écrire les métadonnées. Sans LLM ni OCR.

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
ROTATIONS = (0, 90, 180, 270)
MOT_DE_PASSE_MAX_OCTETS = 127    # limite du chiffrement AES-256 des PDF
# Compression des images : seules celles au-dessus de DPI_SEUIL sont ramenées à DPI_CIBLE. Avec perte.
DPI_SEUIL, DPI_CIBLE, QUALITE_JPEG = 160, 130, 70
CLES_METADONNEES = {"titre": "title", "auteur": "author", "sujet": "subject", "mots_cles": "keywords"}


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
    """
    `tailles` : [largeur, hauteur] de chaque page en points, pour les règles et le zoom de la vue Document.
    `taille_octets` et `metadonnees` : pour l'onglet PDF.
    """
    with _ouvrir(chemin_pdf) as doc:
        tailles = [[round(p.rect.width, 1), round(p.rect.height, 1)] for p in doc]
        meta = doc.metadata or {}
        return {"chemin": chemin_pdf, "nom": os.path.basename(chemin_pdf), "nb_pages": doc.page_count,
                "tailles": tailles, "taille_octets": os.path.getsize(chemin_pdf),
                "metadonnees": {fr: meta.get(en) or "" for fr, en in CLES_METADONNEES.items()}}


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


def _octets(sortie, chiffrement: dict, garbage: int = 3, **options) -> bytes:
    return sortie.tobytes(garbage=garbage, deflate=True, **chiffrement, **options)


def composer(pages: list[tuple[str, int]], nom: str = "", rotations: list[int] | None = None,
             compresser: bool = False, mot_de_passe: str = "", metadonnees: dict | None = None) -> dict:
    """
    Écrit le PDF fait des `pages` (chemin, numéro à partir de 1), dans cet ordre.

    `rotations` : quart(s) de tour ajouté(s) à chaque page, dans le même ordre que `pages`.
    `compresser` : réduit les images et les polices ; si le résultat n'est pas plus petit, on écrit la version
    normale et `compression` vaut « sans_effet » (jamais un gain annoncé qui n'existe pas).
    `metadonnees` : titre, auteur, sujet, mots_cles. Absentes, le nouveau PDF n'en porte aucune.
    """
    import pymupdf

    if not pages:
        raise EditionInvalide("Il faut garder au moins une page.")
    if len(pages) > PAGES_MAX:
        raise EditionInvalide(f"Plus de {PAGES_MAX} pages : découpez d'abord le document.")
    rotations = rotations or [0] * len(pages)
    if len(rotations) != len(pages) or any(r not in ROTATIONS for r in rotations):
        raise EditionInvalide("Rotation invalide : 0, 90, 180 ou 270 degrés, une par page.")
    if len(mot_de_passe.encode("utf-8")) > MOT_DE_PASSE_MAX_OCTETS:
        raise EditionInvalide(f"Mot de passe trop long ({MOT_DE_PASSE_MAX_OCTETS} octets au plus).")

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
        for page_sortie, rotation in zip(sortie, rotations):
            if rotation:
                page_sortie.set_rotation((page_sortie.rotation + rotation) % 360)
        if metadonnees:
            sortie.set_metadata({en: (metadonnees.get(fr) or "").strip() for fr, en in CLES_METADONNEES.items()})
        premiere = pages[0][0]
        nom = nom.strip() or f"{os.path.splitext(os.path.basename(premiere))[0]}_modifie"
        chemin_sortie = _chemin_libre(os.path.dirname(premiere), nom)
        chiffrement = {"encryption": pymupdf.PDF_ENCRYPT_AES_256, "user_pw": mot_de_passe,
                       "owner_pw": mot_de_passe} if mot_de_passe else {}
        contenu = _octets(sortie, chiffrement)
        compression = None
        if compresser:
            try:
                sortie.rewrite_images(dpi_threshold=DPI_SEUIL, dpi_target=DPI_CIBLE, quality=QUALITE_JPEG)
                sortie.subset_fonts()
                reduit = _octets(sortie, chiffrement, garbage=4, deflate_images=True, deflate_fonts=True, use_objstms=1)
            except Exception as e:
                raise EditionInvalide(f"Compression impossible sur ce PDF (décochez « Compresser ») : {e}")
            compression = "appliquee" if len(reduit) < len(contenu) else "sans_effet"
            if compression == "appliquee":
                contenu = reduit
        ecrire_binaire_atomique(chemin_sortie, contenu)
    finally:
        sortie.close()
        for doc in sources.values():
            doc.close()
    return {"chemin": chemin_sortie, "nom": os.path.basename(chemin_sortie), "nb_pages": len(pages),
            "taille_octets": len(contenu), "compression": compression, "protege": bool(mot_de_passe)}
