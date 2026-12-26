"""Export Word : le .docx doit être un XML bien formé, sans perte de structure ni image hors du dossier."""
import re
import zipfile
import xml.dom.minidom

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.services import export_document, export_word
from tests.test_export_document import traduction  # noqa: F401 — même document d'essai que PDF et HTML

client = TestClient(app)


def _lire(chemin):
    with zipfile.ZipFile(chemin) as z:
        for nom in z.namelist():
            if nom.endswith((".xml", ".rels")):
                xml.dom.minidom.parseString(z.read(nom))   # lève si mal formé
        return z.namelist(), z.read("word/document.xml").decode(), z.read("word/_rels/document.xml.rels").decode()


def test_docx_bien_forme_et_fidele(traduction):  # noqa: F811
    r = export_word.generer_docx(str(traduction), titre="Livre <test> & Cie")
    assert r["chemin"].endswith("Livre_traduit_m_mise_en_page.docx") and r["chapitres"] == 2
    noms, corps, relations = _lire(r["chemin"])
    assert r["illustrations"] == 2 and [n for n in noms if n.startswith("word/media/")]
    assert "Livre &lt;test&gt; &amp; Cie" in corps
    # le script du texte reste du texte ; le lien javascript n'est pas un lien
    assert "&lt;script&gt;" in corps and "javascript" not in relations
    assert 'Target="https://exemple.org"' in relations
    assert '<w:pStyle w:val="Heading1"/>' in corps and "<w:tbl>" in corps and "<w:b/>" in corps
    assert "Dernier paragraphe recherché." in corps and "Left in English." in corps


def test_docx_listes_et_caracteres_interdits(tmp_path):
    md = tmp_path / "L_traduit_m.md"
    md.write_text("<!-- === chapitre 1 : Un === -->\n\n1. a\n2. b\n\nentre\x0b\n\n1. c\n\n- puce\n\n> cité\n",
                  encoding="utf-8")
    _, corps, _ = _lire(export_word.generer_docx(str(md))["chemin"])
    assert '<w:numId w:val="2"/>' in corps and '<w:numId w:val="3"/>' in corps   # la seconde liste repart à 1
    assert '<w:numId w:val="1"/>' in corps and '<w:pStyle w:val="Quote"/>' in corps and "\x0b" not in corps


def test_docx_sans_texte(tmp_path):
    md = tmp_path / "V_traduit_m.md"
    md.write_text("<!-- === chapitre 1 : Vide === -->\n\n", encoding="utf-8")
    with pytest.raises(export_document.ExportImpossible):
        export_word.generer_docx(str(md))


def test_route_docx_et_telechargement(traduction, tmp_path):  # noqa: F811
    r = client.post("/api/reconstruction/docx", params={"chemin_sortie": str(traduction)})
    assert r.status_code == 200
    rep = client.get("/api/telecharger", params={"chemin": r.json()["chemin"]})
    assert rep.status_code == 200 and rep.content[:2] == b"PK"
    autre = tmp_path / "prive.docx"
    autre.write_bytes(b"PK")
    assert client.get("/api/telecharger", params={"chemin": str(autre)}).status_code == 422


def _un_chapitre(tmp_path, texte):
    md = tmp_path / "L_traduit_m.md"
    md.write_text(f"<!-- === chapitre 1 : Un === -->\n\n{texte}\n", encoding="utf-8")
    r = export_word.generer_docx(str(md))
    return r, _lire(r["chemin"])[1]


def test_docx_code_dans_un_lien(tmp_path):
    _, corps = _un_chapitre(tmp_path, "[`pip`](https://pip.pypa.io) et x<sup><sub>2</sub></sup>")
    for rpr in re.findall(r"<w:rPr>(.*?)</w:rPr>", corps):
        assert rpr.count("<w:rStyle") <= 1 and rpr.count("<w:vertAlign") <= 1
    assert '<w:rStyle w:val="Hyperlink"/><w:rFonts' in corps


def test_docx_balise_non_fermee(tmp_path):
    _, corps = _un_chapitre(tmp_path, "a <b>gras ouvert\n\nsuite\n\n- <sup>puce\n- fin")
    assert re.search(r'<w:r><w:t xml:space="preserve">suite', corps)
    assert re.search(r'<w:r><w:t xml:space="preserve">fin', corps)


def test_docx_image_webp(tmp_path):
    (tmp_path / "L_images").mkdir()
    Image.new("RGB", (30, 20)).save(tmp_path / "L_images" / "i.webp")
    r, corps = _un_chapitre(tmp_path, "![](L_images/i.webp)")
    assert r["illustrations"] == 1 and "illisible" not in corps
    assert "word/media/image1.png" in _lire(r["chemin"])[0]
