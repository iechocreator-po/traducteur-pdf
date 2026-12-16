"""Images de scènes (E16, #618) dans les exports HTML et PDF du document traduit (#621)."""

import io
import json
import re

import pymupdf
import pytest
from PIL import Image

from app.models.schemas import EtatJobIllustration, IllustrationChapitre, SceneIllustrable, StatutJob
from app.services import export_document, illustration_images, illustration_runner

TRADUIT = (
    "<!-- modèle : m | source : anglais → français -->\n\n"
    "<!-- === chapitre 0 : Un === -->\n\nTexte un.\n\n"
    "<!-- === chapitre 1 : Deux === -->\n\nTexte deux.\n"
)


@pytest.fixture
def traduction(tmp_path, monkeypatch):
    md = tmp_path / "Livre traduit_m.md"      # espace dans le nom : fréquent dans les vrais documents
    md.write_text(TRADUIT, encoding="utf-8")
    scene = SceneIllustrable(id="1-1", titre="Le <port>", lieu="l", personnages=[], action="a", ambiance="b",
                             description_visuelle="d")
    illustration_runner.sauvegarder_etat(EtatJobIllustration(
        job_id="j", chemin_sortie=str(md), modele_ollama="m", statut=StatutJob.TERMINE,
        chapitres=[IllustrationChapitre(index=1, titre="Deux", analyse=True, etape="termine", scenes=[scene])]))
    tampon = io.BytesIO()
    Image.new("RGB", (40, 30), (30, 30, 200)).save(tampon, "PNG")
    etat = illustration_runner.lire_statut_illustration(str(md))
    illustration_images.enregistrer_image(str(md), etat, "1-1", io.BytesIO(tampon.getvalue()).read)
    monkeypatch.setattr("app.config.feature_flags.charger_flags", lambda: {"illustration_recit": True})
    return md


def test_html_contient_l_image_de_la_scene_en_fin_de_chapitre(traduction):
    r = export_document.generer_html(str(traduction))
    assert r["illustrations"] == 1
    page = open(r["chemin"], encoding="utf-8").read()
    assert "<figcaption>Le &lt;port&gt;</figcaption>" in page and "<script>" not in page.split("<figcaption>")[1][:40]
    images = json.loads(re.search(r'<script type="application/json" id="images">(.*?)</script>', page, re.S).group(1))
    assert len(images) == 1 and next(iter(images.values())).startswith("data:image/png;base64,")
    chap1 = page.split('id="c1"')[1]
    assert chap1.index("Texte deux.") < chap1.index("<figcaption>")


def test_pdf_contient_l_image_de_la_scene(traduction):
    r = export_document.generer_pdf(str(traduction))
    assert r["illustrations"] == 1
    doc = pymupdf.open(r["chemin"])
    assert sum(len(p.get_images()) for p in doc) == 1
    assert "Le <port>" in "".join(p.get_text() for p in doc)


def test_flag_eteint_les_exports_restent_ce_qu_ils_etaient(traduction, monkeypatch):
    monkeypatch.setattr("app.config.feature_flags.charger_flags", lambda: {"illustration_recit": False})
    assert export_document.generer_html(str(traduction))["illustrations"] == 0
    assert export_document.generer_pdf(str(traduction))["illustrations"] == 0


def test_sans_image_ni_etat_rien_n_est_ajoute(traduction):
    illustration_images.retirer_image(str(traduction), "1-1")
    assert export_document.generer_html(str(traduction))["illustrations"] == 0
    import os

    os.remove(illustration_runner.chemin_etat(str(traduction)))
    assert export_document.generer_pdf(str(traduction))["illustrations"] == 0
