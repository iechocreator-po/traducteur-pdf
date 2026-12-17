"""Cohérence visuelle (#623) : un style par document, appliqué à toutes les scènes, et un tirage fixe."""

from app.models.schemas import SceneIllustrable
from app.services import illustration_moteurs as moteurs_mod
from app.services.illustration_fiche import FicheVisuelle
from app.services.illustration_prompts import OptionsPrompt, composer_prompt, corps_prompt
from app.services.illustration_styles import STYLES, graine_du_document, style_choisi


def _scene(i, description):
    return SceneIllustrable(id=i, titre="t", lieu="l", personnages=[], action="a", ambiance="b",
                            description_visuelle=description)


def test_toutes_les_scenes_d_un_document_commencent_par_le_meme_style():
    fiche = FicheVisuelle(style_id="aquarelle", style="teal accents")
    attendu = STYLES["aquarelle"]["prompt"] + ", teal accents, "
    prompts = [corps_prompt(_scene(i, d), OptionsPrompt(), fiche) for i, d in (("1", "ruins"), ("2", "a thief"))]
    assert all(p.startswith(attendu) for p in prompts)
    assert STYLES["aquarelle"]["prompt"] in composer_prompt(_scene("1", "ruins"), OptionsPrompt(), fiche)


def test_sans_reglage_un_style_par_defaut_et_un_texte_libre_ancien_est_respecte():
    assert corps_prompt(_scene("1", "ruins"), OptionsPrompt(), FicheVisuelle()).startswith(STYLES["photo"]["prompt"])
    assert corps_prompt(_scene("1", "ruins"), OptionsPrompt(), FicheVisuelle(style="charcoal")) == "charcoal, ruins"
    assert style_choisi("", "charcoal") is None


def test_le_tirage_est_stable_par_document_et_modifiable():
    assert graine_du_document("/a/Livre_traduit.md", None) == graine_du_document("/b/Livre_traduit.md", None)
    assert graine_du_document("/a/Livre_traduit.md", None) != graine_du_document("/a/Autre_traduit.md", None)
    assert graine_du_document("/a/Livre_traduit.md", 42) == 42


def test_comfyui_recoit_le_negatif_du_style_et_le_tirage(monkeypatch):
    envoye = {}

    class Rep:
        status_code = 500
        text = "stop"

        def json(self):
            return {}

    def post(url, json=None, **kw):
        envoye.update(json["prompt"])
        return Rep()

    monkeypatch.setattr(moteurs_mod.requests, "post", post)
    moteur = moteurs_mod.MoteurComfyUI("http://127.0.0.1:1", "m.safetensors")
    try:
        moteur.generer("p", "3:2", negatif="cartoon", graine=7)
    except moteurs_mod.GenerationEchouee:
        pass
    assert envoye["3"]["inputs"]["text"].endswith(", cartoon")
    assert envoye["5"]["inputs"]["seed"] == 7
