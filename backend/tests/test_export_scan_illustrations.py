"""Images de scènes (E16) dans les exports d'un SCAN (reconstruction.py) : annexe « Illustrations générées »."""

import io

import pymupdf
import pytest
from PIL import Image

from app.models.schemas import EtatJobIllustration, IllustrationChapitre, SceneIllustrable, StatutJob
from app.services import illustration_images, illustration_runner, reconstruction
from tests.test_reconstruction_signature import scan_traduit  # noqa: F401 — fixture partagée


@pytest.fixture
def avec_image(scan_traduit, monkeypatch):  # noqa: F811
    sc = SceneIllustrable(id="1-1", titre="La <mer>", lieu="l", personnages=[], action="a", ambiance="b",
                          description_visuelle="d")
    illustration_runner.sauvegarder_etat(EtatJobIllustration(
        job_id="j", chemin_sortie=scan_traduit, modele_ollama="m", statut=StatutJob.TERMINE,
        chapitres=[IllustrationChapitre(index=1, titre="2 La Mer", analyse=True, etape="termine", scenes=[sc])]))
    t = io.BytesIO()
    Image.new("RGB", (60, 40), (20, 80, 200)).save(t, "PNG")
    etat = illustration_runner.lire_statut_illustration(scan_traduit)
    illustration_images.enregistrer_image(scan_traduit, etat, "1-1", io.BytesIO(t.getvalue()).read)
    monkeypatch.setattr("app.config.feature_flags.charger_flags", lambda: {"illustration_recit": True})
    return scan_traduit


def test_pdf_du_scan_ajoute_une_page_d_annexe_par_image(avec_image):
    r = reconstruction.generer_pdf(avec_image)
    assert r["pages"] == 2 and r["illustrations"] == 2          # l'illustration du scan + l'image de la scène
    doc = pymupdf.open(r["chemin"])
    try:
        assert doc.page_count == 3
        assert "Illustration — 2 La Mer · La <mer>" in doc[2].get_text()
        assert len(doc[2].get_images()) == 1
    finally:
        doc.close()


def test_html_du_scan_ajoute_l_annexe_groupee_par_chapitre(avec_image):
    r = reconstruction.generer_html(avec_image)
    page = open(r["chemin"], encoding="utf-8").read()
    assert r["illustrations"] == 2
    annexe = page.split('id="illustrations-generees"')[1]
    assert "<h2>2 La Mer</h2>" in annexe and "<figcaption>La &lt;mer&gt;</figcaption>" in annexe
    assert 'href="#illustrations-generees"' in page


def test_flag_eteint_ou_sans_image_les_exports_du_scan_ne_changent_pas(avec_image, monkeypatch):
    monkeypatch.setattr("app.config.feature_flags.charger_flags", lambda: {"illustration_recit": False})
    assert reconstruction.generer_html(avec_image)["illustrations"] == 1
    assert reconstruction.generer_pdf(avec_image)["illustrations"] == 1
    monkeypatch.setattr("app.config.feature_flags.charger_flags", lambda: {"illustration_recit": True})
    illustration_images.retirer_image(avec_image, "1-1")
    assert reconstruction.generer_pdf(avec_image)["illustrations"] == 1
