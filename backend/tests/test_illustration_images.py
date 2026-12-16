"""Images générées rattachées aux scènes (épopée E16, #618)."""

import io
import os

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.models.schemas import EtatJobIllustration, IllustrationChapitre, SceneIllustrable, StatutJob
from app.services import illustration_images as im
from app.services import illustration_runner

client = TestClient(app)


def _octets(fmt="PNG", taille=(8, 6)):
    tampon = io.BytesIO()
    Image.new("RGB", taille, (200, 30, 30)).save(tampon, fmt)
    return tampon.getvalue()


def _etat(chemin):
    sc = SceneIllustrable(id="0-1", titre="t", lieu="l", personnages=[], action="a", ambiance="b", description_visuelle="d")
    return EtatJobIllustration(job_id="j", chemin_sortie=chemin, modele_ollama="m", statut=StatutJob.TERMINE,
                               chapitres=[IllustrationChapitre(index=0, titre="A", analyse=True, etape="termine", scenes=[sc])])


@pytest.fixture
def doc(tmp_path, monkeypatch):
    from app.api import routes

    sortie = tmp_path / "livre.md"
    sortie.write_text("# x\n", encoding="utf-8")
    illustration_runner.sauvegarder_etat(_etat(str(sortie)))
    monkeypatch.setattr(routes, "charger_flags", lambda: {"illustration_recit": True})
    return str(sortie)


def _envoyer(doc, octets, scene="0-1", nom="x.png", **kw):
    return client.post("/api/illustration/image", data={"chemin_md": doc, "scene": scene},
                       files={"fichier": (nom, octets, "application/octet-stream")}, **kw)


@pytest.mark.parametrize("fmt,ext", [("PNG", "png"), ("JPEG", "jpg"), ("WEBP", "webp")])
def test_le_type_vient_du_contenu_pas_du_nom(doc, fmt, ext):
    rep = _envoyer(doc, _octets(fmt), nom="trompeur.txt")
    assert rep.status_code == 200 and rep.json()["type"] == ext
    assert os.path.isfile(im.chemin_image(doc, "0-1", ext))


@pytest.mark.parametrize("octets,msg", [
    (b"", "vide"), (b"MZ\x90\x00 pas une image", "PNG, JPEG et WebP"),
    (b"\x89PNG\r\n\x1a\n" + b"corrompu", "illisible"), (b"%PDF-1.4 x", "PNG, JPEG et WebP"),
])
def test_un_contenu_invalide_est_refuse_et_rien_n_est_ecrit(doc, octets, msg):
    rep = _envoyer(doc, octets)
    assert rep.status_code == 422 and msg in rep.json()["detail"]
    assert im.trouver_image(doc, "0-1") is None


def test_une_scene_inconnue_est_refusee(doc):
    assert _envoyer(doc, _octets(), scene="9-9").status_code == 422


@pytest.mark.parametrize("scene", ["../../x", "0-1/../a", "a-b", "0-1.png", ""])
def test_un_identifiant_de_scene_piege_ne_sort_jamais_du_dossier(doc, scene):
    assert _envoyer(doc, _octets(), scene=scene).status_code == 422
    assert client.get("/api/illustration/image", params={"chemin_md": doc, "scene": scene}).status_code == 404


def test_une_image_trop_grosse_est_refusee(doc, monkeypatch):
    monkeypatch.setattr(im, "TAILLE_MAX_IMAGE_OCTETS", 100)
    rep = _envoyer(doc, _octets(taille=(200, 200)))
    assert rep.status_code == 422 and "trop volumineuse" in rep.json()["detail"]


def test_remplacer_change_de_format_sans_laisser_l_ancienne(doc):
    _envoyer(doc, _octets("PNG"))
    _envoyer(doc, _octets("JPEG"))
    assert [e for e in im.EXTENSIONS if os.path.isfile(im.chemin_image(doc, "0-1", e))] == ["jpg"]


def test_un_remplacement_refuse_garde_l_ancienne_image(doc):
    _envoyer(doc, _octets("PNG"))
    assert _envoyer(doc, b"pas une image").status_code == 422
    assert os.path.isfile(im.chemin_image(doc, "0-1", "png"))


def test_lister_lire_et_retirer(doc):
    assert client.get("/api/illustration/images", params={"chemin_md": doc}).json() == {"images": {}}
    _envoyer(doc, _octets("PNG"))
    liste = client.get("/api/illustration/images", params={"chemin_md": doc}).json()["images"]
    assert list(liste) == ["0-1"] and liste["0-1"]["taille_octets"] > 0
    lu = client.get("/api/illustration/image", params={"chemin_md": doc, "scene": "0-1"})
    assert lu.status_code == 200 and lu.headers["content-type"] == "image/png" and lu.content.startswith(b"\x89PNG")
    assert client.delete("/api/illustration/image", params={"chemin_md": doc, "scene": "0-1"}).status_code == 200
    assert client.delete("/api/illustration/image", params={"chemin_md": doc, "scene": "0-1"}).status_code == 404
    assert client.get("/api/illustration/image", params={"chemin_md": doc, "scene": "0-1"}).status_code == 404


def test_origine_etrangere_refusee_et_flag_eteint_ferme_tout(doc, monkeypatch):
    assert _envoyer(doc, _octets(), headers={"Origin": "https://evil.example"}).status_code == 403
    from app.api import routes

    monkeypatch.setattr(routes, "charger_flags", lambda: {"illustration_recit": False})
    assert _envoyer(doc, _octets()).status_code == 403
    assert client.get("/api/illustration/images", params={"chemin_md": doc}).status_code == 403
