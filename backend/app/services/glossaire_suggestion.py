"""
Propositions de glossaire par l'IA locale et contexte d'occurrence (épopée E18).

L'IA lit le document par extraits et propose des termes ; un filtre déterministe ne garde que ceux qui sont
réellement dans le texte, au moins OCCURRENCES_MIN fois, et que ni le glossaire du document, ni le général, ni les
termes déjà écartés ne connaissent. Tout ce qui reste est ajouté « à valider » : rien n'est appliqué sans accord.
"""

from __future__ import annotations

import glob
import os
import re
from app.services.balises import TAG_IMAGE
from app.services.pdf_extractor import converti_a_jour
import uuid
from functools import lru_cache

import fitz
from pydantic import BaseModel

from app.services import glossaire, glossaire_document, metriques
from app.services.etude import ReponseJsonInvalide, _generer_valide
from app.services.job_manager import (
    enregistrer_job,
    est_annule,
    soumettre_travail,
    supprimer_job_registre,
)

TAILLE_EXTRAIT = 6000
OCCURRENCES_MIN = 2
PROPOSITIONS_MAX = 40
MOTS_MAX = 5
PLAFOND_REPONSE = 2048
# Sous ce nombre de caractères, le PDF n'a pas de couche texte exploitable : on lit sa conversion Markdown.
TEXTE_MIN = 200


class TexteIndisponible(ValueError):
    """Le document n'a pas de texte lisible (scan jamais converti)."""


# ── Texte du document ────────────────────────────────────────────────────────

def _aplatir(texte: str) -> str:
    """Césures recollées et retours à la ligne effacés : « Alpha\\nComplex » est une occurrence."""
    return " ".join(re.sub(r"(\w)-\n(\w)", r"\1\2", texte).split())


@lru_cache(maxsize=4)
def _pages(chemin: str, _mtime: float) -> tuple[tuple[int | None, str], ...]:
    """((page ou None, texte), …). `_mtime` invalide le cache quand le fichier change."""
    if chemin.lower().endswith(".pdf"):
        with fitz.open(chemin) as doc:
            return tuple((n, _aplatir(page.get_text())) for n, page in enumerate(doc, start=1))
    with open(chemin, encoding="utf-8", errors="replace") as f:
        brut = f.read()
    brut = re.sub(r"<!--.*?-->|" + TAG_IMAGE, " ", brut, flags=re.DOTALL)
    return ((None, _aplatir(brut)),)


def pages_du_document(chemin_source: str) -> tuple[tuple[int | None, str], ...]:
    try:
        pages = _pages(chemin_source, os.path.getmtime(chemin_source))
        if sum(len(t) for _, t in pages) >= TEXTE_MIN or not chemin_source.lower().endswith(".pdf"):
            return pages
        base = os.path.splitext(chemin_source)[0]
        convertis = sorted((c for c in glob.glob(f"{glob.escape(base)}_converti_*.md")
                            if converti_a_jour(c, chemin_source)), key=os.path.getmtime)
        if convertis:
            return _pages(convertis[-1], os.path.getmtime(convertis[-1]))
    except Exception as e:  # noqa: BLE001 — fichier absent, protégé, corrompu
        raise TexteIndisponible(f"Document illisible : {e}") from e
    raise TexteIndisponible("Ce document n'a pas de texte à lire : convertissez-le d'abord (scan).")


def compter(termes: list[str], chemin_source: str) -> dict[str, int | None]:
    """Occurrences de chaque terme dans le document ; None (« — ») quand le texte n'est pas lisible."""
    try:
        textes = [t for _, t in pages_du_document(chemin_source)]
    except TexteIndisponible:
        return {t: None for t in termes}
    tout = " ".join(textes)
    return {t: len(glossaire._motif(t).findall(tout)) for t in termes}


def occurrences(chemin_source: str, terme: str, maximum: int = 5) -> list[dict]:
    """Extraits autour du terme, au plus un par page tant qu'il reste d'autres pages."""
    motif = glossaire._motif(terme)
    premiers, autres = [], []
    for page, texte in pages_du_document(chemin_source):
        for i, m in enumerate(motif.finditer(texte)):
            avant = texte[max(0, m.start() - 70):m.start()]
            apres = texte[m.end():m.end() + 70]
            (premiers if i == 0 else autres).append(
                {"page": page, "avant": avant, "terme": m.group(0), "apres": apres})
            if len(premiers) >= maximum or len(autres) >= maximum:
                break
        if len(premiers) >= maximum:
            break
    return (premiers + autres)[:maximum]


# ── Propositions de l'IA ─────────────────────────────────────────────────────

class _Proposition(BaseModel):
    terme: str
    traduction: str | None = None
    type: str | None = None


class _Reponse(BaseModel):
    termes: list[_Proposition]


def consigne(langue_source: str, langue_cible: str) -> str:
    return (
        f"Tu prépares le glossaire d'un traducteur qui traduit un document du {langue_source} vers le {langue_cible}.\n"
        "Relève dans l'extrait les seuls termes qui demandent une règle constante d'un bout à l'autre du document :\n"
        "- noms propres (personnages, lieux, organisations, produits, titres d'oeuvres) et sigles : traduction vide, "
        "le terme est gardé tel quel ;\n"
        "- termes techniques ou de jeu (composants, règles, fonctions, concepts propres au document) : propose la "
        f"traduction en {langue_cible} à employer partout.\n"
        "Ignore les mots courants, les phrases, les nombres. Recopie chaque terme EXACTEMENT comme dans l'extrait, "
        "au singulier si possible. 12 termes au plus. Aucun terme n'est une réponse valable.\n"
        'Réponds uniquement en JSON : {"termes": [{"terme": "…", "traduction": "…" ou "", '
        '"type": "nom_propre" | "sigle" | "terme_jeu"}]}'
    )


def decouper(texte: str, taille: int = TAILLE_EXTRAIT) -> list[str]:
    """Extraits d'environ `taille` caractères, coupés à une fin de phrase ou à défaut entre deux mots."""
    extraits = []
    while len(texte) > taille:
        coupe = max(texte.rfind(". ", 0, taille) + 1, 0)
        if coupe < taille // 2:
            coupe = texte.rfind(" ", 0, taille)
        if coupe <= 0:
            coupe = taille
        extraits.append(texte[:coupe].strip())
        texte = texte[coupe:].strip()
    if texte.strip():
        extraits.append(texte.strip())
    return extraits


def filtrer(candidats: list[dict], texte: str, connus: list[str]) -> list[dict]:
    """
    Garde ce qui est vérifiable : présent au moins OCCURRENCES_MIN fois, court, inconnu jusqu'ici. Singulier et
    pluriel comptent pour un. Les plus fréquents d'abord, PROPOSITIONS_MAX au plus.
    """
    def racine(t: str) -> str:
        return re.sub(r"s\b", "", glossaire_document.cle(t))

    vus = {racine(c) for c in connus}
    retenus = []
    for c in candidats:
        source = " ".join(str(c.get("source") or "").split()).strip(" .,;:!?\"'«»()")
        if not (2 <= len(source) <= 60 and len(source.split()) <= MOTS_MAX and re.search(r"[^\W\d_]", source)):
            continue
        # Au singulier quand le texte l'emploie : « Troubleshooters » ne reconnaîtrait pas « Troubleshooter ».
        if source[-1] in "sS" and len(source) > 3 and re.search(rf"(?<!\w){re.escape(source[:-1])}(?!\w)", texte, re.I):
            source = source[:-1]
        if racine(source) in vus:
            continue
        trouves = glossaire._motif(source).findall(texte)
        if len(trouves) < OCCURRENCES_MIN:
            continue
        vus.add(racine(source))
        cible = c.get("cible")
        if cible and glossaire.SEPARATEUR in cible:
            cible = None
        retenus.append((len(trouves), {**c, "source": source, "cible": cible}))
    retenus.sort(key=lambda r: -r[0])
    return [c for _, c in retenus[:PROPOSITIONS_MAX]]


# Une génération par document. En mémoire : un redémarrage l'oublie, les propositions déjà écrites restent.
_etats: dict[str, dict] = {}


def etat(chemin_source: str) -> dict | None:
    e = _etats.get(glossaire_document.chemin_glossaire(chemin_source))
    return {k: v for k, v in e.items() if k != "job_id"} if e else None


def chemins_actifs() -> list[str]:
    """Glossaires (rangés à côté de leur document) dont la génération attend ou tourne."""
    return [c for c, e in list(_etats.items()) if e["statut"] in ("en_attente", "en_cours")]


def annuler(chemin_source: str) -> bool:
    from app.services.job_manager import demander_annulation

    e = _etats.get(glossaire_document.chemin_glossaire(chemin_source))
    return bool(e and demander_annulation(e["job_id"]))


def lancer(chemin_source: str, modele: str, langue_source: str, langue_cible: str) -> dict:
    """Met la génération dans la file commune (jamais en même temps qu'une traduction)."""
    chemin = glossaire_document.chemin_glossaire(chemin_source)
    en_cours = _etats.get(chemin)
    if en_cours and en_cours["statut"] in ("en_attente", "en_cours"):
        return etat(chemin_source)
    texte = " ".join(t for _, t in pages_du_document(chemin_source))     # refus immédiat d'un scan
    extraits = decouper(texte)
    job_id = str(uuid.uuid4())
    _etats[chemin] = {"job_id": job_id, "statut": "en_attente", "fait": 0, "total": len(extraits),
                      "ajoutes": None, "echecs": 0, "message": None}
    enregistrer_job(job_id)
    soumettre_travail(job_id, lambda: _executer(chemin_source, texte, extraits, modele, langue_source,
                                                langue_cible, _etats[chemin]))
    return etat(chemin_source)


def _executer(chemin_source: str, texte: str, extraits: list[str], modele: str,
              langue_source: str, langue_cible: str, suivi: dict) -> None:
    metriques.demarrer()
    candidats: list[dict] = []
    try:
        suivi["statut"] = "en_cours"
        systeme = consigne(langue_source, langue_cible)
        for extrait in extraits:
            if est_annule(suivi["job_id"]):
                break
            try:
                reponse = _generer_valide(modele, systeme, f"<texte>\n{extrait}\n</texte>", _Reponse,
                                          plafond=PLAFOND_REPONSE)
                candidats += [{"source": p.terme, "cible": p.traduction, "type": p.type} for p in reponse.termes]
            except ReponseJsonInvalide as e:
                suivi["echecs"] += 1
                suivi["message"] = str(e)
            suivi["fait"] += 1

        if suivi["echecs"] == len(extraits):
            suivi["statut"] = "erreur"
            return
        donnees = glossaire_document.charger(chemin_source)
        connus = ([t["source"] for t in donnees["termes"]] + donnees["ecartes"]
                  + [h["source"] for h in glossaire_document.herites()])
        suivi["ajoutes"] = glossaire_document.ajouter_propositions(
            chemin_source, filtrer(candidats, texte, connus), langue_source, langue_cible)
        suivi["statut"] = "annule" if est_annule(suivi["job_id"]) else "termine"
    except Exception as e:  # noqa: BLE001 — Ollama arrêté, modèle absent, cloud refusé
        suivi["statut"] = "erreur"
        suivi["message"] = str(e)
    finally:
        metriques.terminer()
        supprimer_job_registre(suivi["job_id"])
