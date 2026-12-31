"""Un PDF remplacé au même endroit ne doit pas être servi par la conversion de l'ancien."""
import os

import pytest

from app.services import pdf_extractor as P


@pytest.fixture
def extraction(monkeypatch):
    """Extraction factice : le texte « extrait » est le contenu du fichier, et chaque appel est compté."""
    appels = []

    def extraire(chemin, extracteur):
        appels.append(chemin)
        with open(chemin, encoding="utf-8") as f:
            return f.read()

    monkeypatch.setattr(P, "extraire_texte", extraire)
    monkeypatch.setattr(P, "extraire_urls", lambda chemin: [])
    return appels


def _pdf(tmp_path, texte, date=None):
    chemin = tmp_path / "livre.pdf"
    chemin.write_text(texte, encoding="utf-8")
    if date:
        os.utime(chemin, (date, date))
    return str(chemin)


def test_pdf_remplace_meme_avec_une_date_plus_ancienne(tmp_path, extraction):
    pdf = _pdf(tmp_path, "ancien texte")
    converti, _ = P.convertir_et_sauvegarder(pdf, "pymupdf4llm")
    _pdf(tmp_path, "nouveau texte", date=1_000_000)  # une copie dans le Finder garde la date d'origine

    assert "nouveau texte" in P._lire_source(pdf, "pymupdf4llm")
    with open(converti, encoding="utf-8") as f:
        assert "nouveau texte" in f.read()


def test_pdf_inchange_le_converti_est_repris(tmp_path, extraction):
    pdf = _pdf(tmp_path, "texte")
    P.convertir_et_sauvegarder(pdf, "pymupdf4llm")
    os.utime(pdf)  # seule la date change

    assert "texte" in P._lire_source(pdf, "pymupdf4llm")
    assert len(extraction) == 1


def test_ancien_converti_sans_empreinte_repris_puis_marque(tmp_path, extraction):
    pdf = _pdf(tmp_path, "texte du PDF", date=1_000_000)
    converti = tmp_path / "livre_converti_py.md"
    converti.write_text("<!-- extracteur : pymupdf4llm -->\n\nconverti retouché", encoding="utf-8")

    assert "converti retouché" in P._lire_source(pdf, "pymupdf4llm")
    assert not extraction

    _pdf(tmp_path, "autre livre", date=1_000_000)
    assert "autre livre" in P._lire_source(pdf, "pymupdf4llm")


def test_ancien_converti_plus_vieux_que_le_pdf_est_refait(tmp_path, extraction):
    converti = tmp_path / "livre_converti_py.md"
    converti.write_text("<!-- extracteur : pymupdf4llm -->\n\nvieux", encoding="utf-8")
    os.utime(converti, (1_000_000, 1_000_000))
    pdf = _pdf(tmp_path, "neuf")

    assert "neuf" in P._lire_source(pdf, "pymupdf4llm")


def test_pdf_disparu_le_converti_reste_lisible(tmp_path, extraction):
    pdf = _pdf(tmp_path, "texte")
    P.convertir_et_sauvegarder(pdf, "pymupdf4llm")
    os.remove(pdf)

    assert "texte" in P._lire_source(pdf, "pymupdf4llm")


def test_glossaire_ignore_un_converti_perime(tmp_path, extraction, monkeypatch):
    from app.services import glossaire_suggestion as G

    pdf = _pdf(tmp_path, "ancien")
    P.convertir_et_sauvegarder(pdf, "pymupdf4llm")
    _pdf(tmp_path, "autre")
    monkeypatch.setattr(G, "_pages", lambda chemin, date: ((None, "x" * G.TEXTE_MIN),) if chemin.endswith(".md") else ())

    with pytest.raises(G.TexteIndisponible):
        G.pages_du_document(pdf)


def test_un_import_reimporte_garde_son_converti_retouche(tmp_path, extraction):
    import hashlib
    dossier = tmp_path / hashlib.sha256(b"contenu").hexdigest()[:16]
    dossier.mkdir()
    converti = dossier / "livre_converti_py.md"
    converti.write_text("<!-- extracteur : pymupdf4llm -->\n\nretouche", encoding="utf-8")
    os.utime(converti, (1_000_000, 1_000_000))
    pdf = dossier / "livre.pdf"
    pdf.write_bytes(b"contenu")  # date neuve, contenu de toujours

    assert "retouche" in P._lire_source(str(pdf), "pymupdf4llm")
    assert not extraction


def test_un_converti_refait_est_d_abord_mis_de_cote(tmp_path, extraction):
    pdf = _pdf(tmp_path, "ancien")
    converti, _ = P.convertir_et_sauvegarder(pdf, "pymupdf4llm")
    with open(converti, "a", encoding="utf-8") as f:
        f.write("\nretouche")
    for version in ("autre", "encore un autre"):
        _pdf(tmp_path, version)
        P._lire_source(pdf, "pymupdf4llm")

    with open(f"{converti}.ancien", encoding="utf-8") as f:
        assert "retouche" in f.read()
    assert os.path.isfile(f"{converti}.ancien-2")


def test_un_pdf_illisible_ne_multiplie_pas_les_doubles(tmp_path, extraction, monkeypatch):
    pdf = _pdf(tmp_path, "ancien")
    converti, _ = P.convertir_et_sauvegarder(pdf, "pymupdf4llm")
    _pdf(tmp_path, "autre")

    def illisible(*a, **k):
        raise RuntimeError("PDF illisible")

    monkeypatch.setattr(P, "convertir_et_sauvegarder", illisible)
    for _ in range(3):
        with pytest.raises(RuntimeError):
            P._lire_source(pdf, "pymupdf4llm")

    assert os.path.isfile(f"{converti}.ancien")
    assert not os.path.exists(f"{converti}.ancien-2")
