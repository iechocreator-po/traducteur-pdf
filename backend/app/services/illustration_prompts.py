"""
Prompts d'image et export pour Midjourney (épopée E16, #617).

Aucun appel au modèle ici : le prompt est COMPOSÉ, de façon déterministe, depuis la `description_visuelle` (anglais)
extraite par `illustration.py`, un style choisi par l'utilisateur et quelques paramètres. Pourquoi pas un second passage
du modèle : il coûterait autant d'appels que de scènes, donnerait un prompt différent à chaque essai, et le style
global (la cohérence visuelle d'un livre) se règle mieux par un champ que par une consigne noyée dans un prompt.

Midjourney n'a pas d'API publique officielle : rien n'est envoyé. L'utilisateur COPIE le prompt (ou l'export `.md`)
et le colle lui-même dans Midjourney. Ce module ne touche ni au réseau ni au compte de l'utilisateur.
"""

import re
import time

from pydantic import BaseModel, Field, field_validator

from app.models.schemas import EtatJobIllustration, SceneIllustrable
from app.services.illustration_fiche import FicheVisuelle, cle_nom
from app.services.illustration_styles import style_choisi

_RE_RATIO = re.compile(r"^\d{1,2}:\d{1,2}$")
_RE_VERSION = re.compile(r"^\d{1,2}(\.\d{1,2})?$")
_RE_URL = re.compile(r"^https?://\S+$")
# Un double tiret ouvre un paramètre Midjourney (--ar, --no, --v…) et « :: » pèse une partie du prompt : dans un
# TEXTE (description générée, style saisi) ni l'un ni l'autre ne doit passer, sinon le modèle ou la saisie pilote le
# rendu à la place de l'utilisateur.
# Les accents graves sont retirés aussi : un « ``` » dans un prompt fermerait le bloc de code de l'export.
_RE_SYNTAXE_MJ = re.compile(r"-{2,}|:{2,}|`+")


def _texte_sur(texte: str) -> str:
    """Une ligne, sans syntaxe de paramètre Midjourney, espaces normalisés."""
    return re.sub(r"\s+", " ", _RE_SYNTAXE_MJ.sub(" ", texte or "")).strip(" ,;")


class OptionsPrompt(BaseModel):
    """Réglages de composition. Tous facultatifs ; les valeurs invalides sont refusées (422), jamais corrigées en silence."""

    # Style global du livre : le seul réglage qui donne une cohérence visuelle d'une image à l'autre.
    style: str = Field(default="", max_length=300)
    ratio: str = "3:2"
    # Images de référence (URLs http(s) que l'utilisateur a déjà téléversées chez Midjourney ou ailleurs).
    sref: list[str] = Field(default_factory=list, max_length=5)   # style
    cref: list[str] = Field(default_factory=list, max_length=5)   # personnage
    # Version de Midjourney : vide = on laisse le défaut du compte. Jamais codée en dur : elle change.
    version: str = ""

    @field_validator("ratio")
    @classmethod
    def _ratio(cls, v: str) -> str:
        if not _RE_RATIO.fullmatch(v):
            raise ValueError("ratio attendu sous la forme « 3:2 » (largeur:hauteur).")
        return v

    @field_validator("version")
    @classmethod
    def _version(cls, v: str) -> str:
        if v and not _RE_VERSION.fullmatch(v):
            raise ValueError("version attendue sous la forme « 7 » ou « 6.1 », ou vide.")
        return v

    @field_validator("sref", "cref")
    @classmethod
    def _urls(cls, v: list[str]) -> list[str]:
        mauvaises = [u for u in v if not _RE_URL.fullmatch(u)]
        if mauvaises:
            raise ValueError("références d'image : des adresses http(s) sans espace seulement.")
        return v


def _apparences(scene: SceneIllustrable, fiche: FicheVisuelle | None) -> list[str]:
    """Descriptions fixes de la fiche pour les personnages de la scène, puis son lieu (une seule fois chacune)."""
    if fiche is None:
        return []
    par_perso = {cle_nom(e.nom): e.description for e in fiche.personnages}
    par_lieu = {cle_nom(e.nom): e.description for e in fiche.lieux}
    trouvees = [par_perso.get(cle_nom(p), "") for p in scene.personnages] + [par_lieu.get(cle_nom(scene.lieu), "")]
    vues: list[str] = []
    for d in (_texte_sur(t).rstrip(" .,;") for t in trouvees):
        if d and d not in vues:
            vues.append(d)
    return vues


def corps_prompt(scene: SceneIllustrable, options: OptionsPrompt, fiche: FicheVisuelle | None = None) -> str:
    """Le prompt SANS paramètres Midjourney (`--ar`, `--sref`…), pour un moteur qui n'est pas Midjourney (ComfyUI, API
    cloud) : ces moteurs liraient « --ar 3:2 » comme du texte. Le ratio leur est passé à part."""
    description = _texte_sur(scene.description_visuelle).rstrip(" .,;")
    # Le style en TÊTE : en fin d'un long prompt, le modèle lui donne moins de poids, et les images divergent.
    return ", ".join(t for t in [_style(options, fiche), description, *_apparences(scene, fiche)] if t)


def _style(options: OptionsPrompt, fiche: FicheVisuelle | None) -> str:
    """Style des options, sinon celui du document : préréglage puis précisions libres. Sans fiche, rien."""
    if _texte_sur(options.style) or fiche is None:
        return _texte_sur(options.style)
    preset = style_choisi(fiche.style_id, fiche.style)
    return ", ".join(t for t in [preset["prompt"] if preset else "", _texte_sur(fiche.style)] if t)


def composer_prompt(scene: SceneIllustrable, options: OptionsPrompt, fiche: FicheVisuelle | None = None) -> str:
    """
    `<description>, <apparences de la fiche>, <style> --ar 3:2 [--sref …] [--cref …] [--v 7]`.
    Les paramètres sont toujours en fin de prompt. Le style des options l'emporte sur celui de la fiche (qui est le
    défaut du document).
    """
    # Le point final de la description est retiré : « …at dawn., watercolor » est un prompt mal formé.
    description = _texte_sur(scene.description_visuelle).rstrip(" .,;")
    corps = ", ".join(t for t in [description, *_apparences(scene, fiche), _style(options, fiche)] if t)
    parametres = [f"--ar {options.ratio}"]
    if options.sref:
        parametres.append("--sref " + " ".join(options.sref))
    if options.cref:
        parametres.append("--cref " + " ".join(options.cref))
    if options.version:
        parametres.append(f"--v {options.version}")
    return f"{corps} {' '.join(parametres)}"


def _chapitres_voulus(etat: EtatJobIllustration, chapitres: list[int] | None):
    return [c for c in sorted(etat.chapitres, key=lambda c: c.index) if c.scenes and (not chapitres or c.index in chapitres)]


def lister_prompts(
    etat: EtatJobIllustration, options: OptionsPrompt, chapitres: list[int] | None = None,
    fiche: FicheVisuelle | None = None,
) -> list[dict]:
    """Un prompt par scène des chapitres demandés (tous ceux qui ont des scènes si `chapitres` est vide)."""
    return [
        {"id": s.id, "chapitre": c.index, "titre_chapitre": c.titre, "titre": s.titre,
         "prompt": composer_prompt(s, options, fiche)}
        for c in _chapitres_voulus(etat, chapitres) for s in c.scenes
    ]


def exporter_markdown(
    etat: EtatJobIllustration, options: OptionsPrompt, chapitres: list[int] | None = None,
    fiche: FicheVisuelle | None = None,
) -> str:
    """
    Document Markdown à garder à côté du livre : par chapitre, chaque scène avec ses repères (lieu, personnages, action,
    dans la langue du document) et son prompt dans un bloc de code, prêt à copier. Le prompt est le seul texte en anglais.
    """
    voulus = _chapitres_voulus(etat, chapitres)
    lignes = [
        "# Prompts d'illustration (Midjourney)",
        "",
        f"<!-- toledo | scènes extraites par : {etat.modele_ollama} | export du {time.strftime('%Y-%m-%d')} -->",
        "",
        "Copie chaque bloc dans Midjourney (site ou Discord) : rien n'est envoyé automatiquement. "
        f"Ratio {options.ratio}"
        + (f", style « {_texte_sur(options.style or (fiche.style if fiche else ''))} »"
           if (options.style or (fiche.style if fiche else "")).strip() else "") + ".",
        "",
    ]
    if not voulus:
        lignes += ["*(aucune scène à exporter pour ces chapitres)*", ""]
    for c in voulus:
        lignes += [f"## Chapitre {c.index} — {_texte_sur(c.titre) or 'sans titre'}", ""]
        for s in c.scenes:
            lignes += [f"### {s.id} · {_texte_sur(s.titre)}", ""]
            reperes = [
                ("Lieu", s.lieu), ("Personnages", ", ".join(s.personnages)), ("Action", s.action), ("Ambiance", s.ambiance),
            ]
            lignes += [f"- {nom} : {_texte_sur(v)}" for nom, v in reperes if v.strip()]
            lignes += ["", "```", composer_prompt(s, options, fiche), "```", ""]
    return "\n".join(lignes).rstrip() + "\n"
