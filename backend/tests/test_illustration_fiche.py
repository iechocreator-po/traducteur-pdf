"""Fiche visuelle d'un document (épopée E16, #616) : apparences fixes injectées dans les prompts."""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import EtatJobIllustration, IllustrationChapitre, SceneIllustrable, StatutJob
from app.services import illustration_fiche as fi
from app.services import illustration_prompts as ip
from app.services import illustration_runner

client = TestClient(app)


def _scene(id_="0-1", persos=("Maëlle",), lieu="Le port", desc="A woman on a misty quay."):
    return SceneIllustrable(id=id_, titre="t", lieu=lieu, personnages=list(persos), action="a", ambiance="b",
                            description_visuelle=desc)


def _etat(chemin="/tmp/livre.md"):
    return EtatJobIllustration(
        job_id="j", chemin_sortie=chemin, modele_ollama="m", statut=StatutJob.TERMINE,
        chapitres=[IllustrationChapitre(index=0, titre="A", analyse=True, etape="termine",
                                        scenes=[_scene("0-1"), _scene("0-2", ("Maelle", "Tomas"), "La tour")])],
    )


FICHE = fi.FicheVisuelle(
    style="gouache",
    personnages=[fi.EntreeFiche(nom="MAËLLE", description="a young woman with red braids and a grey coat"),
                 fi.EntreeFiche(nom="Tomas", description="")],
    lieux=[fi.EntreeFiche(nom="le port", description="a granite harbour with blue fishing boats")],
)


def test_les_apparences_de_la_fiche_entrent_dans_le_prompt_casse_et_accents_ignores():
    p = ip.composer_prompt(_scene(), ip.OptionsPrompt(), FICHE)
    assert p == ("A woman on a misty quay, a young woman with red braids and a grey coat, "
                 "a granite harbour with blue fishing boats, gouache --ar 3:2")


def test_une_description_vide_ou_un_nom_inconnu_n_ajoute_rien_et_sans_fiche_rien_ne_change():
    assert ip.composer_prompt(_scene(persos=("Tomas", "Inconnu"), lieu="La tour"), ip.OptionsPrompt(), FICHE) == \
        "A woman on a misty quay, gouache --ar 3:2"
    assert ip.composer_prompt(_scene(), ip.OptionsPrompt()) == "A woman on a misty quay --ar 3:2"


def test_le_style_des_options_l_emporte_sur_celui_de_la_fiche():
    assert ip.composer_prompt(_scene(persos=()), ip.OptionsPrompt(style="oil"), FICHE).count("gouache") == 0


def test_une_description_de_fiche_ne_peut_pas_ouvrir_un_parametre():
    fiche = fi.FicheVisuelle(personnages=[fi.EntreeFiche(nom="Maëlle", description="red hair --no hat :: 3 ```")])
    p = ip.composer_prompt(_scene(), ip.OptionsPrompt(), fiche)
    assert p.count("--") == 1 and "::" not in p and "`" not in p


def test_la_meme_description_n_est_pas_repetee():
    fiche = fi.FicheVisuelle(personnages=[fi.EntreeFiche(nom="A", description="a tall man"),
                                          fi.EntreeFiche(nom="B", description="a tall man")])
    assert ip.composer_prompt(_scene(persos=("A", "B")), ip.OptionsPrompt(), fiche).count("a tall man") == 1


def test_suggestions_sans_doublon_et_sans_ce_que_la_fiche_connait():
    s = fi.noms_suggeres(_etat(), FICHE)
    assert s == {"personnages": [], "lieux": ["La tour"]}, "Maëlle/Maelle, Tomas et « Le port » sont déjà dans la fiche"
    assert fi.noms_suggeres(_etat(), fi.FicheVisuelle())["personnages"] == ["Maëlle", "Tomas"]
    assert fi.noms_suggeres(None, FICHE) == {"personnages": [], "lieux": []}


def test_la_fiche_se_relit_et_un_fichier_abime_donne_une_fiche_vide(tmp_path):
    sortie = str(tmp_path / "livre.md")
    fi.enregistrer_fiche(sortie, FICHE)
    assert fi.charger_fiche(sortie) == FICHE
    with open(fi.chemin_fiche(sortie), "w", encoding="utf-8") as f:
        f.write('{"personnages": "pas une liste"}')
    assert fi.charger_fiche(sortie) == fi.FicheVisuelle()


def test_export_markdown_utilise_la_fiche():
    md = ip.exporter_markdown(_etat(), ip.OptionsPrompt(), None, FICHE)
    assert "a young woman with red braids" in md and "style « gouache »" in md


# ── Routes ────────────────────────────────────────────────────────────────────

@pytest.fixture
def doc(tmp_path, monkeypatch):
    from app.api import routes

    sortie = tmp_path / "livre.md"
    sortie.write_text("# x\n", encoding="utf-8")
    illustration_runner.sauvegarder_etat(_etat(str(sortie)))
    monkeypatch.setattr(routes, "charger_flags", lambda: {"illustration_recit": True})
    return str(sortie)


def test_enregistrer_la_fiche_change_les_prompts_de_l_api(doc):
    avant = client.post("/api/illustration/prompts", json={"chemin_md": doc}).json()["prompts"][0]["prompt"]
    assert "red braids" not in avant
    rep = client.put("/api/illustration/fiche", json={"chemin_md": doc, "fiche": FICHE.model_dump()})
    assert rep.status_code == 200
    lu = client.get("/api/illustration/fiche", params={"chemin_md": doc}).json()
    assert lu["fiche"]["style"] == "gouache" and lu["suggestions"]["lieux"] == ["La tour"]
    apres = client.post("/api/illustration/prompts", json={"chemin_md": doc}).json()["prompts"][0]["prompt"]
    assert "red braids" in apres and "gouache" in apres


@pytest.mark.parametrize("fiche", [
    {"personnages": [{"nom": "", "description": "x"}]},
    {"personnages": [{"nom": "A", "description": "x" * 301}]},
    {"style": "x" * 301},
    {"lieux": [{"nom": str(i)} for i in range(51)]},
])
def test_une_fiche_invalide_est_refusee(doc, fiche):
    assert client.put("/api/illustration/fiche", json={"chemin_md": doc, "fiche": fiche}).status_code == 422


def test_flag_eteint_ferme_la_fiche(doc, monkeypatch):
    from app.api import routes

    monkeypatch.setattr(routes, "charger_flags", lambda: {"illustration_recit": False})
    assert client.get("/api/illustration/fiche", params={"chemin_md": doc}).status_code == 403
    assert client.put("/api/illustration/fiche", json={"chemin_md": doc, "fiche": {}}).status_code == 403
