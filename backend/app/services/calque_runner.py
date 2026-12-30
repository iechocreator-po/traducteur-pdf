"""
Job de calque (épopée E17) : traduit les paragraphes d'un PDF à couche texte avec le MOTEUR EXISTANT, puis les repose
sur les pages d'origine. PDF à couche texte : services/calque.py. Scan : services/calque_scan.py (texte effacé
dans l'image).

Ce que ce module reprend du moteur de traduction, sans le recopier :
  - `translation_runner._traduire_avec_controle` : cache indexé par contenu, glossaire imposé puis vérifié, contrôle
    anti-résumé et anti-boucle, contrôle de langue, tentatives. Une seule définition de « bien traduit » ;
  - la file d'attente séquentielle (jamais en même temps qu'une traduction), la pause, l'annulation ;
  - `EtatJob` et `sauvegarder_etat` : mêmes états, même ETA, même statut honnête.

Reprise = rejeu à cache chaud, comme la traduction : rien n'est écrit tant que tous les paragraphes ne sont pas
traduits ; relancer renvoie chez Ollama seulement ce qui manque. Un paragraphe en échec n'est PAS reposé : son texte
d'origine reste lisible, et le job finit `erreur`, jamais `termine`.

Le calque n'est pas dans le registre de la Bibliothèque : son état n'est lu que par `GET /calque/statut`, qui présente
comme « en pause » un job resté `en_cours` sans job vivant (arrêt du serveur).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import uuid

import fitz

from app.api.erreurs import ErreurMetier, ollama_indisponible
from app.models.schemas import EtatJob, Langue, StatutJob
from app.services import cache_traduction, calque, calque_scan, calque_zones, metriques, nature_source, redressement
from app.services.job_manager import (
    charger_etat,
    enregistrer_job,
    est_annule,
    est_en_pause,
    job_actif,
    journaliser_erreur,
    sauvegarder_etat,
    soumettre_travail,
    supprimer_job_registre,
)
from app.services.persistance import ecrire_binaire_atomique
from app.services.translator import AppelInterrompu, OllamaIndisponible

SUFFIXE_CALQUE = "_calque"
# VRAI texte, qu'on peut retirer de la page.
NATURES_TEXTE = ("texte", "mixte")
# Pages-images : le texte s'efface dans l'image (calque_scan), la couche OCR éventuelle est ignorée.
NATURES_SCAN = ("scan", "scan_ocr", "texte_corrompu")
LANGUES_OCR = {Langue.ANGLAIS: "eng", Langue.FRANCAIS: "fra", Langue.ESPAGNOL: "spa"}
_RE_TETE_ICONES = re.compile(r"^((?:\s*⟦icône:\d+\.\d+⟧\s*)*)(.*)$", re.S)


def chemin_calque(source_path: str, modele: str) -> str:
    """`<traduction>_calque.pdf`, à côté de la traduction (même nom de base que `_mise_en_page.pdf`)."""
    from app.services.translation_runner import (
        _base_depuis_source, build_output_path, suffixe_modele, suffixe_sans_taille,
    )

    base, _ = os.path.splitext(build_output_path(source_path, modele))
    chemin = f"{base}{SUFFIXE_CALQUE}.pdf"
    if os.path.exists(chemin) or charger_etat(chemin):
        return chemin
    # Calque lancé avant que la taille du modèle entre dans le nom, sans traduction `.md` à côté.
    ancien = f"{_base_depuis_source(source_path)}_traduit_{suffixe_sans_taille(modele)}{SUFFIXE_CALQUE}.pdf"
    etat = charger_etat(ancien)
    if etat is not None and suffixe_modele(etat.modele_ollama) == suffixe_modele(modele):
        return ancien
    return chemin


def calque_impossible(message: str) -> ErreurMetier:
    return ErreurMetier(
        status_code=422, code="calque_impossible", message=message,
        remediation="Il faut un PDF lisible, et Tesseract pour un scan (brew install tesseract tesseract-lang).",
    )


def _journaliser(state: EtatJob, message: str) -> None:
    state.journal.append(f"[{time.strftime('%H:%M:%S')}] {message}")


class _Pause(Exception):
    pass


class _Annule(Exception):
    pass


def _langues_tesseract() -> set[str]:
    res = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, check=False)
    return set((res.stdout + res.stderr).split())


def _pages_choisies(nb_pages: int, pages: list[int] | None) -> list[int]:
    """Indices (à partir de 0) des pages demandées (numéros à partir de 1), dans l'ordre du document."""
    if not pages:
        return list(range(nb_pages))
    inconnues = sorted(p for p in set(pages) if p < 1 or p > nb_pages)
    if inconnues:
        raise calque_impossible(f"Page(s) absente(s) du document ({nb_pages} pages) : {inconnues}.")
    return sorted({p - 1 for p in pages})


def soumettre_calque(
    source_path: str, langue_source: Langue, langue_cible: Langue, modele: str,
    pages: list[int] | None = None, verifier_ollama: bool = True,
) -> tuple[str, str, bool]:
    """
    Point d'entrée du calque. Retourne `(job_id, chemin_sortie, deja_soumis)`.

    Refuse ce qui ne peut pas marcher AVANT toute traduction (une heure d'Ollama pour rien) : fichier qui n'est pas un
    PDF, nature sans texte à reprendre, Tesseract absent pour un scan, pages inexistantes, Ollama qui ne génère plus.
    """
    if not source_path.lower().endswith(".pdf") or not os.path.exists(source_path):
        raise calque_impossible("Le calque se fait à partir d'un fichier PDF existant.")
    nature = nature_source.analyser_nature(source_path)
    if nature is None:
        raise calque_impossible("Ce PDF ne peut pas être lu (protégé par un mot de passe ou corrompu).")
    scan = nature.type in NATURES_SCAN
    if not scan and nature.type not in NATURES_TEXTE:
        raise calque_impossible(f"Nature du document : {nature.libelle.lower()}. Il n'a pas de texte à reprendre.")
    if scan and not shutil.which("tesseract"):
        raise calque_impossible("Ce PDF est un scan et Tesseract n'est pas installé.")
    if scan and (code := LANGUES_OCR.get(langue_source, "eng")) not in _langues_tesseract():
        raise calque_impossible(f"Tesseract n'a pas la langue « {code} » : brew install tesseract-lang.")
    indices = _pages_choisies(nature.nb_pages, pages)

    sortie = chemin_calque(source_path, modele)
    existant = charger_etat(sortie)
    if existant is not None and existant.statut in (StatutJob.EN_ATTENTE, StatutJob.EN_COURS) and job_actif(existant.job_id):
        return existant.job_id, sortie, True

    if verifier_ollama:
        from app.services.translator import verifier_ollama_pret

        pret, message = verifier_ollama_pret(modele)
        if not pret:
            raise ollama_indisponible(message)

    state = EtatJob(
        job_id=str(uuid.uuid4()), chemin_pdf=source_path, chemin_sortie=sortie, langue_source=langue_source,
        langue_cible=langue_cible, modele_ollama=modele, statut=StatutJob.EN_ATTENTE, total_pages=nature.nb_pages,
        temps_debut=time.time(), extracteur_pdf="calque",
        chapitres_selectionnes=[i + 1 for i in indices] if pages else [],
        avertissements=list(nature_source.controle_traduction(nature, "pymupdf4llm")[1]),
    )
    _journaliser(state, f"Calque demandé — {len(indices)} page(s), nature : {nature.libelle.lower()}")
    enregistrer_job(state.job_id)
    sauvegarder_etat(state)
    soumettre_travail(state.job_id, lambda: _executer(state, indices, scan))
    return state.job_id, sortie, False


def _conservee(rect: fitz.Rect, page: fitz.Page, zones: list[dict]) -> bool:
    """Le centre du paragraphe est-il dans une zone « conserver » ? Les zones sont dessinées sur la page AFFICHÉE,
    le texte extrait est en coordonnées non pivotées (`/Rotate`)."""
    centre = fitz.Point((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2) * page.rotation_matrix
    return any(z["type"] == "conserver" and calque_zones.contient(z, centre.x / page.rect.width, centre.y / page.rect.height)
               for z in zones)


def _executer(state: EtatJob, indices: list[int], scan: bool = False) -> None:
    from app.services.translation_runner import _traduire_avec_controle

    sortie = state.chemin_sortie
    debut = time.time()
    compteurs = metriques.demarrer()    # noqa: F841 — le moteur y inscrit jetons et durées réels de ce passage
    doc = None
    try:
        if est_annule(state.job_id):
            raise _Annule
        state.statut = StatutJob.EN_COURS
        _journaliser(state, "Lecture des pages")
        sauvegarder_etat(state)

        doc = fitz.open(state.chemin_pdf)
        pages_doc = [doc[i] for i in indices]
        unites: list = []
        obstacles: list[list[tuple]] = [[] for _ in pages_doc]     # scan : ce qui reste en place, par page
        zones = calque_zones.lire(state.chemin_pdf)
        a_redresser = set(redressement.lire(state.chemin_pdf)) if scan else set()
        for position, page in enumerate(pages_doc):
            zones_page = zones.get(indices[position] + 1, [])
            if est_annule(state.job_id):
                raise _Annule
            if scan:
                _journaliser(state, f"Scan : lecture de la page {indices[position] + 1}")
                sauvegarder_etat(state)
                unites += calque_scan.lire_page(page, position, LANGUES_OCR.get(state.langue_source, "eng"), zones_page,
                                                redresser=indices[position] + 1 in a_redresser,
                                                obstacles=obstacles[position])
            else:
                unites += [u for u in calque.extraire_unites(page, indice_page=position)
                           if not _conservee(u.rect, page, zones_page)]
        state.total_sections = len(unites)
        state.derniere_section_completee = 0
        state.total_mots = sum(len(u.texte.split()) for u in unites)
        _journaliser(state, f"{len(unites)} paragraphe(s) à traduire")
        sauvegarder_etat(state)

        cache = cache_traduction.charger_cache(sortie)
        echecs: list[str] = []
        for n, u in enumerate(unites, start=1):
            if est_annule(state.job_id):
                raise _Annule
            if est_en_pause(state.job_id):
                raise _Pause
            if scan:
                prefixe, corps = _RE_TETE_ICONES.match(u.texte).groups()
            else:
                prefixe, corps = calque.separer_prefixe(u.texte)
            numero_page = indices[u.page] + 1
            etiquette = f"Page {numero_page}, paragraphe {n}/{len(unites)}"
            try:
                traduit = _traduire_avec_controle(corps, state, cache, etiquette)
                # Sur un scan, un texte rendu à l'identique (noms, logo) garde ses pixels d'origine.
                if not (scan and traduit.strip().casefold() == corps.strip().casefold()):
                    u.traduit = calque.recomposer(u, prefixe, corps, traduit)
                cache_traduction.sauvegarder_cache(sortie, cache)
            except (OllamaIndisponible, AppelInterrompu):
                raise
            except Exception as e:  # noqa: BLE001 — un paragraphe en échec ne doit pas arrêter les autres
                msg = f"{etiquette} : {e}"
                state.erreurs.append(msg)
                journaliser_erreur(sortie, msg)
                echecs.append(etiquette)
            state.derniere_section_completee = n
            state.mots_traduits += len(corps.split())
            state.temps_ecoule_secondes = time.time() - debut
            if n % 5 == 0 or n == len(unites):
                pace = state.temps_ecoule_secondes / n
                state.estimation_temps_total_secondes = pace * len(unites)
                sauvegarder_etat(state)

        # Pose : rien n'est écrit avant que toutes les traductions soient là.
        rapports: list[calque.Rapport] = []
        if scan:
            with fitz.open() as neuf:
                for position, page in enumerate(pages_doc):
                    de_la_page = [u for u in unites if u.page == position]
                    droit = indices[position] + 1 in a_redresser
                    if droit or any(u.traduit for u in de_la_page):
                        rapports += calque_scan.composer(neuf, page, de_la_page, redresser=droit,
                                                         zones=zones.get(indices[position] + 1),
                                                         obstacles=obstacles[position])
                    else:
                        neuf.insert_pdf(doc, from_page=page.number, to_page=page.number)
                neuf.subset_fonts()
                ecrire_binaire_atomique(sortie, neuf.tobytes(garbage=3, deflate=True))
            if unites:
                state.avertissements.append(
                    "Scan : texte effacé dans l'image et reposé en Times New Roman. Vérifiez les illustrations et les tableaux.")
        else:
            for position, page in enumerate(pages_doc):
                rapports += calque.appliquer(page, [u for u in unites if u.page == position])
            if len(indices) != len(doc):
                doc.select(indices)      # seules les pages demandées sont écrites
            ecrire_binaire_atomique(sortie, doc.tobytes(garbage=3, deflate=True))

        if not unites:      # ne pas laisser croire à une traduction
            state.avertissements.append("Aucun paragraphe lisible : le PDF produit est la page d'origine, rien n'est traduit.")

        reduits = [r for r in rapports if r.taille < 0.8 * r.taille_origine]
        deborde = [r for r in rapports if not r.tient]
        if reduits:
            state.avertissements.append(f"{len(reduits)} paragraphe(s) réduit(s) de plus de 20 % pour tenir dans leur cadre.")
        if deborde:
            state.avertissements.append(
                f"{len(deborde)} paragraphe(s) ne tiennent pas même à demi-taille et débordent (page(s) "
                f"{sorted({indices[r.page] + 1 for r in deborde})}).")
        if any(r.polices_de_repli for r in rapports):
            state.avertissements.append("Polices système absentes : texte posé avec les polices de base du PDF.")
        if echecs:
            state.statut = StatutJob.ERREUR
            _journaliser(state, f"{len(echecs)} paragraphe(s) non traduits, laissés en langue d'origine — relancer pour les refaire")
        else:
            state.statut = StatutJob.TERMINE
            _journaliser(state, "Calque terminé")
        state.temps_ecoule_secondes = time.time() - debut
        sauvegarder_etat(state)
    except _Pause:
        state.statut = StatutJob.EN_PAUSE
        _journaliser(state, f"Mise en pause — {state.derniere_section_completee}/{state.total_sections} paragraphes")
        sauvegarder_etat(state)
    except (_Annule, AppelInterrompu):
        state.statut = StatutJob.EN_PAUSE if est_en_pause(state.job_id) else StatutJob.ANNULE
        _journaliser(state, "Interrompu")
        sauvegarder_etat(state)
    except OllamaIndisponible as e:
        state.statut = StatutJob.ERREUR
        state.erreurs.append(f"Ollama indisponible : {e}")
        _journaliser(state, f"Ollama indisponible — relancer pour reprendre : {e}")
        sauvegarder_etat(state)
    except Exception as e:  # noqa: BLE001
        state.statut = StatutJob.ERREUR
        state.erreurs.append(f"Erreur fatale du calque : {e}")
        journaliser_erreur(sortie, f"Erreur fatale : {e}")
        _journaliser(state, f"Erreur fatale : {e}")
        sauvegarder_etat(state)
    finally:
        if doc is not None:
            doc.close()
        metriques.terminer()
        supprimer_job_registre(state.job_id)


def lire_statut(chemin_sortie: str) -> EtatJob | None:
    """État du calque. Un job `en_cours` ou `en_attente` sans job vivant (serveur arrêté) est présenté en pause."""
    etat = charger_etat(chemin_sortie)
    if etat is not None and etat.statut in (StatutJob.EN_COURS, StatutJob.EN_ATTENTE) and not job_actif(etat.job_id):
        etat.statut = StatutJob.EN_PAUSE
    return etat
