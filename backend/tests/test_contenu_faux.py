"""
Résultats faux sans avertissement : constats 7, 8, 10, 11 et 15 de l'audit du 29/12/2026.
"""

import zipfile
from types import SimpleNamespace

import pymupdf
import pytest

from app.services import calque, export_document, export_word, glossaire_document as gd, illustration_images
from app.models.schemas import SceneIllustrable
from app.services import illustration_moteurs, illustration_runner, study_runner


def test_les_images_d_un_chapitre_refait_sont_mises_de_cote(tmp_path):
    sortie = str(tmp_path / "doc (1)_traduit_x.md")
    for nom in ("illu_1-1.png", "illu_1-12.jpg", "illu_11-1.png"):
        (tmp_path / f"doc (1)_traduit_x.{nom}").write_bytes(b"x")
    assert illustration_images.mettre_de_cote(sortie, 1) == 2
    assert illustration_images.trouver_image(sortie, "1-1") is None
    assert illustration_images.trouver_image(sortie, "11-1")
    assert len(list(tmp_path.glob("*.ancienne-*"))) == 2


def _glossaire(tmp_path, nom, langue):
    source = str(tmp_path / nom)
    (tmp_path / nom).write_bytes(b"%PDF")
    gd.ajouter(source, "ability", "habileté", "anglais", langue)
    gd.ajouter(source, "Toledo", None, "anglais", langue)
    return source


def test_un_glossaire_d_une_autre_langue_n_impose_pas_ses_traductions(tmp_path):
    origine = _glossaire(tmp_path, "a.pdf", "français")
    neuf = str(tmp_path / "b.pdf")
    entrees = [t for t in gd.charger(origine)["termes"]]
    adaptees, videes, langue = gd.adapter_a_la_langue(f"document:{origine}", entrees, neuf, "espagnol", "ajouter")
    assert videes == 1 and langue == "espagnol"
    gd.importer(neuf, adaptees, "ajouter", "anglais", "espagnol")
    termes = {t["source"]: t for t in gd.charger(neuf)["termes"]}
    assert termes["ability"]["cible"] is None and termes["ability"]["statut"] == "a_valider"
    assert termes["Toledo"]["statut"] == "accepte"
    assert gd.adapter_a_la_langue(f"document:{origine}", entrees, str(tmp_path / "c.pdf"), "français", "ajouter")[1] == 0
    # Déjà présents : rien à annoncer.
    assert gd.adapter_a_la_langue(f"document:{origine}", entrees, neuf, "espagnol", "ajouter")[1] == 0
    # Glossaire sans langue dans la demande (glossaire nommé) : il prend celle de l'origine, puis la défend.
    nomme = str(tmp_path / "nomme.pdf")
    assert gd.adapter_a_la_langue(f"document:{origine}", entrees, nomme, None, "ajouter")[2] == "français"
    assert gd.adapter_a_la_langue(f"document:{origine}", entrees, neuf, None, "remplacer")[1:] == (1, "espagnol")


def test_un_texte_vertical_est_repose_dans_son_sens():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((300, 600), "Vertical heading", rotate=90, fontsize=12)
    unites = calque.extraire_unites(page)
    assert [u.angle for u in unites] == [-90.0]
    unites[0].traduit = "Titre vertical"
    calque.appliquer(page, unites)
    lignes = [ln for b in page.get_text("dict")["blocks"] for ln in b["lines"]]
    assert lignes and all([round(x) for x in ln["dir"]] == [0, -1] for ln in lignes)
    assert "Titre" in page.get_text() and all(ln["bbox"][0] > 250 for ln in lignes)


def test_les_listes_gardent_les_numeros_de_la_source(tmp_path):
    html, _ = export_document.markdown_en_html("1984. Ce fut\n\n5. cinq\n6. six\n9. neuf", lambda r: None, "c0")
    assert '<ol start="1984">' in html and '<ol start="5">' in html and '<ol start="9">' in html
    auto, _ = export_document.markdown_en_html("1. a\n1. b\n1. c", lambda r: None, "c0")
    assert auto.count("<ol") == 1 and auto.count("<li>") == 3
    traduit = tmp_path / "doc_traduit_x.md"
    traduit.write_text("# Chapitre\n\n1984. Ce fut une année.\n", encoding="utf-8")
    with pymupdf.open(export_document.generer_pdf(str(traduit))["chemin"]) as d:
        assert "1984." in "".join(p.get_text() for p in d)
    with zipfile.ZipFile(export_word.generer_docx(str(traduit))["chemin"]) as z:
        assert '<w:startOverride w:val="1984"/>' in z.read("word/numbering.xml").decode()


def test_les_notes_condensees_tiennent_dans_la_fenetre(monkeypatch):
    monkeypatch.setattr(study_runner, "condenser_texte", lambda texte, *a: "n" * 3000)
    monkeypatch.setattr(study_runner, "_sauvegarder_etat", lambda e: None)
    monkeypatch.setattr(study_runner, "_journaliser", lambda e, m: None)
    monkeypatch.setattr(study_runner, "_verifier_interruption", lambda e: None)

    class Objet:
        index, job_id, modele_ollama, langue_fiche = 0, "j", "m", "français"

    notes = study_runner._texte_pour_generation(Objet(), "Un paragraphe.\n\n" * 8000, Objet())
    assert len(notes) <= study_runner.ETUDE_CONTEXTE_MAX


def test_une_image_generee_apres_un_refaire_est_ecartee(monkeypatch):
    scene = SceneIllustrable(id="1-1", titre="Ancienne", description_visuelle="x")
    monkeypatch.setattr(illustration_runner, "lire_statut_illustration", lambda c: SimpleNamespace(
        chapitres=[SimpleNamespace(scenes=[scene.model_copy(update={"titre": "Nouvelle"})])]))
    with pytest.raises(illustration_moteurs.GenerationEchouee):
        illustration_moteurs.exiger_scene_inchangee("x.md", scene)


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_une_page_pivotee_garde_un_titre_de_bonne_taille(rotation):
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=600)
    page.set_rotation(rotation)
    page.insert_text(pymupdf.Point(100, 100) * page.derotation_matrix, "Short title here", fontsize=12, rotate=rotation)
    unites = calque.extraire_unites(page)
    unites[0].traduit = "Un titre un peu plus long ici"
    assert calque.appliquer(page, unites)[0].taille >= 11
