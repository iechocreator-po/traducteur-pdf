"""Le glossaire général s'édite avec les mêmes routes que les autres, sans changer son format de fichier."""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import glossaire


@pytest.fixture(autouse=True)
def general_isole(tmp_path, monkeypatch):
    monkeypatch.setattr(glossaire, "_FICHIER_GLOSSAIRE", str(tmp_path / "glossaire.json"))
    glossaire.sauvegarder_termes(["Oreanwalkers", "Labyrinth tile => tuile Labyrinthe", "x" * 150])


def test_le_general_se_lit_s_edite_et_reste_une_liste_de_chaines():
    client = TestClient(app)
    lu = client.get("/api/glossaire-document", params={"chemin_source": "general"}).json()
    assert [(t["source"], t["cible"], t["statut"]) for t in lu["termes"][:2]] == [
        ("Oreanwalkers", None, "accepte"), ("Labyrinth tile", "tuile Labyrinthe", "accepte")]
    assert lu["herites"] == []

    corps = {"chemin_source": "general"}
    assert client.post("/api/glossaire-document/import", json={**corps, "contenu": "Troubleshooter => Dépanneur"}).status_code == 200
    assert client.patch("/api/glossaire-document/termes", json={**corps, "source": "Oreanwalkers", "cible": "Marcheurs"}).status_code == 200
    assert client.delete("/api/glossaire-document/termes", params={**corps, "source": "Labyrinth tile"}).status_code == 200
    # L'entrée trop longue, écrite avant les limites, n'est pas perdue en route.
    assert glossaire.charger_termes() == ["Oreanwalkers => Marcheurs", "x" * 150, "Troubleshooter => Dépanneur"]


def test_le_general_n_a_pas_de_texte_a_lire():
    r = TestClient(app).get("/api/glossaire-document/occurrences", params={"chemin_source": "general", "terme": "x"})
    assert r.status_code in (404, 422)
