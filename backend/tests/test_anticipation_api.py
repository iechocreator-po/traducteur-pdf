"""Routes de l'onglet Anticipation : lecture seule, pages sous docs/ seulement, aucune route de vote."""

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import anticipation

client = TestClient(app)


@pytest.fixture
def cartes_temporaires(tmp_path, monkeypatch):
    """Un faux frontend : une page avec feuille de style, une carte sans page, une page qui vise ailleurs."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "css").mkdir()
    (tmp_path / "anticipation").mkdir()
    (tmp_path / "css" / "t.css").write_text("body{color:red}", encoding="utf-8")
    (tmp_path / "secret.html").write_text("<html>secret</html>", encoding="utf-8")
    (tmp_path / "docs" / "rapport.html").write_text(
        '<html><head><link rel="stylesheet" href="../css/t.css"><link rel="stylesheet" href="../../hors.css"></head></html>',
        encoding="utf-8",
    )
    cartes = {"cards": [
        {"id": "rapport", "titre": "R", "statut": "planifiee", "date": "2026-12-01", "page": "docs/rapport.html",
         "libelleBouton": "Ouvrir le rapport"},
        {"id": "idee", "titre": "I", "statut": "idee", "date": "2026-12-14"},
        {"id": "evade", "titre": "E", "statut": "maquette", "date": "2026-12-01", "page": "docs/../secret.html"},
        {"id": "absente", "titre": "A", "statut": "maquette", "date": "2026-12-01", "page": "docs/absente.html"},
    ]}
    (tmp_path / "anticipation" / "cards.json").write_text(json.dumps(cartes), encoding="utf-8")
    monkeypatch.setattr(anticipation, "FRONTEND", tmp_path)
    monkeypatch.setattr(anticipation, "FICHIER_CARTES", tmp_path / "anticipation" / "cards.json")
    monkeypatch.setattr(anticipation, "DOSSIER_DOCS", tmp_path / "docs")


def test_etat_en_lecture_seule_sans_nombre_de_votes(cartes_temporaires):
    corps = client.get("/api/anticipation").json()
    assert corps["readOnly"] is True
    assert corps["maxVotes"] is None and corps["remaining"] is None
    par_id = {c["id"]: c for c in corps["cards"]}
    assert all(c["votes"] is None and c["voted"] is False for c in par_id.values()), "jamais un 0 inventé"
    assert par_id["rapport"]["hasMaquette"] is True and par_id["rapport"]["libelleBouton"] == "Ouvrir le rapport"
    assert par_id["idee"]["hasMaquette"] is False
    assert par_id["evade"]["hasMaquette"] is False, "un chemin avec « .. » n'est pas une page"
    assert "page" not in par_id["rapport"], "le chemin de la page ne sort pas"


def test_page_sert_son_html_avec_css_integre_et_bac_a_sable(cartes_temporaires):
    rep = client.get("/api/anticipation/rapport/maquette")
    assert rep.status_code == 200
    assert rep.headers["content-type"].startswith("text/html")
    assert "<style>body{color:red}</style>" in rep.text
    assert 'href="../../hors.css"' in rep.text, "une feuille hors du frontend reste un lien, jamais lue"
    csp = rep.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts") and "default-src 'none'" in csp
    assert "allow-same-origin" not in csp
    assert rep.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("id_carte", ["idee", "evade", "absente", "inconnue", "..%2Fsecret"])
def test_seule_une_page_nommee_par_une_carte_sort(cartes_temporaires, id_carte):
    assert client.get(f"/api/anticipation/{id_carte}/maquette").status_code == 404


def test_pas_de_vote_ni_de_proposition():
    assert client.put("/api/anticipation/audit-code/vote", json={"on": True}).status_code in (404, 405)
    assert client.post("/api/anticipation/proposals", json={}).status_code in (404, 405)


def test_fichier_de_cartes_illisible_donne_une_liste_vide(tmp_path, monkeypatch):
    monkeypatch.setattr(anticipation, "FICHIER_CARTES", tmp_path / "absent.json")
    assert client.get("/api/anticipation").json()["cards"] == []


def test_les_vraies_cartes_ont_leur_page():
    """Chaque carte à page du vrai cards.json sort par l'API (rien de cassé par le branchement)."""
    for c in anticipation.lire_cartes():
        if "page" in c:
            rep = client.get(f"/api/anticipation/{c['id']}/maquette")
            assert rep.status_code == 200, c["id"]
