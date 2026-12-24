"""Édition des pages d'un PDF. PDF synthétiques : chaque page porte son nom, pour suivre où elle arrive."""

import hashlib

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import edition_pages as ep


def _pdf(dossier, nom, nb_pages, toc=None) -> str:
    chemin = str(dossier / f"{nom}.pdf")
    doc = pymupdf.open()
    for n in range(1, nb_pages + 1):
        doc.new_page().insert_text((72, 72), f"{nom}-{n}")
    if toc:
        doc.set_toc(toc)
    doc.save(chemin)
    doc.close()
    return chemin


def _textes(chemin) -> list[str]:
    with pymupdf.open(chemin) as doc:
        return [p.get_text().strip() for p in doc]


def _empreinte(chemin) -> str:
    with open(chemin, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def test_fusionner_retirer_et_inserer_sans_toucher_aux_sources(tmp_path):
    a, b = _pdf(tmp_path, "a", 3), _pdf(tmp_path, "b", 2)
    avant = _empreinte(a), _empreinte(b)
    r = ep.composer([(a, 1), (b, 2), (a, 3)])
    assert r["nom"] == "a_modifie.pdf" and r["nb_pages"] == 3
    assert _textes(r["chemin"]) == ["a-1", "b-2", "a-3"]
    assert (_empreinte(a), _empreinte(b)) == avant


def test_ne_remplace_jamais_un_fichier(tmp_path):
    a = _pdf(tmp_path, "a", 2)
    premier = ep.composer([(a, 1)], "a")
    second = ep.composer([(a, 2)], "a")
    assert (premier["nom"], second["nom"]) == ("a_2.pdf", "a_3.pdf")
    assert _textes(a) == ["a-1", "a-2"]


def test_un_nom_ne_sort_pas_du_dossier(tmp_path):
    a = _pdf(tmp_path, "a", 1)
    r = ep.composer([(a, 1)], "../../evasion.pdf")
    assert r["chemin"] == str(tmp_path / "evasion.pdf")


def test_les_signets_suivent_les_pages_gardees(tmp_path):
    a = _pdf(tmp_path, "a", 3, toc=[[1, "Un", 1], [2, "Un bis", 2], [1, "Trois", 3]])
    b = _pdf(tmp_path, "b", 1, toc=[[1, "Annexe", 1]])
    r = ep.composer([(a, 2), (a, 3), (b, 1)])
    with pymupdf.open(r["chemin"]) as doc:
        assert doc.get_toc() == [[1, "Un bis", 1], [1, "Trois", 2], [1, "Annexe", 3]]


@pytest.mark.parametrize("pages", [[], [("A", 9)], [("A", 0)]])
def test_refus_sans_rien_ecrire(tmp_path, pages):
    a = _pdf(tmp_path, "a", 2)
    with pytest.raises(ep.EditionInvalide):
        ep.composer([(a, n) for _, n in pages])
    assert [p.name for p in tmp_path.iterdir()] == ["a.pdf"]


def test_routes(tmp_path):
    client = TestClient(app)
    a = _pdf(tmp_path, "a", 2)
    assert client.get("/api/edition-pdf/info", params={"chemin_pdf": a}).json()["nb_pages"] == 2
    image = client.get("/api/edition-pdf/vignette", params={"chemin_pdf": a, "page": 2})
    assert image.headers["content-type"] == "image/png"
    assert client.get("/api/edition-pdf/vignette", params={"chemin_pdf": a, "page": 3}).status_code == 422
    r = client.post("/api/edition-pdf", json={"pages": [{"chemin": a, "page": 2}], "nom": "court"})
    assert r.status_code == 200 and _textes(r.json()["chemin"]) == ["a-2"]
    assert client.post("/api/edition-pdf", json={"pages": [{"chemin": str(tmp_path / "x.pdf"), "page": 1}]}).status_code == 404
