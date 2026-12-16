"""Prompts Midjourney et export (épopée E16, #617) : composition déterministe, aucun appel réseau ni modèle."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.main import app
from app.models.schemas import EtatJobIllustration, IllustrationChapitre, SceneIllustrable, StatutJob
from app.services import illustration_prompts as ip
from app.services import illustration_runner

client = TestClient(app)


def _scene(id_="0-1", desc="A young woman on a misty quay at dawn.", titre="Le quai"):
    return SceneIllustrable(id=id_, titre=titre, lieu="Le port", personnages=["Maëlle"], action="Elle part.",
                            ambiance="brumeuse", description_visuelle=desc)


def _etat(chemin="/tmp/livre_traduit.md"):
    return EtatJobIllustration(
        job_id="j", chemin_sortie=chemin, modele_ollama="llama3.1", statut=StatutJob.TERMINE,
        chapitres=[
            IllustrationChapitre(index=0, titre="Le départ", analyse=True, etape="termine", scenes=[_scene("0-1"), _scene("0-2", titre="Le pont")]),
            IllustrationChapitre(index=1, titre="Vide", analyse=True, etape="termine"),
            IllustrationChapitre(index=2, titre="La tempête", analyse=True, etape="termine", scenes=[_scene("2-1", "A ship in a storm.", "La mer")]),
        ],
    )


def test_le_prompt_est_description_style_puis_parametres_en_fin():
    p = ip.composer_prompt(_scene(), ip.OptionsPrompt(style="watercolor, soft light"))
    assert p == "A young woman on a misty quay at dawn, watercolor, soft light --ar 3:2"


def test_references_et_version_ne_sont_ajoutees_que_demandees():
    sans = ip.composer_prompt(_scene(), ip.OptionsPrompt())
    assert "--v" not in sans and "--sref" not in sans and "--cref" not in sans, "aucune version codée en dur"
    avec = ip.composer_prompt(_scene(), ip.OptionsPrompt(
        ratio="16:9", sref=["https://exemple.org/a.png"], cref=["https://exemple.org/b.png", "https://exemple.org/c.png"], version="7"))
    assert avec.endswith("--ar 16:9 --sref https://exemple.org/a.png --cref https://exemple.org/b.png https://exemple.org/c.png --v 7")


def test_le_texte_genere_ne_peut_pas_ouvrir_un_parametre_ni_peser_le_prompt():
    mechant = _scene(desc="A knight --ar 1:1 --no sword :: 2 and ``` fence\nsecond line")
    p = ip.composer_prompt(mechant, ip.OptionsPrompt(style="oil --v 1 paint"))
    corps, _, parametres = p.partition(" --ar 3:2")
    assert "--" not in corps and "::" not in corps and "`" not in corps and "\n" not in p
    assert parametres == "" and p.count("--") == 1, "le seul double tiret est le --ar de l'utilisateur"


@pytest.mark.parametrize("champ,valeur", [
    ("ratio", "large"), ("ratio", "3:2 --no x"), ("version", "7 --raw"), ("version", "v7"),
    ("sref", ["javascript:alert(1)"]), ("sref", ["https://x.org/a b.png"]), ("cref", ["ftp://x.org/a.png"]),
])
def test_une_option_invalide_est_refusee_pas_corrigee(champ, valeur):
    with pytest.raises(ValidationError):
        ip.OptionsPrompt(**{champ: valeur})


def test_lister_prompts_filtre_les_chapitres_et_saute_ceux_sans_scene():
    tous = ip.lister_prompts(_etat(), ip.OptionsPrompt())
    assert [p["id"] for p in tous] == ["0-1", "0-2", "2-1"]
    assert [p["id"] for p in ip.lister_prompts(_etat(), ip.OptionsPrompt(), [2])] == ["2-1"]
    assert ip.lister_prompts(_etat(), ip.OptionsPrompt(), [1]) == []


def test_export_markdown_prompt_dans_un_bloc_de_code_et_reperes_en_langue_du_document():
    md = ip.exporter_markdown(_etat(), ip.OptionsPrompt(style="gouache"), [0])
    assert "## Chapitre 0 — Le départ" in md and "La tempête" not in md
    assert "### 0-1 · Le quai" in md and "- Lieu : Le port" in md and "- Personnages : Maëlle" in md
    assert "```\nA young woman on a misty quay at dawn, gouache --ar 3:2\n```" in md
    assert "brumeuse" not in md.split("```")[1], "l'ambiance (langue du document) ne passe pas dans le prompt"
    assert "rien n'est envoyé automatiquement" in md


def test_export_sans_scene_le_dit_au_lieu_d_un_fichier_vide():
    md = ip.exporter_markdown(_etat(), ip.OptionsPrompt(), [1])
    assert "aucune scène à exporter" in md


# ── Routes ────────────────────────────────────────────────────────────────────

@pytest.fixture
def avec_scenes(tmp_path, monkeypatch):
    from app.api import routes

    sortie = tmp_path / "livre_traduit.md"
    sortie.write_text("# x\n", encoding="utf-8")
    illustration_runner.sauvegarder_etat(_etat(str(sortie)))
    monkeypatch.setattr(routes, "charger_flags", lambda: {"illustration_recit": True})
    return str(sortie)


def test_prompts_par_l_api(avec_scenes):
    rep = client.post("/api/illustration/prompts", json={"chemin_md": avec_scenes, "chapitres": [2], "options": {"style": "encre"}})
    assert rep.status_code == 200
    assert rep.json()["prompts"] == [
        {"id": "2-1", "chapitre": 2, "titre_chapitre": "La tempête", "titre": "La mer", "prompt": "A ship in a storm, encre --ar 3:2"}]


def test_export_par_l_api_donne_un_nom_et_le_markdown(avec_scenes):
    rep = client.post("/api/illustration/export", json={"chemin_md": avec_scenes, "chapitres": [0, 2]})
    corps = rep.json()
    assert rep.status_code == 200 and corps["nom"] == "livre_traduit_prompts_ch0_2.md"
    assert "### 2-1 · La mer" in corps["markdown"]
    assert client.post("/api/illustration/export", json={"chemin_md": avec_scenes}).json()["nom"].endswith("_chtout.md")


def test_options_invalides_donnent_un_422(avec_scenes):
    rep = client.post("/api/illustration/prompts", json={"chemin_md": avec_scenes, "options": {"ratio": "carré"}})
    assert rep.status_code == 422


def test_sans_scene_extraite_un_404_qui_dit_quoi_faire(tmp_path, monkeypatch):
    from app.api import routes

    monkeypatch.setattr(routes, "charger_flags", lambda: {"illustration_recit": True})
    sortie = tmp_path / "vierge.md"
    sortie.write_text("# x\n", encoding="utf-8")
    rep = client.post("/api/illustration/prompts", json={"chemin_md": str(sortie)})
    assert rep.status_code == 404 and "lance d'abord l'extraction" in rep.json()["detail"]


def test_flag_eteint_ferme_prompts_et_export(avec_scenes, monkeypatch):
    from app.api import routes

    monkeypatch.setattr(routes, "charger_flags", lambda: {"illustration_recit": False})
    for route in ("prompts", "export"):
        assert client.post(f"/api/illustration/{route}", json={"chemin_md": avec_scenes}).status_code == 403
