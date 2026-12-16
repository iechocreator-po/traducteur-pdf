"""
Extraction des scènes illustrables (épopée E16, #615) : logique du modèle, job en file, récupération au démarrage,
routes. Les appels Ollama sont simulés ; la logique du job tourne pour de vrai.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import EtatJob, EtatJobIllustration, Langue, SceneIllustrable, StatutJob
from app.services import bibliotheque, etude, illustration, illustration_runner, job_manager, recuperation

TRADUIT = """<!-- traduction | modèle : llama3.1 -->

<!-- === chapitre 0 : Le départ === -->
# Le départ

Maëlle quitta le port à l'aube, un sac sur l'épaule. La brume couvrait les quais.

<!-- === chapitre 1 : La tempête === -->
# La tempête

Le ciel noircit. Les vagues brisèrent le mât et l'équipage s'accrocha aux cordages.

<!-- === chapitre 2 : Conclusion === -->
# Conclusion

Tout finit bien.
"""


def _scene(titre="Le port", description="A young woman on a misty quay at dawn."):
    return SceneIllustrable(titre=titre, lieu="Le port", personnages=["Maëlle"], action="Elle part.",
                            ambiance="brumeuse", description_visuelle=description)


@pytest.fixture
def traduction(tmp_path):
    """Un document traduit sur disque, avec l'état de sa traduction : chapitres 0 et 1 faits, 2 pas encore."""
    sortie = tmp_path / "livre_llama3-1.md"
    sortie.write_text(TRADUIT, encoding="utf-8")
    job_manager.sauvegarder_etat(EtatJob(
        job_id="trad-1", chemin_pdf=str(tmp_path / "livre.md"), chemin_sortie=str(sortie),
        langue_source=Langue.ANGLAIS, langue_cible=Langue.FRANCAIS, modele_ollama="llama3.1",
        statut=StatutJob.TERMINE, chapitres_traduits=[0, 1],
    ))
    return str(sortie)


@pytest.fixture
def scenes_factices(monkeypatch):
    """Remplace l'appel au modèle ; mémorise (langue, modèle) de chaque appel."""
    appels = []

    def faux(texte, modele, langue, max_scenes=3):
        appels.append((modele, langue))
        return [_scene(titre=f"Scène de {texte[:12].strip()}")]

    monkeypatch.setattr(illustration_runner, "extraire_scenes", faux)
    return appels


def _executer(chemin_sortie, selection, **kw):
    """Exécute le job dans ce fil, sans la file : déterministe."""
    etat, sections = illustration_runner.planifier_illustration(chemin_sortie, selection, **kw)
    illustration_runner._executer_illustration(etat, sections)
    return illustration_runner.lire_statut_illustration(chemin_sortie)


# ── Logique du modèle ─────────────────────────────────────────────────────────

def test_les_scenes_passent_par_le_point_d_envoi_unique_avec_leur_plafond(monkeypatch):
    vu = {}

    def faux_envoyer(modele, system, prompt, plafond, format_json):
        vu.update(modele=modele, system=system, plafond=plafond, format_json=format_json)
        return ('{"scenes": [{"titre": "Le quai", "lieu": "Le port", "personnages": ["Maëlle"], "action": "Elle part.",'
                ' "ambiance": "brume", "description_visuelle": "A woman on a quay at dawn."}]}')

    monkeypatch.setattr(etude, "_envoyer", faux_envoyer)
    scenes = illustration.extraire_scenes("texte", "llama3.1", "français")
    assert [s.titre for s in scenes] == ["Le quai"]
    assert vu["plafond"] == illustration.OLLAMA_NUM_PREDICT_ILLUSTRATION and vu["format_json"] is True
    assert "EN ANGLAIS" in vu["system"] and "en français" in vu["system"]


def test_un_passage_sans_rien_de_visuel_donne_zero_scene(monkeypatch):
    monkeypatch.setattr(etude, "_envoyer", lambda *a, **k: '{"scenes": []}')
    assert illustration.extraire_scenes("théorie pure", "llama3.1", "français") == []


def test_une_scene_sans_description_visuelle_est_refusee_apres_deux_essais(monkeypatch):
    appels = []

    def faux_envoyer(*a, **k):
        appels.append(1)
        return '{"scenes": [{"titre": "Sans image"}]}'

    monkeypatch.setattr(etude, "_envoyer", faux_envoyer)
    with pytest.raises(etude.ReponseJsonInvalide):
        illustration.extraire_scenes("texte", "llama3.1", "français")
    assert len(appels) == 2


def test_une_reponse_coupee_au_plafond_n_est_jamais_rendue_comme_complete(monkeypatch):
    class Reponse:
        def raise_for_status(self): ...
        def json(self): return {"response": '{"scenes": [{"titre": "Co', "done": True, "done_reason": "length"}

    monkeypatch.setattr(etude, "poster", lambda payload, timeout: Reponse())
    with pytest.raises(etude.ReponseJsonInvalide, match="plafond"):
        illustration.extraire_scenes("texte", "llama3.1", "français")


def test_le_plafond_reste_au_dessus_du_maximum_mesure():
    from app.config import settings

    assert settings.OLLAMA_NUM_PREDICT_ILLUSTRATION >= 2 * settings.MAX_ILLUSTRATION_MESURE


def test_le_plafond_ne_change_pas_celui_des_fiches(monkeypatch):
    vu = []
    monkeypatch.setattr(etude, "_appeler_ollama_json", lambda m, s, p: vu.append("etude") or '{"points": ["a"]}')
    etude.generer_points("texte", "llama3.1", "français", 1)
    assert vu == ["etude"], "sans `plafond`, la fiche garde son chemin et son plafond"


# ── Planification ─────────────────────────────────────────────────────────────

def test_un_chapitre_pas_entierement_traduit_est_refuse(traduction):
    with pytest.raises(ValueError, match=r"pas entièrement traduit.*\[2\]"):
        illustration_runner.planifier_illustration(traduction, [1, 2])


def test_un_document_sans_etat_de_traduction_est_refuse(tmp_path):
    sortie = tmp_path / "autre.md"
    sortie.write_text(TRADUIT, encoding="utf-8")
    with pytest.raises(ValueError, match="État de la traduction introuvable"):
        illustration_runner.planifier_illustration(str(sortie), [0])


def test_un_chapitre_echoue_a_la_traduction_n_est_pas_illustrable(traduction):
    etat = job_manager.charger_etat(traduction)
    etat.chapitres_echoues = [1]
    job_manager.sauvegarder_etat(etat)
    with pytest.raises(ValueError, match="pas entièrement traduit"):
        illustration_runner.planifier_illustration(traduction, [1])


def test_un_chapitre_couvert_par_une_partie_est_illustrable(traduction):
    etat = job_manager.charger_etat(traduction)
    etat.chapitres_traduits, etat.chapitres_couverts = [0], [1]
    job_manager.sauvegarder_etat(etat)
    plan, sections = illustration_runner.planifier_illustration(traduction, [1])
    assert 1 in sections and plan.total_etapes == len(sections[1])


def test_la_langue_et_le_modele_viennent_de_la_traduction(traduction):
    plan, _ = illustration_runner.planifier_illustration(traduction, [0])
    assert (plan.langue, plan.modele_ollama) == ("français", "llama3.1")
    plan, _ = illustration_runner.planifier_illustration(traduction, [0], modele="qwen3.8:27b")
    assert plan.modele_ollama == "qwen3.8:27b"


# ── Exécution ─────────────────────────────────────────────────────────────────

def test_les_scenes_sont_ecrites_par_chapitre_avec_des_ids_stables(traduction, scenes_factices):
    etat = _executer(traduction, [0, 1])
    assert etat.statut == StatutJob.TERMINE
    par_index = {c.index: c for c in etat.chapitres}
    assert [s.id for s in par_index[0].scenes] == ["0-1"] and [s.id for s in par_index[1].scenes] == ["1-1"]
    assert all(c.analyse and not c.a_faire and c.etape == "termine" for c in etat.chapitres)
    assert scenes_factices == [("llama3.1", "français")] * 2
    assert etat.etapes_completees == etat.total_etapes == 2


def test_un_chapitre_sans_scene_visuelle_est_termine_pas_en_erreur(traduction, monkeypatch):
    monkeypatch.setattr(illustration_runner, "extraire_scenes", lambda *a, **k: [])
    etat = _executer(traduction, [0])
    chap = etat.chapitres[0]
    assert (etat.statut, chap.etape, chap.analyse, chap.scenes) == (StatutJob.TERMINE, "termine", True, [])


def test_un_chapitre_n_est_jamais_ecrit_a_moitie(traduction, monkeypatch):
    long = "Un paragraphe de récit. " * 400  # plusieurs sections de ~8 000 caractères
    with open(traduction, "w", encoding="utf-8") as f:
        f.write(TRADUIT.replace("Tout finit bien.", long))
    etat_trad = job_manager.charger_etat(traduction)
    etat_trad.chapitres_traduits = [0, 1, 2]
    job_manager.sauvegarder_etat(etat_trad)
    n = {"appels": 0}

    def echoue_a_la_deuxieme(texte, modele, langue, max_scenes=3):
        n["appels"] += 1
        if n["appels"] == 2:
            raise RuntimeError("le modèle a coupé")
        return [_scene()]

    monkeypatch.setattr(illustration_runner, "extraire_scenes", echoue_a_la_deuxieme)
    etat = _executer(traduction, [2])
    chap = etat.chapitres[0]
    assert chap.etape == "erreur" and chap.scenes == [] and chap.analyse is False, "aucune scène d'un chapitre en échec"
    assert any("le modèle a coupé" in e for e in etat.erreurs)
    assert etat.statut == StatutJob.ERREUR, "tout ce qu'a traité ce passage a échoué : jamais « terminé »"


def test_un_echec_partiel_laisse_le_reste_et_le_statut_termine(traduction, monkeypatch):
    def une_sur_deux(texte, modele, langue, max_scenes=3):
        if "tempête" in texte.lower() or "vagues" in texte:
            raise RuntimeError("boum")
        return [_scene()]

    monkeypatch.setattr(illustration_runner, "extraire_scenes", une_sur_deux)
    etat = _executer(traduction, [0, 1])
    par_index = {c.index: c for c in etat.chapitres}
    assert par_index[0].analyse and par_index[1].etape == "erreur"
    assert etat.statut == StatutJob.TERMINE and etat.echecs_passage == [1]


def test_un_chapitre_deja_analyse_n_est_pas_refait_sauf_regeneration(traduction, scenes_factices):
    _executer(traduction, [0])
    assert len(scenes_factices) == 1
    plan, _ = illustration_runner.planifier_illustration(traduction, [0])
    assert plan.total_etapes == 0, "rien à faire : rien à enfiler"
    rejoue = illustration_runner.demarrer_illustration(traduction, [0])
    assert rejoue.statut == StatutJob.TERMINE and rejoue.total_etapes == 0
    _executer(traduction, [0], regenerer=True)
    assert len(scenes_factices) == 2


def test_la_pause_garde_les_chapitres_a_faire_et_la_reprise_les_termine(traduction, scenes_factices, monkeypatch):
    monkeypatch.setattr(illustration_runner, "est_en_pause", lambda job_id: True)
    etat = _executer(traduction, [0, 1])
    assert etat.statut == StatutJob.EN_PAUSE and scenes_factices == []
    assert [(c.index, c.a_faire, c.scenes) for c in etat.chapitres] == [(0, True, []), (1, True, [])]

    monkeypatch.setattr(illustration_runner, "est_en_pause", lambda job_id: False)
    # La reprise ne demande que le chapitre 0 : le chapitre 1, mis en pause sans avoir été redemandé, est repris aussi.
    etat = _executer(traduction, [0])
    assert etat.statut == StatutJob.TERMINE
    assert [(c.index, c.analyse) for c in etat.chapitres] == [(0, True), (1, True)]


def test_l_annulation_avant_demarrage_ne_touche_a_aucun_chapitre(traduction, scenes_factices, monkeypatch):
    monkeypatch.setattr(illustration_runner, "est_annule", lambda job_id: True)
    etat = _executer(traduction, [0])
    assert etat.statut == StatutJob.ANNULE and scenes_factices == []


def test_un_job_deja_en_cours_refuse_un_second_passage(traduction):
    etat, _ = illustration_runner.planifier_illustration(traduction, [0])
    etat.statut = StatutJob.EN_COURS
    illustration_runner.sauvegarder_etat(etat)
    with pytest.raises(ValueError, match="déjà en cours"):
        illustration_runner.planifier_illustration(traduction, [1])


def test_le_job_passe_par_la_file_d_attente(traduction, scenes_factices):
    import time

    etat = illustration_runner.demarrer_illustration(traduction, [0, 1])
    assert etat.total_etapes == 2
    fin = time.time() + 15
    suivi = None
    while time.time() < fin:
        suivi = illustration_runner.lire_statut_illustration(traduction)
        if suivi and suivi.statut == StatutJob.TERMINE:
            break
        time.sleep(0.05)
    assert suivi and suivi.statut == StatutJob.TERMINE
    assert [s.id for c in suivi.chapitres for s in c.scenes] == ["0-1", "1-1"]


# ── Récupération au démarrage ─────────────────────────────────────────────────

def test_une_extraction_coupee_par_un_redemarrage_est_debloquee(tmp_path, monkeypatch):
    monkeypatch.setattr(bibliotheque, "_FICHIER_BIBLIO", str(tmp_path / "biblio.json"))
    sortie = tmp_path / "livre_ll_traduit.md"
    sortie.write_text("# Livre\n", encoding="utf-8")
    bibliotheque.enregistrer_document(
        chemin_source=str(tmp_path / "livre.pdf"), chemin_sortie=str(sortie), modele="llama3.1",
        langue_source="anglais", langue_cible="français",
    )
    chap = illustration_runner.IllustrationChapitre(index=0, titre="A", analyse=True, etape="termine", scenes=[_scene()])
    illustration_runner.sauvegarder_etat(EtatJobIllustration(
        job_id="s1", chemin_sortie=str(sortie), modele_ollama="llama3.1", statut=StatutJob.EN_COURS, chapitres=[chap],
    ))
    assert recuperation.recuperer_jobs_illustration() == 1
    etat = illustration_runner.lire_statut_illustration(str(sortie))
    assert etat.statut == StatutJob.ERREUR and "Interrompu" in etat.erreurs[-1]
    assert etat.chapitres[0].scenes, "les chapitres déjà analysés sont gardés"
    assert recuperation.recuperer_jobs_illustration() == 0
    assert recuperation.recuperer_tout().get("illustration") == 0


# ── Routes ────────────────────────────────────────────────────────────────────

client = TestClient(app)


def _flag(monkeypatch, actif):
    from app.api import routes

    monkeypatch.setattr(routes, "charger_flags", lambda: {"illustration_recit": actif})


def test_le_flag_eteint_refuse_le_lancement_mais_laisse_lire_le_statut(traduction, monkeypatch):
    _flag(monkeypatch, False)
    rep = client.post("/api/illustration", json={"chemin_md": traduction, "chapitres_selectionnes": [0]})
    assert rep.status_code == 403 and "illustration_recit" in rep.json()["detail"]
    assert client.get("/api/illustration/statut", params={"chemin_md": traduction}).json() is None


def test_lancer_puis_lire_les_scenes_par_l_api(traduction, scenes_factices, monkeypatch):
    import time

    _flag(monkeypatch, True)
    rep = client.post("/api/illustration", json={"chemin_md": traduction, "chapitres_selectionnes": [0]})
    assert rep.status_code == 200 and rep.json()["taches"] == 1
    fin, corps = time.time() + 15, None
    while time.time() < fin:
        corps = client.get("/api/illustration/statut", params={"chemin_md": traduction}).json()
        if corps and corps["statut"] == "termine":
            break
        time.sleep(0.05)
    assert corps["statut"] == "termine"
    assert corps["chapitres"][0]["scenes"][0]["id"] == "0-1"


def test_chapitre_non_traduit_donne_un_422_lisible(traduction, monkeypatch):
    _flag(monkeypatch, True)
    rep = client.post("/api/illustration", json={"chemin_md": traduction, "chapitres_selectionnes": [2]})
    assert rep.status_code == 422 and "pas entièrement traduit" in rep.json()["detail"]


@pytest.mark.parametrize("chemin", ["relatif/livre.md", "/tmp/livre.pdf", "/tmp/inexistant-e16.md"])
def test_un_chemin_invalide_est_refuse(chemin, monkeypatch):
    _flag(monkeypatch, True)
    rep = client.post("/api/illustration", json={"chemin_md": chemin, "chapitres_selectionnes": [0]})
    assert rep.status_code in (404, 422)
