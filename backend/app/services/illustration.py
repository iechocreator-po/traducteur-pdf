"""
Extraction des scènes illustrables d'un récit traduit (épopée E16, #615).

Logique pure d'appel au modèle, comme `etude.py` : pas d'état, pas de file, pas d'UI. Le job qui l'enchaîne chapitre
par chapitre est `illustration_runner.py`.

Un seul chemin d'envoi à Ollama : `etude._generer_valide` (plafond `num_predict`, jetons mesurés, réponse coupée
refusée, JSON validé par Pydantic avec une seconde chance). Rien ici ne parle à Ollama autrement.
"""

from pydantic import BaseModel, Field

from app.config.settings import OLLAMA_NUM_PREDICT_ILLUSTRATION
from app.models.schemas import SceneIllustrable
from app.services.etude import _generer_valide

# Scènes demandées par section d'environ 8 000 caractères. Trois suffisent : au-delà, le modèle remplit avec des
# instants quelconques, et un chapitre de livre compte déjà une dizaine de sections.
SCENES_PAR_SECTION = 3


class _ReponseScenes(BaseModel):
    # Vide permis : un passage sans rien de visuel (théorie, dialogue sans décor) ne doit pas obliger le modèle à
    # inventer une scène. Un chapitre sans aucune scène est un résultat honnête, pas une erreur.
    scenes: list[SceneIllustrable] = Field(default_factory=list)


def extraire_scenes(
    texte: str, modele: str, langue: str, max_scenes: int = SCENES_PAR_SECTION,
) -> list[SceneIllustrable]:
    """
    Les scènes les plus visuelles d'un passage de récit, dans l'ordre du texte (0 à `max_scenes`).

    `langue` : celle du texte traduit, pour le titre, le lieu, les personnages, l'action et l'ambiance. La
    `description_visuelle` est TOUJOURS en anglais : c'est la base du prompt d'image (les générateurs d'images lisent
    surtout l'anglais), et un champ à part évite de traduire à la volée au moment de l'export.

    La consigne 3 demande une description d'APPARENCE plutôt qu'un nom propre : un générateur d'images ne connaît pas
    « Maëlle », il sait dessiner « a young woman in a grey coat ». Sans elle, les noms propres passaient tels quels
    dans les prompts.
    """
    system = (
        "Tu es un directeur artistique : tu repères, dans un récit, les scènes à illustrer. Tu réponds "
        "UNIQUEMENT en JSON valide, sans texte hors du JSON.\n"
        'Format exact attendu : {"scenes": [{"titre": "…", "lieu": "…", "personnages": ["…"], '
        '"action": "…", "ambiance": "…", "description_visuelle": "…"}]}\n'
        "RÈGLES :\n"
        f"1. De 0 à {max_scenes} scènes, les plus visuelles du passage, dans l'ordre du texte. Une scène est UN "
        "instant précis qu'une image peut figer, pas un résumé. S'il n'y a rien de visuel (théorie, dialogue sans "
        'décor), réponds {"scenes": []} : n\'invente jamais une scène.\n'
        f"2. titre, lieu, personnages, action et ambiance sont rédigés en {langue}. L'ambiance tient en quelques mots "
        "(« brumeuse et tendue »), jamais en phrase.\n"
        "3. description_visuelle est rédigée EN ANGLAIS : une à deux phrases COURTES (50 mots au plus) sur ce qu'on "
        "VOIT (sujet, décor, lumière, cadrage), à la troisième personne, comme une photo : jamais « you » ni « your ». "
        "Décris l'apparence des personnages (« a tall woman in a grey coat ») au lieu de leur nom propre, qu'un "
        "générateur d'images ne connaît pas.\n"
        "4. N'invente rien : lieux, personnages et gestes viennent du texte fourni. Ne cite dans `personnages` que "
        "ceux présents dans la scène."
    )
    resultat = _generer_valide(
        modele, system, texte, _ReponseScenes, plafond=OLLAMA_NUM_PREDICT_ILLUSTRATION,
    )
    return resultat.scenes[:max_scenes]
