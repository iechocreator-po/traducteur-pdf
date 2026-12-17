"""
Fiche visuelle d'un document (épopée E16, #616) : ce qui reste identique d'une image à l'autre.

Pourquoi : chaque scène est extraite séparément, donc « Maëlle » devient « a tall woman in a grey coat » dans une scène et
« a young girl » dans la suivante. La fiche fixe, par document, une description d'apparence pour chaque personnage et
chaque lieu récurrent, et un style par défaut ; `illustration_prompts.composer_prompt` l'ajoute au prompt des scènes où
ils apparaissent. Les descriptions s'écrivent en ANGLAIS (elles entrent telles quelles dans le prompt d'image).

Stockage : `<sortie sans .md>.fiche_visuelle.json`, à côté de la traduction, écriture atomique. Aucun appel au modèle : la
fiche est saisie par l'utilisateur, les noms sont seulement SUGGÉRÉS d'après les scènes déjà extraites.
"""

import os
import unicodedata

from pydantic import BaseModel, Field

from app.models.schemas import EtatJobIllustration
from app.services.persistance import ecrire_texte_atomique, lire_json_tolerant

MAX_ENTREES = 50


class EntreeFiche(BaseModel):
    nom: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)


class FicheVisuelle(BaseModel):
    style: str = Field(default="", max_length=300)        # précisions libres, ajoutées au préréglage
    style_id: str = Field(default="", max_length=30)      # préréglage (illustration_styles), un seul par document
    graine: int | None = Field(default=None, ge=0, lt=2**48)  # tirage du document ; None = dérivé du nom
    personnages: list[EntreeFiche] = Field(default_factory=list, max_length=MAX_ENTREES)
    lieux: list[EntreeFiche] = Field(default_factory=list, max_length=MAX_ENTREES)


def cle_nom(nom: str) -> str:
    """Comparaison de noms tolérante : casse et accents ignorés (« Maëlle » = « maelle »)."""
    sans_accent = unicodedata.normalize("NFKD", nom or "")
    return "".join(c for c in sans_accent if not unicodedata.combining(c)).casefold().strip()


def chemin_fiche(chemin_sortie: str) -> str:
    base, _ = os.path.splitext(chemin_sortie)
    return f"{base}.fiche_visuelle.json"


def charger_fiche(chemin_sortie: str) -> FicheVisuelle:
    """La fiche enregistrée, ou une fiche vide : un fichier absent ou abîmé n'empêche jamais de composer un prompt."""
    brut = lire_json_tolerant(chemin_fiche(chemin_sortie))
    try:
        return FicheVisuelle.model_validate(brut) if isinstance(brut, dict) else FicheVisuelle()
    except Exception:
        return FicheVisuelle()


def enregistrer_fiche(chemin_sortie: str, fiche: FicheVisuelle) -> FicheVisuelle:
    ecrire_texte_atomique(chemin_fiche(chemin_sortie), fiche.model_dump_json(indent=2))
    return fiche


def noms_suggeres(etat: EtatJobIllustration | None, fiche: FicheVisuelle) -> dict[str, list[str]]:
    """Personnages et lieux des scènes extraites qui ne sont pas encore dans la fiche, dans l'ordre d'apparition."""
    if etat is None:
        return {"personnages": [], "lieux": []}
    connus_p = {cle_nom(e.nom) for e in fiche.personnages}
    connus_l = {cle_nom(e.nom) for e in fiche.lieux}
    perso: dict[str, str] = {}
    lieux: dict[str, str] = {}
    for chap in sorted(etat.chapitres, key=lambda c: c.index):
        for s in chap.scenes:
            for p in s.personnages:
                if cle_nom(p) and cle_nom(p) not in connus_p:
                    perso.setdefault(cle_nom(p), p.strip())
            if cle_nom(s.lieu) and cle_nom(s.lieu) not in connus_l:
                lieux.setdefault(cle_nom(s.lieu), s.lieu.strip())
    return {"personnages": list(perso.values()), "lieux": list(lieux.values())}
