"""Nature d'un PDF source : texte natif, scan, scan avec couche OCR, mixte (services/nature_source.py)."""

import fitz
import pytest

from app.services import nature_source
from app.services.nature_source import analyser_nature, classer_page

PHRASE = "Le texte de cette page est assez long pour compter comme du texte. " * 3


def _image_pleine_page(page):
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 90), False)
    pix.set_rect(pix.irect, (200, 200, 200))
    page.insert_image(page.rect, pixmap=pix)


def _page_texte(doc):
    doc.new_page(width=300, height=400).insert_textbox(fitz.Rect(20, 20, 280, 380), PHRASE, fontsize=10)


def _page_texte_sur_fond(doc):
    p = doc.new_page(width=300, height=400)
    _image_pleine_page(p)
    p.insert_textbox(fitz.Rect(20, 20, 280, 380), PHRASE, fontsize=10)


def _page_scan(doc):
    _image_pleine_page(doc.new_page(width=300, height=400))


def _page_scan_ocr(doc):
    p = doc.new_page(width=300, height=400)
    _image_pleine_page(p)
    p.insert_textbox(fitz.Rect(20, 20, 280, 380), PHRASE, fontsize=10, render_mode=3)  # texte invisible


def _page_vide(doc):
    doc.new_page(width=300, height=400)


def _pdf(tmp_path, *pages):
    doc = fitz.open()
    for f in pages:
        f(doc)
    chemin = tmp_path / "doc.pdf"
    doc.save(str(chemin))
    return str(chemin)


@pytest.mark.parametrize("pages, attendu, classe", [
    ([_page_texte] * 3, "texte", "texte"),
    ([_page_scan] * 3, "scan", "page_image"),
    ([_page_scan_ocr] * 3, "scan_ocr", "scan_ocr"),
])
def test_nature_du_document(tmp_path, pages, attendu, classe):
    n = analyser_nature(_pdf(tmp_path, *pages))
    assert n.type == attendu
    assert n.pages == {classe: 3}
    assert n.nb_pages == n.pages_classees == 3 and n.echantillon is False


def test_image_de_fond_ne_fait_pas_un_scan(tmp_path):
    """Texte VISIBLE sur une image pleine page : texte natif (Truth or Dare), avec ses pages à fond signalées."""
    n = analyser_nature(_pdf(tmp_path, _page_texte_sur_fond, _page_texte_sur_fond, _page_texte))
    assert n.type == "texte"
    assert n.pages_fond_image == 2
    calque = next(t for t in n.traitements if t.id == "calque")
    assert calque.disponible is False and "2 page(s)" in calque.note


def test_texte_invisible_sous_image_est_une_couche_ocr(tmp_path):
    n = analyser_nature(_pdf(tmp_path, _page_scan_ocr))
    assert n.type == "scan_ocr"
    ids = [t.id for t in n.traitements]
    assert "traduction_texte" in ids and "scan_colonnes" in ids      # la couche existe, mais sa qualité est inconnue
    assert "OCR" in next(t for t in n.traitements if t.id == "traduction_texte").note


def test_document_mixte_et_pages_vides_ignorees(tmp_path):
    n = analyser_nature(_pdf(tmp_path, _page_texte, _page_scan, _page_vide, _page_vide))
    assert n.type == "mixte"
    assert n.pages == {"texte": 1, "page_image": 1, "vide": 2}


def test_pages_vides_ne_diluent_pas_la_nature(tmp_path):
    """Un livre de 3 pages de texte et 5 pages blanches reste un texte natif."""
    n = analyser_nature(_pdf(tmp_path, *([_page_texte] * 3 + [_page_vide] * 5)))
    assert n.type == "texte"


def test_document_vide_est_indetermine(tmp_path):
    n = analyser_nature(_pdf(tmp_path, _page_vide, _page_vide))
    assert n.type == "inconnu" and n.traitements == []


def test_scan_ne_propose_pas_la_traduction_directe(tmp_path):
    ids = [t.id for t in analyser_nature(_pdf(tmp_path, _page_scan, _page_scan)).traitements]
    assert "traduction_texte" not in ids and "scan_colonnes" in ids


def test_echantillon_annonce_quand_le_document_est_trop_long(tmp_path, monkeypatch):
    monkeypatch.setattr(nature_source, "MAX_PAGES_CLASSEES", 4)
    n = analyser_nature(_pdf(tmp_path, *([_page_texte] * 10)))
    assert n.echantillon is True and n.nb_pages == 10 and n.pages_classees == 4


def test_texte_illisible_est_traite_comme_un_scan():
    class FausseImage:
        def get_area(self):
            return 0

    class Rect:
        def get_area(self):
            return 100

    class PageCorrompue:
        rect = Rect()

        def get_text(self, _mode):
            return "\x01\x01\x01 �����" * 10

        def get_image_info(self):
            return []

        def get_drawings(self):
            return []

    assert classer_page(PageCorrompue()) == ("texte_corrompu", False)


@pytest.mark.parametrize("chemin", ["/n/existe/pas.pdf", "/x/doc.md"])
def test_nature_non_mesurable_est_none(chemin):
    """Ni fichier, ni PDF : None, jamais une valeur de remplacement."""
    assert analyser_nature(chemin) is None


def test_analyse_expose_la_nature(tmp_path, monkeypatch):
    from app.agents import analysis_agent

    chemin = _pdf(tmp_path, _page_scan, _page_scan)
    resultat = analysis_agent.analyser_pdf(chemin)
    # L'extraction d'une page-image renvoie une balise d'image, donc un texte « non vide » : sans la nature,
    # ce PDF passerait pour extractible.
    assert resultat.nature_source.type == "scan"
    assert resultat.texte_extractible is False
    assert "2 page(s) sur 2" in resultat.avertissements[0]
