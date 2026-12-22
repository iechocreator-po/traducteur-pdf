"""Redressement proposé pour un scan croche : mesure, choix de l'utilisateur, page redressée sans rognage."""

import io

import fitz
import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.services import redressement


def _page_scannee(tmp_path, angle: float) -> str:
    image = Image.new("RGB", (1100, 1400), (232, 232, 228))
    dessin = ImageDraw.Draw(image)
    for y in range(150, 1250, 34):
        for x in range(120, 960, 22):
            dessin.rectangle([x, y, x + 13, y + 15], fill=(20, 20, 20))
    tampon = io.BytesIO()
    image.rotate(angle, resample=Image.BICUBIC, fillcolor=(232, 232, 228)).save(tampon, "PNG")
    doc = fitz.open()
    page = doc.new_page(width=396, height=504)
    page.insert_image(page.rect, stream=tampon.getvalue())
    chemin = str(tmp_path / "scan.pdf")
    doc.save(chemin)
    return chemin


@pytest.mark.parametrize("angle, attendue", [(0.0, False), (4.0, True)])
def test_detecte_seulement_la_page_croche(tmp_path, angle, attendue):
    with fitz.open(_page_scannee(tmp_path, angle)) as doc:
        image, angles, croche = redressement.redresser_page(doc[0])
    assert croche is attendue
    assert image.shape[1] > 1100 if attendue else image.shape[1] == 1100    # marge : rien de rogné
    if attendue:
        assert angles[0] == pytest.approx(-angle, abs=0.3)


def test_choix_enregistre_puis_retire(tmp_path):
    source = str(tmp_path / "doc.pdf")
    assert redressement.lire(source) == []
    assert redressement.choisir(source, 4, True) == [4]
    assert redressement.choisir(source, 2, True) == [2, 4]
    assert redressement.choisir(source, 4, False) == [2]
    assert redressement.lire(source) == [2]


def test_un_point_suit_la_rotation_de_la_page(tmp_path):
    """La couche de texte du scan est replacée avec la même géométrie que l'image."""
    mesures: dict = {}
    with fitz.open(_page_scannee(tmp_path, 4.0)) as doc:
        brut = doc[0].get_pixmap(dpi=200, colorspace=fitz.csRGB, alpha=False)
        image, _angles, _croche = redressement.redresser_page(doc[0], mesures)
    avant = np.frombuffer(brut.samples, np.uint8).reshape(brut.height, brut.width, 3).mean(axis=2) < 80
    apres = image.mean(axis=2) < 80
    point = redressement.replacer(mesures)
    ys, xs = np.nonzero(avant)
    places = [point(x, y) for x, y in zip(xs[::97], ys[::97])]
    assert np.mean([apres[int(round(y)), int(round(x))] for x, y in places]) > 0.9
