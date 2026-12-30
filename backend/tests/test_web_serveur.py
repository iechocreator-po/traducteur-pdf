"""
Constats 19 et 21 de l'audit du 29/12/2026 (les constats 16, 17, 18 et 20 sont dans le navigateur).
"""

import os

from app.models.schemas import EtatJob, Langue, StatutJob
from app.services import export_document, job_manager, recuperation, uploads


def test_un_sommaire_a_ancres_ne_fait_pas_echouer_le_pdf(tmp_path):
    traduit = tmp_path / "doc_traduit_x.md"
    traduit.write_text("# Table\n\n- [Introduction](#intro)\n\n## Introduction\n\ntexte\n", encoding="utf-8")
    assert os.path.isfile(export_document.generer_pdf(str(traduit))["chemin"])


def test_les_ancres_qui_ont_une_cible_restent_des_liens():
    html = '<a href="#c0">un</a> <a href="#x">deux</a><h2 id="c0">t</h2>'
    assert export_document._delier_ancres_mortes(html) == '<a href="#c0">un</a> deux<h2 id="c0">t</h2>'


def test_un_calque_interrompu_passe_en_pause_au_demarrage():
    dossier = os.path.join(uploads.DOSSIER_UPLOADS, "0123456789abcdef")
    os.makedirs(dossier, exist_ok=True)
    sortie = os.path.join(dossier, "livre_traduit_x_calque.pdf")
    job_manager.sauvegarder_etat(EtatJob(
        job_id="c", chemin_pdf=os.path.join(dossier, "livre.pdf"), chemin_sortie=sortie, langue_source=Langue.ANGLAIS,
        langue_cible=Langue.FRANCAIS, modele_ollama="x", statut=StatutJob.EN_COURS,
    ))
    assert recuperation.recuperer_jobs_calque() == 1
    assert job_manager.charger_etat(sortie).statut == StatutJob.EN_PAUSE
