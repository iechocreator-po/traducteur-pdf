"""Cinq points de l'audit : clé cloud, PDF signé, lanceur, réponse coupée, PDF-OS."""
import importlib.util
import threading
from types import SimpleNamespace
from http.server import HTTPServer
from pathlib import Path

import pymupdf
import pytest
import requests

from app.services import illustration_moteurs as moteurs
from app.services import signature, translation_runner, translator

RACINE = Path(__file__).resolve().parents[2]


def test_la_cle_cloud_ne_suit_pas_un_nouveau_fournisseur(tmp_path, monkeypatch):
    monkeypatch.setattr(moteurs, "_FICHIER_REGLAGES", str(tmp_path / "r.json"))
    moteurs.enregistrer_reglages(cloud_url="https://a.example/v1", cloud_cle="secret")
    moteurs.enregistrer_consentement_cloud(True)
    moteurs.enregistrer_reglages(cloud_url="https://a.example/v2")      # même fournisseur
    assert moteurs.reglages()["cloud_cle"] == "secret" and moteurs.reglages()["cloud_autorise"]
    moteurs.enregistrer_reglages(cloud_url="https://b.example/v1")
    assert moteurs.reglages()["cloud_cle"] == "" and not moteurs.reglages()["cloud_autorise"]
    moteurs.enregistrer_reglages(cloud_url="https://c.example", cloud_cle="neuve")
    assert moteurs.reglages()["cloud_cle"] == "neuve" and not moteurs.reglages()["cloud_autorise"]


def test_un_original_nomme_signe_n_est_pas_ecrase(tmp_path):
    original = tmp_path / "bail_signe.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(original)
    avant = original.read_bytes()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 10), False)
    place = [{"page": 1, "x": 0.1, "y": 0.1, "largeur": 0.3, "hauteur": 0.1}]
    sortie = signature.signer(str(original), pix.tobytes("png"), place)["chemin"]
    assert original.read_bytes() == avant and sortie.endswith("bail_signe_signe.pdf")
    # Notre copie, elle, reçoit la signature suivante.
    assert signature.signer(sortie, pix.tobytes("png"), place)["chemin"] == sortie


def test_le_lanceur_refuse_une_page_etrangere(monkeypatch):
    spec = importlib.util.spec_from_file_location("lanceur", RACINE / "launcher.py")
    lanceur = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lanceur)
    lances = []
    monkeypatch.setattr(lanceur.subprocess, "Popen", lambda *a, **k: lances.append(a))
    serveur = HTTPServer(("127.0.0.1", 0), lanceur.Handler)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{serveur.server_port}"
    try:
        r = requests.post(url + "/start", headers={"Origin": "https://ailleurs.example"}, timeout=5)
        assert r.status_code == 403 and not lances
        r = requests.post(url + "/start", headers={"Origin": "http://localhost:5500"}, timeout=5)
        assert r.status_code == 200 and len(lances) == 1
    finally:
        serveur.shutdown()


def test_une_reponse_coupee_n_est_pas_une_traduction(monkeypatch):
    monkeypatch.setattr(translator, "appeler_ollama",
                        lambda *a, **k: {"response": "Début de", "done": True, "done_reason": "length"})
    with pytest.raises(translator.ReponseCoupee):
        translator.traduire_texte("A long paragraph.", "m", "anglais", "français")


def test_pdf_os_n_est_pas_servi_par_l_interface():
    assert not (RACINE / "frontend" / "vendor" / "pdf-os").exists()


def test_coupee_le_morceau_est_retraduit_en_deux_moities(monkeypatch):
    def faux(t, *a, **k):
        if "Un." in t and "Deux." in t:
            raise translator.ReponseCoupee("coupée")
        return t.upper()

    monkeypatch.setattr(translation_runner, "traduire_texte", faux)
    monkeypatch.setattr(translation_runner.glossaire_document, "termes_pour", lambda *a: [])
    etat = SimpleNamespace(chemin_pdf="x.pdf", chemin_sortie="x.md", modele_ollama="m", job_id="j", avertissements=[],
                           langue_source=SimpleNamespace(value="anglais"), langue_cible=SimpleNamespace(value="français"))
    monkeypatch.setattr(translation_runner, "_journaliser", lambda *a: None)
    monkeypatch.setattr(translation_runner.controle_langue, "langue_inattendue", lambda *a: None)
    assert translation_runner._traduire_avec_controle("Un.\n\nDeux.", etat, {}, "p") == "UN.\n\nDEUX."
