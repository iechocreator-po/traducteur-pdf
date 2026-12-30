"""
Tag image Markdown, partagé par tous ses lecteurs. Le nom d'un document peut porter des parenthèses (« livre (1).pdf »),
et le dossier `_images` avec lui : un motif « tout sauf ) » coupait le chemin au milieu.
Jumeau web : `RE_CHEMIN_IMAGE` de frontend/js/module-bibliotheque.js.
"""

import os

CHEMIN_IMAGE = r"(?:[^()\n]|\((?:[^()\n]|\([^()\n]*\))*\))*"
TAG_IMAGE = r"!\[[^\]]*\]\(" + CHEMIN_IMAGE + r"\)"


def dossier_images(chemin_pdf: str) -> str:
    """`<base>_images` d'un document, sans parenthèses dans son nom : le tag Markdown reste lisible."""
    base, _ = os.path.splitext(chemin_pdf)
    dossier, nom = os.path.split(base)
    return os.path.join(dossier, nom.replace("(", "-").replace(")", "-") + "_images")
