"""
Job d'extraction des scènes illustrables (épopée E16, #615) : pour chaque chapitre TRADUIT sélectionné, découpe le texte
en sections, demande au modèle les scènes de chacune (`illustration.extraire_scenes`) et les réunit.

Même cycle de vie que la fiche d'étude (`study_runner.py`) : file d'attente unique (jamais en même temps qu'une
traduction), état persisté à côté du document, pause et annulation entre deux sections, récupération au démarrage
(`recuperation.recuperer_jobs_illustration`). Un chapitre n'est écrit que si TOUTES ses sections ont réussi : jamais
un chapitre à moitié analysé, comme la traduction (piège 8).

L'état est LE fichier `<sortie sans .md>.scenes.json`, un par traduction. Il porte le modèle et la langue du passage.
"""

import os
import time
import uuid

from app.services.illustration_images import mettre_de_cote
from app.config.settings import ETUDE_CONDENSE_CHUNK
from app.models.schemas import EtatJobIllustration, IllustrationChapitre, StatutJob
from app.services import metriques
from app.services.illustration import extraire_scenes
from app.services.job_manager import (
    charger_etat,
    enregistrer_job,
    est_annule,
    est_en_pause,
    soumettre_travail,
    supprimer_job_registre,
)
from app.services.ollama_client import ModeleCloudNonAutorise
from app.services.pdf_extractor import chapitres_avec_contenu, decouper_en_chunks
from app.services.persistance import ecrire_texte_atomique


class AnnulationDemandee(Exception):
    """Levée quand l'annulation du job est demandée pendant l'extraction."""


class PauseDemandee(Exception):
    """Levée quand la mise en pause du job est demandée pendant l'extraction."""


def chemin_etat(chemin_sortie: str) -> str:
    base, _ = os.path.splitext(chemin_sortie)
    return f"{base}.scenes.json"


def sauvegarder_etat(etat: EtatJobIllustration) -> None:
    """Écriture atomique (piège 6) : l'état contient tout le travail."""
    ecrire_texte_atomique(chemin_etat(etat.chemin_sortie), etat.model_dump_json(indent=2))


def charger_etat_illustration(chemin: str) -> EtatJobIllustration | None:
    try:
        with open(chemin, "r", encoding="utf-8") as f:
            return EtatJobIllustration.model_validate_json(f.read())
    except Exception:
        return None


def lire_statut_illustration(chemin_sortie: str) -> EtatJobIllustration | None:
    return charger_etat_illustration(chemin_etat(chemin_sortie))


def _journaliser(etat: EtatJobIllustration, message: str) -> None:
    etat.journal.append(f"[{time.strftime('%H:%M:%S')}] {message}")


def _verifier_interruption(etat: EtatJobIllustration) -> None:
    if est_annule(etat.job_id):
        raise AnnulationDemandee
    if est_en_pause(etat.job_id):
        raise PauseDemandee


# ── Planification ─────────────────────────────────────────────────────────────

def chapitres_traduits_entiers(chemin_sortie: str) -> tuple[set[int], str, str]:
    """
    (index des chapitres entièrement traduits, langue de la traduction, modèle de traduction).

    Lu sur l'ÉTAT de la traduction, jamais sur le texte : un chapitre est entièrement traduit s'il est dans
    `chapitres_traduits` (bloc écrit) ou `chapitres_couverts` (inclus dans un bloc) et pas dans `chapitres_echoues`.
    Illustrer un chapitre à moitié traduit ou resté en langue d'origine donnerait des scènes sur un texte trompeur.
    """
    etat = charger_etat(chemin_sortie)
    if etat is None:
        raise ValueError("État de la traduction introuvable : ce document n'a pas été traduit par toledo.")
    faits = (set(etat.chapitres_traduits) | set(etat.chapitres_couverts)) - set(etat.chapitres_echoues)
    return faits, etat.langue_cible.value, etat.modele_ollama


def planifier_illustration(
    chemin_sortie: str, chapitres_selectionnes: list[int], modele: str = "", regenerer: bool = False,
) -> tuple[EtatJobIllustration, dict[int, list[str]]]:
    """
    Décide, chapitre par chapitre, ce qu'un passage doit analyser — sans rien lancer ni écrire.

    Retourne l'état initial (chapitres, `total_etapes` = sections à envoyer au modèle) et, par chapitre à faire, ses
    sections de texte. Un chapitre déjà analysé est gardé tel quel, sauf `regenerer`. Une analyse en pause reprend ses
    chapitres restants. `ValueError` si un chapitre n'est pas entièrement traduit, est inconnu ou si un passage est déjà
    en cours (messages affichés tels quels).
    """
    if not chapitres_selectionnes:
        raise ValueError("Choisis au moins un chapitre à illustrer.")
    traduits, langue, modele_traduction = chapitres_traduits_entiers(chemin_sortie)
    non_traduits = [i for i in chapitres_selectionnes if i not in traduits]
    if non_traduits:
        raise ValueError(
            f"Chapitre(s) pas entièrement traduit(s) : {sorted(non_traduits)}. Traduis-les d'abord ; "
            "on n'illustre pas un texte à moitié traduit."
        )

    existant = lire_statut_illustration(chemin_sortie)
    if existant is not None and existant.statut in (StatutJob.EN_COURS, StatutJob.EN_ATTENTE):
        raise ValueError("Une extraction de scènes est déjà en cours pour ce document : attends sa fin ou mets-la en pause.")
    reprise = existant is not None and existant.statut == StatutJob.EN_PAUSE

    par_index = {c["index"]: c for c in chapitres_avec_contenu(chemin_sortie)}
    introuvables = [i for i in chapitres_selectionnes if i not in par_index]
    if introuvables:
        raise ValueError(f"Chapitre(s) introuvable(s) dans le document traduit : {sorted(introuvables)}")

    chapitres: dict[int, IllustrationChapitre] = {}
    for c in (existant.chapitres if existant else []):
        copie = c.model_copy(deep=True)
        copie.a_faire = copie.a_faire if reprise else False
        chapitres[c.index] = copie
    for i in chapitres_selectionnes:
        chap = chapitres.get(i) or IllustrationChapitre(index=i, titre=par_index[i]["titre"])
        if regenerer or not chap.analyse:
            chap.a_faire = True
        chapitres[i] = chap

    sections: dict[int, list[str]] = {}
    for chap in chapitres.values():
        if not chap.a_faire:
            continue
        contenu = par_index.get(chap.index, {}).get("contenu", "")
        sections[chap.index] = decouper_en_chunks(contenu, taille_max=ETUDE_CONDENSE_CHUNK) if contenu.strip() else []

    etat = EtatJobIllustration(
        job_id=str(uuid.uuid4()),
        chemin_sortie=chemin_sortie,
        modele_ollama=modele or modele_traduction,
        langue=langue,
        statut=StatutJob.EN_ATTENTE,
        chapitres=sorted(chapitres.values(), key=lambda c: c.index),
        total_etapes=sum(len(s) for s in sections.values()),
    )
    return etat, sections


def demarrer_illustration(
    chemin_sortie: str, chapitres_selectionnes: list[int], modele: str = "", regenerer: bool = False,
) -> EtatJobIllustration:
    """
    Enfile l'extraction des scènes et retourne son état initial. S'il n'y a rien à faire (tout est déjà analysé),
    rien n'est enfilé ni écrit : l'état retourné a `total_etapes == 0` et le statut `termine`.
    """
    etat, sections = planifier_illustration(chemin_sortie, chapitres_selectionnes, modele, regenerer)
    if not any(c.a_faire for c in etat.chapitres):
        etat.statut = StatutJob.TERMINE
        return etat
    etat.temps_debut = time.time()
    _journaliser(
        etat,
        f"Scènes : {sum(1 for c in etat.chapitres if c.a_faire)} chapitre(s) à analyser, "
        f"{etat.total_etapes} section(s){', régénération' if regenerer else ''}",
    )
    _journaliser(etat, "Job ajouté à la file d'attente")
    sauvegarder_etat(etat)
    enregistrer_job(etat.job_id)
    soumettre_travail(etat.job_id, lambda: _executer_illustration(etat, sections))
    return etat


# ── Exécution ─────────────────────────────────────────────────────────────────

def _numeroter(chap: IllustrationChapitre) -> None:
    for n, scene in enumerate(chap.scenes, start=1):
        scene.id = f"{chap.index}-{n}"


def _executer_illustration(etat: EtatJobIllustration, sections: dict[int, list[str]]) -> None:
    """Exécuté par le worker de la file. Vérifie pause et annulation avant chaque section."""
    if est_annule(etat.job_id):
        etat.statut = StatutJob.ANNULE
        _journaliser(etat, "Job annulé avant démarrage")
        sauvegarder_etat(etat)
        supprimer_job_registre(etat.job_id)
        return

    etat.statut = StatutJob.EN_COURS
    _journaliser(etat, "Démarrage de l'extraction des scènes")
    sauvegarder_etat(etat)
    debut_session = time.time()
    metriques.demarrer()
    traites = {c.index for c in etat.chapitres if c.a_faire}
    etat.echecs_passage = []

    try:
        for chap in sorted(etat.chapitres, key=lambda c: c.index):
            if not chap.a_faire:
                continue
            morceaux = sections.get(chap.index, [])
            if not morceaux:
                chap.etape, chap.a_faire = "erreur", False
                etat.echecs_passage.append(chap.index)
                msg = f"Chapitre {chap.index} ({chap.titre}) : texte introuvable dans le document traduit"
                etat.erreurs.append(msg)
                _journaliser(etat, msg)
                sauvegarder_etat(etat)
                continue
            try:
                chap.etape = "scenes"
                sauvegarder_etat(etat)
                trouvees = []
                for k, morceau in enumerate(morceaux, start=1):
                    _verifier_interruption(etat)
                    scenes = extraire_scenes(morceau, etat.modele_ollama, etat.langue)
                    trouvees.extend(scenes)
                    etat.etapes_completees += 1
                    _journaliser(etat, f"Chapitre {chap.index} : section {k}/{len(morceaux)}, {len(scenes)} scène(s)")
                    sauvegarder_etat(etat)
                # Toutes les sections ont réussi : le chapitre s'écrit d'un bloc.
                anciennes = mettre_de_cote(etat.chemin_sortie, chap.index)
                if anciennes:
                    _journaliser(etat, f"Chapitre {chap.index} : {anciennes} ancienne(s) image(s) mise(s) de côté")
                chap.scenes = trouvees
                _numeroter(chap)
                chap.analyse, chap.a_faire, chap.etape = True, False, "termine"
                _journaliser(etat, f"Chapitre {chap.index} ({chap.titre}) : {len(chap.scenes)} scène(s)")
            except (AnnulationDemandee, PauseDemandee, ModeleCloudNonAutorise):
                raise
            except Exception as e:  # noqa: BLE001 — local au chapitre : les scènes déjà gardées restent affichées
                chap.etape, chap.a_faire = "erreur", False
                etat.echecs_passage.append(chap.index)
                msg = f"Chapitre {chap.index} ({chap.titre}) : {e}"
                etat.erreurs.append(msg)
                _journaliser(etat, msg)
            etat.temps_ecoule_secondes += time.time() - debut_session
            debut_session = time.time()
            sauvegarder_etat(etat)

        # Le statut juge CE passage : tout ce qu'il a traité a échoué → erreur (jamais « terminé » sur un échec total).
        etat.statut = StatutJob.ERREUR if traites and set(etat.echecs_passage) >= traites else StatutJob.TERMINE
        _journaliser(etat, f"Extraction terminée — {len(etat.echecs_passage)} chapitre(s) en erreur")
        sauvegarder_etat(etat)
    except AnnulationDemandee:
        etat.temps_ecoule_secondes += time.time() - debut_session
        etat.statut = StatutJob.ANNULE
        _journaliser(etat, f"Annulation — étape {etat.etapes_completees}/{etat.total_etapes}")
        sauvegarder_etat(etat)
    except PauseDemandee:
        etat.temps_ecoule_secondes += time.time() - debut_session
        etat.statut = StatutJob.EN_PAUSE
        _journaliser(etat, f"Mise en pause — étape {etat.etapes_completees}/{etat.total_etapes}")
        sauvegarder_etat(etat)
    except Exception as e:  # noqa: BLE001 — fatal pour le job (dont un modèle cloud sans consentement)
        etat.temps_ecoule_secondes += time.time() - debut_session
        etat.statut = StatutJob.ERREUR
        etat.erreurs.append(f"Erreur fatale du job : {e}")
        _journaliser(etat, f"Erreur fatale : {e}")
        sauvegarder_etat(etat)
    finally:
        metriques.terminer()
        supprimer_job_registre(etat.job_id)
