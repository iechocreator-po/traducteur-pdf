"""Pause puis « Reprendre » au milieu d'un chapitre : les morceaux déjà traduits ne repartent pas chez le modèle."""

from app.models.schemas import EtatJob, Langue, StatutJob
from app.services import translation_runner as tr


def _etat(tmp_path):
    return EtatJob(job_id="j", chemin_pdf=str(tmp_path / "doc.md"), chemin_sortie=str(tmp_path / "doc_traduit.md"),
                   langue_source=Langue("anglais"), langue_cible=Langue("français"), modele_ollama="m",
                   statut=StatutJob.EN_ATTENTE, derniere_section_completee=0, total_sections=3, total_pages=0,
                   total_mots=3, mots_traduits=0, temps_debut=0.0)


def _executer(tmp_path, monkeypatch, apres_pause, pause_apres=None):
    appels = []
    monkeypatch.setattr(tr, "decouper_en_chunks", lambda contenu, taille_max: contenu.split("|"))
    monkeypatch.setattr(tr, "_traduire_avec_controle", lambda texte, *a: appels.append(texte) or texte.upper())
    monkeypatch.setattr(tr, "est_en_pause", lambda job_id: pause_apres is not None and len(appels) >= pause_apres)
    monkeypatch.setattr(tr, "_ecrire_chapitre", lambda *a: None)
    monkeypatch.setattr(tr, "_annexer_liens_source", lambda state: None)
    etat = _etat(tmp_path)
    tr._executer_traduction(etat, [{"index": 0, "titre": "t", "contenu": "un|deux|trois"}], True,
                            apres_pause=apres_pause)
    return appels, etat


def test_reprise_apres_pause_ne_retraduit_pas(tmp_path, monkeypatch):
    appels, etat = _executer(tmp_path, monkeypatch, apres_pause=False, pause_apres=2)
    assert appels == ["un", "deux"] and etat.statut == StatutJob.EN_PAUSE
    appels, etat = _executer(tmp_path, monkeypatch, apres_pause=True)
    assert appels == ["trois"] and etat.statut == StatutJob.TERMINE


def test_un_nouveau_lancement_retraduit(tmp_path, monkeypatch):
    _executer(tmp_path, monkeypatch, apres_pause=False)
    appels, _ = _executer(tmp_path, monkeypatch, apres_pause=False)
    assert appels == ["un", "deux", "trois"]
