"""Les neuf points mineurs de l'audit du 29/12/2026 : chaque test échouait avant son correctif."""

import os

import fitz
import pytest

from app.agents import analysis_agent
from app.services import instance, nature_source, recuperation, scan_colonnes, scheduler, stats, store


def _pdf_texte(chemin, texte="An ordinary page of English text, long enough to be read."):
    doc = fitz.open()
    doc.new_page().insert_text((50, 80), texte)
    doc.save(str(chemin))
    return str(chemin)


# ── « Analyser » ─────────────────────────────────────────────────────────────

def test_analyser_utilise_le_modele_choisi(tmp_path, monkeypatch):
    demandes = []
    monkeypatch.setattr(analysis_agent, "_appel_llm", lambda p, m: demandes.append(m) or "LANGUE: anglais")
    resultat = analysis_agent.analyser_pdf(_pdf_texte(tmp_path / "a.pdf"), modele="mistral")
    assert demandes == ["mistral"]
    assert resultat.analyse_modele is True


def test_analyser_dit_que_le_modele_n_a_pas_repondu(tmp_path, monkeypatch):
    def panne(*_a):
        raise ConnectionError("Ollama arrêté")

    monkeypatch.setattr(analysis_agent, "poster", panne)
    resultat = analysis_agent.analyser_pdf(_pdf_texte(tmp_path / "a.pdf"))
    assert resultat.analyse_modele is False
    assert "non vérifiées" in resultat.recommandation
    assert resultat.avertissements


# ── Estimation ───────────────────────────────────────────────────────────────

def test_une_fiche_en_echec_ne_sert_pas_de_mesure(monkeypatch):
    bonne = {"type": "etude", "modele": "m", "statut": "termine", "reconstitue": 0,
             "duree_secondes": 100.0, "caracteres_traites": 1000, "mots": None, "strategie": None, "parties": None}
    ratee = {**bonne, "statut": "erreur", "duree_secondes": 1.0}
    monkeypatch.setattr(stats, "lister_runs", lambda *a, **k: [bonne] * 3 + [ratee] * 5)
    assert stats.estimer("m", caracteres=1000, type_="etude")["secondes"] == 100.0


# ── Scan : PDF remplacé ──────────────────────────────────────────────────────

def test_une_page_de_scan_d_un_autre_pdf_est_refaite(tmp_path, monkeypatch):
    pdf = _pdf_texte(tmp_path / "s.pdf", "première version")
    faites = []
    monkeypatch.setattr(scan_colonnes, "rendre_page_mesuree", lambda doc, n: (None, [0.0]))
    monkeypatch.setattr(scan_colonnes, "traiter_page", lambda *a, **k: faites.append(1) or {"blocs": []})
    dossier = tmp_path / "pages"
    dossier.mkdir()

    scan_colonnes._traiter_et_ecrire_page(pdf, 1, str(dossier), "eng")
    scan_colonnes._traiter_et_ecrire_page(pdf, 1, str(dossier), "eng")
    assert len(faites) == 1
    avant = os.stat(pdf)
    _pdf_texte(pdf, "seconde version, différente")
    os.utime(pdf, (avant.st_atime - 100, avant.st_mtime - 100))  # copie qui conserve une date ancienne
    scan_colonnes._traiter_et_ecrire_page(pdf, 1, str(dossier), "eng")
    assert len(faites) == 2


# ── Classement ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("comptes, attendu", [
    ({"page_image": 7, "texte": 3}, "mixte"),
    ({"page_image": 9, "texte": 1}, "scan"),     # une seule page de couverture numérique
    ({"page_image": 45, "texte": 5}, "scan"),
])
def test_des_pages_de_texte_empechent_de_dire_scan(comptes, attendu):
    assert nature_source._type_document(comptes) == attendu


# ── Dossier à crochets ───────────────────────────────────────────────────────

def test_un_dossier_a_crochets_est_balaye(tmp_path, monkeypatch):
    dossier = tmp_path / "livres [2026]"
    dossier.mkdir()
    (dossier / "a_fiche.state.json").write_text("{}")
    from app.services import bibliotheque

    monkeypatch.setattr(bibliotheque, "lister_documents", lambda: [{"chemin_source": str(dossier / "a.pdf")}])
    assert recuperation._etats_sur_disque("*_fiche*.state.json") == [str(dossier / "a_fiche.state.json")]


# ── Planification annulée ────────────────────────────────────────────────────

@pytest.fixture
def job(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler, "_FICHIER_JOBS", str(tmp_path / "jobs.json"))
    from datetime import datetime

    return scheduler.planifier_job("/x/a.md", "anglais", "français", "m", "pymupdf4llm", datetime.now())


def test_un_job_annule_avant_son_tour_ne_part_pas(job, monkeypatch):
    from app.services import soumission

    lances = []
    monkeypatch.setattr(soumission, "soumettre_traduction", lambda **k: lances.append(1) or ("j", False))
    scheduler.annuler_job(job["id"])
    scheduler._lancer_job(job)
    assert lances == []


def test_un_job_annule_pendant_son_lancement_est_arrete(job, monkeypatch):
    from app.services import job_manager, soumission

    arretes = []
    monkeypatch.setattr(soumission, "soumettre_traduction",
                        lambda **k: scheduler.annuler_job(job["id"]) and ("j-42", False))
    monkeypatch.setattr(job_manager, "demander_annulation", arretes.append)
    scheduler._lancer_job(job)
    assert arretes == ["j-42"]
    assert [j["statut"] for j in scheduler.lister_tous_jobs()] == ["annule"]


# ── Seconde instance ─────────────────────────────────────────────────────────

def test_le_verrou_d_instance_est_refuse_au_second(tmp_path, monkeypatch):
    fcntl = pytest.importorskip("fcntl")
    monkeypatch.setattr(store, "CHEMIN_BASE", str(tmp_path / "toledo.db"))
    autre = os.open(tmp_path / "toledo.db.lock", os.O_CREAT | os.O_RDWR)
    fcntl.flock(autre, fcntl.LOCK_EX)
    try:
        assert instance.premiere_instance() is False
    finally:
        os.close(autre)
    assert instance.premiere_instance() is True
