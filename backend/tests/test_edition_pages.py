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


def test_infos_donne_la_taille_de_chaque_page(tmp_path):
    chemin = str(tmp_path / "formats.pdf")
    doc = pymupdf.open()
    doc.new_page(width=200, height=300)
    doc.new_page(width=400, height=100)
    doc.save(chemin)
    doc.close()
    assert ep.infos(chemin)["tailles"] == [[200.0, 300.0], [400.0, 100.0]]


def test_image_de_page_a_la_largeur_demandee_et_bornee(tmp_path, monkeypatch):
    a = _pdf(tmp_path, "a", 1)
    client = TestClient(app)
    params = {"chemin_pdf": a, "page": 1, "largeur": 800}
    reponse = client.get("/api/edition-pdf/vignette", params=params)
    assert reponse.status_code == 200
    assert pymupdf.Pixmap(reponse.content).width == 800
    assert client.get("/api/edition-pdf/vignette", params={**params, "largeur": 5000}).status_code == 422
    monkeypatch.setattr(ep, "PIXELS_MAX", 10_000)
    image = pymupdf.Pixmap(ep.vignette(a, 1, 2400))
    assert image.width * image.height <= 10_500


def test_les_rotations_suivent_l_ordre_demande_et_s_ajoutent(tmp_path):
    a = _pdf(tmp_path, "a", 3)
    r = ep.composer([(a, 3), (a, 1), (a, 2)], rotations=[90, 0, 270])
    with pymupdf.open(r["chemin"]) as doc:
        assert [p.rotation for p in doc] == [90, 0, 270]
    encore = ep.composer([(r["chemin"], 3)], rotations=[180])
    with pymupdf.open(encore["chemin"]) as doc:
        assert doc[0].rotation == 90


@pytest.mark.parametrize("rotations", [[45], [90, 90]])
def test_rotation_invalide_refusee_sans_rien_ecrire(tmp_path, rotations):
    a = _pdf(tmp_path, "a", 1)
    with pytest.raises(ep.EditionInvalide):
        ep.composer([(a, 1)], rotations=rotations)
    assert [p.name for p in tmp_path.iterdir()] == ["a.pdf"]


def test_mot_de_passe_protege_la_sortie_seulement(tmp_path):
    a = _pdf(tmp_path, "a", 2)
    r = ep.composer([(a, 1), (a, 2)], mot_de_passe="secret é")
    assert r["protege"] is True
    with pymupdf.open(r["chemin"]) as doc:
        assert doc.needs_pass
        assert not doc.authenticate("faux")
        assert doc.authenticate("secret é")
        assert doc[0].get_text().strip() == "a-1"
    with pymupdf.open(a) as doc:
        assert not doc.needs_pass
    with pytest.raises(ep.EditionInvalide, match="mot de passe"):
        ep.infos(r["chemin"])


def test_mot_de_passe_trop_long_en_octets(tmp_path):
    with pytest.raises(ep.EditionInvalide, match="trop long"):
        ep.composer([(_pdf(tmp_path, "a", 1), 1)], mot_de_passe="é" * 64)


def test_metadonnees_ecrites_et_relues(tmp_path):
    a = _pdf(tmp_path, "a", 1)
    meta = {"titre": "Bail", "auteur": "Moi", "sujet": "", "mots_cles": "un, deux"}
    r = ep.composer([(a, 1)], metadonnees=meta)
    assert ep.infos(r["chemin"])["metadonnees"] == meta
    sans = ep.composer([(r["chemin"], 1)])
    assert set(ep.infos(sans["chemin"])["metadonnees"].values()) == {""}


def test_compresser_reduit_une_grande_image(tmp_path):
    import os
    chemin = str(tmp_path / "photo.pdf")
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=300)
    bruit = pymupdf.Pixmap(pymupdf.csRGB, 1600, 1600, os.urandom(1600 * 1600 * 3), False)
    page.insert_image(page.rect, pixmap=bruit)
    doc.save(chemin)
    doc.close()
    normal = ep.composer([(chemin, 1)], "normal")
    petit = ep.composer([(chemin, 1)], "petit", compresser=True)
    assert petit["compression"] == "appliquee"
    assert petit["taille_octets"] < normal["taille_octets"] / 2
    assert petit["taille_octets"] == os.path.getsize(petit["chemin"])


def test_compression_sans_effet_est_dite(tmp_path, monkeypatch):
    a = _pdf(tmp_path, "a", 1)
    monkeypatch.setattr(ep, "_octets", lambda sortie, chiffrement, **options: sortie.tobytes())
    r = ep.composer([(a, 1)], compresser=True)
    assert r["compression"] == "sans_effet"


def test_la_route_transmet_les_options(tmp_path):
    a = _pdf(tmp_path, "a", 2)
    client = TestClient(app)
    r = client.post("/api/edition-pdf", json={
        "pages": [{"chemin": a, "page": 2, "rotation": 90}], "nom": "route", "compresser": True,
        "mot_de_passe": "abc", "metadonnees": {"titre": "T"}})
    assert r.status_code == 200, r.text
    assert r.json()["protege"] is True and r.json()["compression"] in ("appliquee", "sans_effet")
    with pymupdf.open(r.json()["chemin"]) as doc:
        assert doc.authenticate("abc")
        assert doc[0].rotation == 90 and doc.metadata["title"] == "T"
    assert client.post("/api/edition-pdf", json={"pages": [{"chemin": a, "page": 1, "rotation": 45}]}).status_code == 422
