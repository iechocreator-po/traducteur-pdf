"""
Images générées rattachées aux scènes (épopée E16, #618).

L'utilisateur colle le prompt dans Midjourney (ou un autre outil), télécharge l'image obtenue et la dépose ici : toledo
ne génère rien. Une image par scène, écrite à côté de la traduction sous `<sortie sans .md>.illu_<id de scène>.<ext>`.
Fichiers à plat, jamais de sous-dossier : la purge des uploads garde tout dossier qui contient autre chose que sa source.

Le type est décidé par le CONTENU (octets magiques, puis ouverture par Pillow), jamais par le nom ni l'extension envoyés.
Le nom du fichier envoyé n'est jamais utilisé : l'identifiant de scène vient de l'état, pas du client.
"""

import io
import os
import re
import time

from app.models.schemas import EtatJobIllustration

TAILLE_MAX_IMAGE_OCTETS = 25 * 1024 * 1024
_TYPES = {"png": b"\x89PNG\r\n\x1a\n", "jpg": b"\xff\xd8\xff"}
EXTENSIONS = ("png", "jpg", "webp")
_MEDIA = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
_RE_ID = re.compile(r"^\d+-\d+$")


class ImageInvalide(Exception):
    """Contenu qui n'est pas une image PNG, JPEG ou WebP lisible, vide, trop gros ou scène inconnue."""


def type_image(octets: bytes) -> str | None:
    """« png », « jpg » ou « webp » d'après les premiers octets ; None sinon."""
    for ext, signature in _TYPES.items():
        if octets.startswith(signature):
            return ext
    if octets[:4] == b"RIFF" and octets[8:12] == b"WEBP":
        return "webp"
    return None


def media_type(ext: str) -> str:
    return _MEDIA[ext]


def _base(chemin_sortie: str) -> str:
    return os.path.splitext(chemin_sortie)[0]


def chemin_image(chemin_sortie: str, scene_id: str, ext: str) -> str:
    if not _RE_ID.fullmatch(scene_id) or ext not in EXTENSIONS:
        raise ImageInvalide("Identifiant de scène invalide.")
    return f"{_base(chemin_sortie)}.illu_{scene_id}.{ext}"


def mettre_de_cote(chemin_sortie: str, index_chapitre: int) -> int:
    """
    Renomme (jamais n'efface) les images d'un chapitre dont les scènes viennent d'être refaites. Retourne leur nombre.
    """
    dossier, base = os.path.split(_base(chemin_sortie))
    motif = re.compile(rf"{re.escape(base)}\.illu_{index_chapitre}-\d+\.({'|'.join(EXTENSIONS)})")
    horodatage = time.strftime("%Y%m%d-%H%M%S")
    nombre = 0
    for nom in os.listdir(dossier or "."):
        if motif.fullmatch(nom):
            chemin = os.path.join(dossier, nom)
            os.replace(chemin, f"{chemin}.ancienne-{horodatage}")
            nombre += 1
    return nombre


def trouver_image(chemin_sortie: str, scene_id: str) -> str | None:
    """Chemin de l'image de la scène, ou None."""
    if not _RE_ID.fullmatch(scene_id):
        return None
    for ext in EXTENSIONS:
        chemin = chemin_image(chemin_sortie, scene_id, ext)
        if os.path.isfile(chemin):
            return chemin
    return None


def lister_images(chemin_sortie: str, etat: EtatJobIllustration | None) -> dict[str, dict]:
    """{id de scène: {taille_octets, version}} pour les scènes de l'état qui ont une image. `version` (mtime) sert à
    rafraîchir la vignette après un remplacement."""
    images: dict[str, dict] = {}
    if etat is None:
        return images
    for chap in etat.chapitres:
        for s in chap.scenes:
            chemin = trouver_image(chemin_sortie, s.id)
            if chemin:
                st = os.stat(chemin)
                images[s.id] = {"taille_octets": st.st_size, "version": int(st.st_mtime)}
    return images


def enregistrer_image(chemin_sortie: str, etat: EtatJobIllustration | None, scene_id: str, lire_morceau) -> dict:
    """
    Écrit l'image de la scène (remplace l'ancienne). `lire_morceau()` rend le bloc suivant ou b"". Écriture atomique ;
    en cas d'échec l'ancienne image reste intacte.
    """
    ids = {s.id for c in (etat.chapitres if etat else []) for s in c.scenes}
    if scene_id not in ids:
        raise ImageInvalide("Scène inconnue : extrais d'abord les scènes de ce chapitre.")

    morceaux: list[bytes] = []
    taille = 0
    while True:
        bloc = lire_morceau()
        if not bloc:
            break
        taille += len(bloc)
        if taille > TAILLE_MAX_IMAGE_OCTETS:
            raise ImageInvalide(f"Image trop volumineuse (max {TAILLE_MAX_IMAGE_OCTETS // (1024 * 1024)} Mo).")
        morceaux.append(bloc)
    octets = b"".join(morceaux)
    if not octets:
        raise ImageInvalide("Fichier vide.")
    ext = type_image(octets)
    if ext is None:
        raise ImageInvalide("Seules les images PNG, JPEG et WebP sont acceptées.")
    try:
        from PIL import Image

        with Image.open(io.BytesIO(octets)) as im:
            im.verify()
    except Exception:
        raise ImageInvalide("Image illisible ou corrompue.")

    destination = chemin_image(chemin_sortie, scene_id, ext)
    partiel = f"{destination}.part"
    try:
        with open(partiel, "wb") as f:
            f.write(octets)
        os.replace(partiel, destination)
    finally:
        if os.path.exists(partiel):
            os.remove(partiel)
    # Une image d'un autre format pour la même scène est remplacée, pas gardée à côté.
    for autre in EXTENSIONS:
        if autre != ext:
            ancien = chemin_image(chemin_sortie, scene_id, autre)
            if os.path.isfile(ancien):
                os.remove(ancien)
    return {"scene": scene_id, "taille_octets": len(octets), "type": ext}


def retirer_image(chemin_sortie: str, scene_id: str) -> bool:
    """Retire l'image de la scène (le fichier seulement). Faux s'il n'y en avait pas."""
    chemin = trouver_image(chemin_sortie, scene_id)
    if chemin is None:
        return False
    os.remove(chemin)
    return True


def images_pour_export(chemin_sortie: str) -> list[dict]:
    """
    [{chapitre, titre_chapitre, id, titre, chemin}] des scènes qui ont une image, dans l'ordre des chapitres : ce que
    les exports d'un scan ajoutent en annexe. Vide si le flag `illustration_recit` est éteint (les exports restent alors ce
    qu'ils étaient) ou s'il n'y a ni état ni image. Les exports d'un document ordinaire placent, eux, chaque image en fin
    de son chapitre (`export_document.figures_scenes`).
    """
    from app.config.feature_flags import charger_flags
    from app.services.illustration_runner import lire_statut_illustration

    if not charger_flags().get("illustration_recit"):
        return []
    etat = lire_statut_illustration(chemin_sortie)
    if etat is None:
        return []
    trouvees = []
    for chap in sorted(etat.chapitres, key=lambda c: c.index):
        for sc in chap.scenes:
            chemin = trouver_image(chemin_sortie, sc.id)
            if chemin:
                trouvees.append({"chapitre": chap.index, "titre_chapitre": chap.titre, "id": sc.id,
                                 "titre": sc.titre, "chemin": chemin})
    return trouvees
