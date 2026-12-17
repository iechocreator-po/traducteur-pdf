"""
Styles d'illustration prêts à choisir (épopée E16, #623) : un document a UN style, appliqué à toutes ses scènes.

Sans style, chaque image est tirée librement par le modèle (une ruine sort en photo, un personnage en bande dessinée).
Les textes sont en anglais : ils entrent tels quels dans le prompt. `negatif` complète le prompt négatif de ComfyUI ;
l'API cloud et Midjourney n'en ont pas.
"""

import hashlib
import os

STYLE_PAR_DEFAUT = "photo"

STYLES: dict[str, dict[str, str]] = {
    "photo": {"nom": "Photo cinématographique",
              "prompt": "cinematic photograph, photorealistic, natural light, muted earthy colors, 35mm film",
              "negatif": "comic, cartoon, anime, illustration, drawing, painting"},
    "peinture": {"nom": "Peinture à l'huile",
                 "prompt": "oil painting, classical adventure illustration, visible brushstrokes, muted earthy colors",
                 "negatif": "photograph, comic, cartoon, anime, 3d render"},
    "aquarelle": {"nom": "Aquarelle",
                  "prompt": "watercolor illustration, soft washes, paper texture, gentle muted palette",
                  "negatif": "photograph, comic, anime, 3d render, hard outlines"},
    "encre": {"nom": "Encre et gravure",
              "prompt": "black and white ink engraving, fine cross-hatching, vintage book illustration",
              "negatif": "color, photograph, anime, 3d render"},
    "bd": {"nom": "Bande dessinée",
           "prompt": "european comic book art, clean ink outlines, flat colors, ligne claire",
           "negatif": "photograph, photorealistic, 3d render, anime"},
    "concept": {"nom": "Art conceptuel",
                "prompt": "digital concept art, painterly, atmospheric lighting, cinematic composition",
                "negatif": "photograph, comic, cartoon, anime"},
}


def liste_styles() -> list[dict]:
    return [{"id": i, "nom": s["nom"], "prompt": s["prompt"]} for i, s in STYLES.items()]


def style_choisi(style_id: str, precisions: str) -> dict[str, str] | None:
    """
    Le préréglage du document : celui choisi ; à défaut de tout style, `photo`. Une fiche d'avant les préréglages (texte
    libre seul) garde son texte, sans préréglage qui le contredirait.
    """
    if style_id in STYLES:
        return STYLES[style_id]
    return None if precisions.strip() else STYLES[STYLE_PAR_DEFAUT]


def graine_du_document(chemin_sortie: str, graine: int | None) -> int:
    """
    Le tirage de départ du document : celui de la fiche, sinon un nombre stable tiré du nom du fichier. Il rend une image
    reproductible ; il rapproche peu deux scènes différentes (c'est le style qui fait l'essentiel).
    """
    if graine is not None:
        return graine
    return int.from_bytes(hashlib.sha256(os.path.basename(chemin_sortie).encode()).digest()[:6], "big")
