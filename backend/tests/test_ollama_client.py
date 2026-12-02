"""
Point unique d'envoi à Ollama (ollama_client) : réflexion coupée, modèles cloud seulement avec consentement.
"""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import ollama_client
from app.services.ollama_client import ModeleCloudNonAutorise

client = TestClient(app)


def _tags(monkeypatch, modeles):
    """Ce que /api/tags déclarerait, sans requête réelle."""
    monkeypatch.setitem(ollama_client._cache, "modeles", modeles)


def _reponse_ok():
    r = MagicMock()
    r.json.return_value = {"response": "Le chat dort.", "done": True}
    return r


# ── Réflexion ───────────────────────────────────────────────────────────────────

@patch("app.services.ollama_client.requests.post")
def test_poster_coupe_toujours_la_reflexion(mock_post):
    ollama_client.poster({"model": "gemma4:12b", "prompt": "x"}, 10)
    assert mock_post.call_args.kwargs["json"]["think"] is False


@patch("app.services.ollama_client.requests.post")
def test_poster_ecrase_une_reflexion_demandee_et_ne_modifie_pas_la_requete_de_l_appelant(mock_post):
    payload = {"model": "gemma4:12b", "prompt": "x", "think": True}
    ollama_client.poster(payload, 10)
    assert mock_post.call_args.kwargs["json"]["think"] is False
    assert payload["think"] is True


@patch("app.services.translator.requests.post")
def test_traduction_reelle_passe_par_poster_sans_reflexion(mock_post):
    from app.services.translator import traduire_texte

    mock_post.return_value = _reponse_ok()
    traduire_texte("The cat sleeps.", modele="gemma4:12b", langue_source="anglais", langue_cible="francais")
    envoye = mock_post.call_args.kwargs["json"]
    assert envoye["model"] == "gemma4:12b" and envoye["think"] is False


# ── Reconnaître un modèle cloud ─────────────────────────────────────────────────

@pytest.mark.parametrize("nom", ["glm-5.3-flash:cloud", "kimi-k3.1-pro:cloud", "gpt-oss:120b-cloud"])
def test_nom_cloud_reconnu(nom):
    assert ollama_client.est_modele_cloud(nom)


@pytest.mark.parametrize("nom", ["gemma4:12b", "qwen2.5:latest", "llama3.1", "qwen3.8:27b"])
def test_modele_local_pas_cloud(nom):
    assert not ollama_client.est_modele_cloud(nom)


def test_modele_distant_reconnu_par_ollama_meme_sans_cloud_dans_le_nom(monkeypatch):
    _tags(monkeypatch, [{"name": "mon-modele:latest", "remote_host": "https://ollama.com:443"}])
    assert ollama_client.est_modele_cloud("mon-modele")


# ── Consentement ────────────────────────────────────────────────────────────────

def test_sans_fichier_le_cloud_est_refuse():
    assert ollama_client.lire_consentement() == {"autorise": False, "date": None}


def test_fichier_illisible_vaut_refus():
    with open(ollama_client._FICHIER_CONSENTEMENT, "w") as f:
        f.write('{"autorise": "true"')   # tronqué, et une chaîne n'est pas un booléen
    assert ollama_client.cloud_autorise() is False


def test_consentement_enregistre_puis_retire():
    etat = ollama_client.enregistrer_consentement(True)
    assert etat["autorise"] is True and etat["date"]
    assert ollama_client.cloud_autorise()
    ollama_client.enregistrer_consentement(False)
    assert ollama_client.lire_consentement() == {"autorise": False, "date": None}


@patch("app.services.ollama_client.requests.post")
def test_modele_cloud_bloque_avant_tout_envoi_sans_consentement(mock_post):
    with pytest.raises(ModeleCloudNonAutorise, match="Réglages"):
        ollama_client.poster({"model": "glm-5.3-flash:cloud", "prompt": "secret"}, 10)
    mock_post.assert_not_called()


@patch("app.services.ollama_client.requests.post")
def test_modele_cloud_envoye_avec_consentement(mock_post):
    ollama_client.enregistrer_consentement(True)
    ollama_client.poster({"model": "glm-5.3-flash:cloud", "prompt": "x"}, 10)
    mock_post.assert_called_once()


@patch("app.services.ollama_client.requests.post")
def test_job_de_traduction_vers_le_cloud_sans_consentement_est_fatal_pas_local_au_chapitre(mock_post):
    """OllamaIndisponible arrête le job (reprenable) ; une erreur ordinaire ferait échouer chaque chapitre un à un."""
    from app.services.translator import OllamaIndisponible, appeler_ollama

    with pytest.raises(OllamaIndisponible, match="cloud"):
        appeler_ollama({"model": "glm-5.3-flash:cloud", "prompt": "x"})
    mock_post.assert_not_called()


def test_preflight_refuse_un_modele_cloud_sans_consentement():
    from app.services.translator import verifier_ollama_pret

    pret, message = verifier_ollama_pret("glm-5.3-flash:cloud")
    assert not pret and "cloud" in message


# ── Listes et API ───────────────────────────────────────────────────────────────

_DECLARES = [
    {"name": "gemma4:12b"},
    {"name": "glm-5.3-flash:cloud", "remote_host": "https://ollama.com:443"},
    {"name": "qwen2.5:latest"},
]


def test_modeles_cloud_masques_sans_consentement_et_listes_avec(monkeypatch):
    _tags(monkeypatch, _DECLARES)
    assert client.get("/api/modeles").json()["modeles"] == ["gemma4:12b", "qwen2.5:latest"]
    ollama_client.enregistrer_consentement(True)
    rep = client.get("/api/modeles").json()
    assert rep["modeles"] == ["gemma4:12b", "glm-5.3-flash:cloud", "qwen2.5:latest"]
    assert rep["cloud"] == ["glm-5.3-flash:cloud"]


def test_api_reglage_cloud_lit_et_ecrit(monkeypatch):
    _tags(monkeypatch, _DECLARES)
    lu = client.get("/api/reglages/cloud").json()
    assert lu["autorise"] is False and lu["modeles_cloud"] == ["glm-5.3-flash:cloud"]
    ecrit = client.post("/api/reglages/cloud", json={"autorise": True}).json()
    assert ecrit["autorise"] is True and ecrit["date"]
    assert client.post("/api/reglages/cloud", json={"autorise": False}).json()["autorise"] is False


def test_api_reglage_cloud_refuse_une_valeur_qui_n_est_pas_un_booleen():
    assert client.post("/api/reglages/cloud", json={"autorise": "peut-être"}).status_code == 422
    assert ollama_client.cloud_autorise() is False


def test_aucun_autre_module_n_appelle_ollama_directement():
    """Un appel direct à /api/generate contournerait la réflexion coupée ET le garde-fou cloud."""
    from pathlib import Path

    racine = Path(ollama_client.__file__).parents[1]
    fautifs = [
        str(p.relative_to(racine)) for p in racine.rglob("*.py")
        if p.name != "ollama_client.py" and "/api/generate" in p.read_text(encoding="utf-8")
    ]
    assert fautifs == []


# ── Modèles recommandés (choix du modèle) ───────────────────────────────────────

def test_modeles_recommandes_dans_leur_ordre_et_qwen38_par_defaut(monkeypatch):
    _tags(monkeypatch, [{"name": "gemma4:12b"}, {"name": "qwen2.5:latest"}, {"name": "qwen3.8:27b"}])
    rep = client.get("/api/modeles").json()
    assert [r["nom"] for r in rep["recommandes"]] == ["qwen3.8:27b", "gemma4:12b"]
    assert [r["usage"] for r in rep["recommandes"]] == ["qualite", "rapidite"]
    assert rep["defaut"] == "qwen3.8:27b"
    assert rep["modeles"] == ["gemma4:12b", "qwen2.5:latest", "qwen3.8:27b"]   # rien n'est retiré


def test_defaut_retombe_sur_le_recommande_installe_puis_sur_le_premier(monkeypatch):
    _tags(monkeypatch, [{"name": "qwen2.5:latest"}, {"name": "gemma4:12b"}])
    assert client.get("/api/modeles").json()["defaut"] == "gemma4:12b"
    _tags(monkeypatch, [{"name": "llama3.1:latest"}])
    rep = client.get("/api/modeles").json()
    assert rep["recommandes"] == [] and rep["defaut"] == "llama3.1:latest"
    _tags(monkeypatch, [])
    assert client.get("/api/modeles").json()["defaut"] is None
