"""
Orchestre un job complet de traduction de PDF/Markdown, exécuté par le worker
unique de la file d'attente (un seul job à la fois pour ne pas saturer Ollama).

Moteur UNIFIÉ (2026-07-18) : il n'existe plus qu'un seul chemin d'exécution.
Un document est TOUJOURS traité comme une liste ordonnée de chapitres :
- s'il a des titres `#`, ce sont ses chapitres (signets PDF ou titres Markdown) ;
- s'il n'en a pas, on fabrique un **chapitre implicite** « Document entier »
  couvrant tout le texte.

Propriétés clés (voir aussi le CLAUDE.md du produit) :
- **Progression au grain du sous-morceau** : chaque chapitre est sous-découpé,
  et `derniere_section_completee` avance à CHAQUE sous-morceau — la barre ne
  reste jamais figée pendant un gros chapitre.
- **Chapitre = unité atomique d'écriture** : un chapitre n'est écrit dans la
  sortie que si TOUS ses sous-morceaux réussissent ; sinon rien n'est écrit et
  le chapitre reste re-sélectionnable (aucun trou au milieu du fichier).
- **Reprise = rejeu à cache chaud** : le cache (`cache_traduction.py`) est
  indexé par CONTENU et ne contient jamais les sous-morceaux échoués. Rejouer
  un chapitre fait revenir instantanément le bon travail et n'envoie chez
  Ollama que les trous. La reprise « additive » (poursuivre de nouveaux
  chapitres une autre fois) exclut simplement ceux déjà dans `chapitres_traduits`.
- **Statut honnête** : un job avec ≥1 chapitre en échec finit `erreur`, jamais
  `termine`. `OllamaIndisponible` arrête proprement le job en `erreur` (donc
  reprenable), sans brûler les chapitres restants en placeholders.
"""

import datetime
import glob as _glob
import hashlib
import json
import os
import re
import time
import uuid

from app.models.schemas import EtatJob, StatutJob, Langue
from app.config.settings import (
    CHAPITRE_SOUS_CHUNK_TAILLE_MAX,
    RATIO_TRADUCTION_SUSPECT,
    RATIO_TRADUCTION_MAX,
    CONTROLE_QUALITE_LONGUEUR_MIN,
)
from app.services.pdf_extractor import (
    extraire_toc_pdf,
    decouper_en_chunks,
    compter_pages,
    extraire_urls,
    chapitres_avec_contenu,
)
from app.services.translator import (
    entrees_deplacees,
    gras_en_trop,
    marqueurs_perdus,
    restaurer_structure,
    ReponseCoupee,
    traduire_texte,
    OllamaIndisponible,
    AppelInterrompu,
)
from app.services import (
    cache_traduction, controle_langue, glossaire, glossaire_document, metriques, stats, store,
)
from app.services.controle_langue import MARQUE_NON_TRADUIT
from app.services.persistance import ecrire_texte_atomique, empreinte_fichier
from app.services.job_manager import (
    sauvegarder_etat,
    charger_etat,
    enregistrer_job,
    est_en_pause,
    est_annule,
    soumettre_travail,
    supprimer_job_registre,
    journaliser_erreur,
)

# Estimation initiale (avant toute mesure réelle) du temps de traduction d'un
# sous-morceau (~CHAPITRE_SOUS_CHUNK_TAILLE_MAX caractères). Volontairement
# prudent : mieux vaut surestimer un peu que promettre 40 min pour un livre qui
# en prend des heures. L'ETA affichée est recalculée depuis le débit RÉEL dès le
# 1er morceau traduit — cette constante ne sert donc qu'avant le démarrage.
SECONDES_PAR_CHUNK_ESTIME = 20

# Statuts depuis lesquels une reprise (resume=true) est acceptée. ANNULE et
# ERREUR y figurent : une sortie propre (aucun placeholder) jusqu'aux chapitres
# terminés permet de reprendre là où on en était. EN_ATTENTE aussi : un état resté
# en file sans job vivant (le cas actif est refusé par soumettre_traduction) partait
# sinon dans la branche « neuf », qui réécrit l'en-tête et efface la traduction.
STATUTS_REPRENABLES = (
    StatutJob.EN_ATTENTE,
    StatutJob.EN_PAUSE,
    StatutJob.EN_COURS,
    StatutJob.ERREUR,
    StatutJob.ANNULE,
)


class SelectionInvalide(ValueError):
    """Chapitres demandés vides ou absents du document (422 côté API)."""


def _verifier_selection(chapitres_selectionnes: list[int] | None, tous_index: set[int]) -> None:
    if chapitres_selectionnes is None:
        return
    if not chapitres_selectionnes:
        raise SelectionInvalide("Aucun chapitre choisi : omettez la sélection pour traduire tout le document.")
    inconnus = sorted(set(chapitres_selectionnes) - tous_index)
    if inconnus:
        raise SelectionInvalide(f"Chapitre(s) absent(s) du document : {inconnus}.")


def verifier_selection_document(source_path: str, extracteur: str, chapitres_selectionnes: list[int] | None) -> None:
    """Même contrôle que le lancement, pour une planification (piège 11 : valider à la création, pas la nuit)."""
    if chapitres_selectionnes is None:
        return
    tous_chapitres, implicite = _chapitres_ou_implicite(source_path, extracteur)
    _controler_choix(source_path, tous_chapitres, implicite, chapitres_selectionnes)


def _controler_choix(source_path: str, chapitres: list[dict], implicite: bool,
                     selection: list[int] | None) -> list[int] | None:
    """
    La sélection à suivre (None = tout le document), ou `SelectionInvalide`. Quand aucun signet du PDF ne se
    retrouve dans le texte, le moteur n'a qu'un « Document entier » alors que la liste montre les signets : un choix
    partiel traduirait tout sans le dire. Tous les signets cochés valent le document entier.
    """
    if implicite and selection and source_path.lower().endswith(".pdf"):
        signets = {s["index"] for s in extraire_toc_pdf(source_path) or []}
        if len(signets) > 1:
            if set(selection) >= signets:
                return None
            raise SelectionInvalide(
                "Les chapitres des signets n'ont pas été retrouvés dans le texte : cochez-les tous pour traduire "
                "le document en entier."
            )
    _verifier_selection(selection, {c["index"] for c in chapitres})
    choisis = [c for c in chapitres if c["index"] in set(selection or [])]
    if choisis and not any(c["contenu"].strip() for c in choisis):
        raise SelectionInvalide(
            "Le texte des chapitres choisis n'a pas été retrouvé dans le document : traduisez-le en entier."
        )
    return selection


class AnnulationDemandee(Exception):
    """Levée quand l'annulation du job est demandée pendant la traduction."""


def _base_depuis_source(chemin: str) -> str:
    """Calcule la base commune d'un PDF ou d'un fichier _converti_xx.md."""
    base, _ = os.path.splitext(chemin)
    # Retire le suffixe _converti_xx généré lors de la conversion
    base = re.sub(r"_converti_[a-z]{0,4}$", "", base)
    return base


def suffixe_modele(modele: str) -> str:
    """
    Suffixe de fichier identifiant le modèle, sans ambiguïté.

    Historiquement `modele[:2]` — DEUX caractères. Suffisant tant qu'un seul
    modèle était installé, ambigu dès qu'il y en a deux de la même famille :

        llama3.1 → « ll »     qwen2.5 → « qw »     gemma2 → « ge »
        llama3.2 → « ll »     qwen3   → « qw »     gemma3 → « ge »

    Deux modèles partageant leurs deux premières lettres écrivaient donc dans le
    MÊME fichier de sortie, le MÊME `.state.json` et le MÊME cache. Or comparer
    la qualité de deux modèles sur un même document est précisément la raison
    d'en installer un second — le défaut mordait exactement là où on l'attendait
    le moins.

    On garde un suffixe lisible plutôt qu'un hash : les fichiers vivent à côté
    des documents de l'utilisateur, il doit pouvoir dire d'un coup d'œil lequel
    vient de quel modèle.
    """
    if not modele:
        return ""
    # Seule « :latest » est retirée : « qwen2.5:7b » et « qwen2.5:14b » sont deux modèles.
    base = modele.removesuffix(":latest")
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")


def suffixe_sans_taille(modele: str) -> str:
    """Ancien suffixe, balise entière retirée : sert seulement à retrouver les fichiers déjà écrits."""
    return suffixe_modele(modele.split(":")[0])


def build_output_path(source_path: str, modele: str = "") -> str:
    """
    Chemin du fichier traduit pour ce couple (source, modèle).

    ⚠️ Consulte le disque, à dessein : un document traduit AVANT le passage au
    suffixe long garde son nom historique (`_traduit_ll.md`). Sans cela, sa
    reprise et son ajout de chapitres repartiraient de zéro dans un fichier neuf,
    et l'ancien deviendrait orphelin — une régression silencieuse sur du travail
    déjà payé.
    """
    base = _base_depuis_source(source_path)
    if not modele:
        return f"{base}_traduit.md"

    nouveau = f"{base}_traduit_{suffixe_modele(modele)}.md"
    if os.path.exists(nouveau):
        # « qwen2.5:latest » et l'ancien nom de « qwen2.5:7b » sont le même fichier : ne pas écraser l'autre.
        if suffixe_modele(modele) == suffixe_sans_taille(modele):
            etat = charger_etat(nouveau)
            if (etat is not None and suffixe_sans_taille(etat.modele_ollama) == suffixe_modele(modele)
                    and suffixe_modele(etat.modele_ollama) != suffixe_modele(modele)):
                return f"{base}_traduit_{suffixe_modele(modele)}-latest.md"
        return nouveau

    sans_taille = f"{base}_traduit_{suffixe_sans_taille(modele)}.md"
    if sans_taille != nouveau and os.path.exists(sans_taille):
        etat = charger_etat(sans_taille)
        if etat is None or suffixe_modele(etat.modele_ollama) == suffixe_modele(modele):
            return sans_taille

    # ⚠️ Le nom historique à deux lettres est partagé par tous les modèles d'une
    # même famille (llama3.1 et llama3.2 → « ll ») : on ne le reprend que si l'état
    # qu'il porte appartient bien à CE modèle, sinon on écraserait le travail d'un autre.
    ancien = f"{base}_traduit_{modele[:2]}.md"
    if os.path.exists(ancien):
        etat_ancien = charger_etat(ancien)
        # Sans état lisible (très ancien document), on ne peut rien affirmer : on
        # garde le nom historique, comme avant. Avec un état d'un AUTRE modèle, non.
        if etat_ancien is None or suffixe_modele(etat_ancien.modele_ollama) == suffixe_modele(modele):
            return ancien
    return nouveau


def _trouver_etat_existant(chemin: str, modele: str = "") -> "EtatJob | None":
    """
    Cherche l'état d'un job pour ce fichier source (PDF ou MD).

    ⚠️ `modele` n'est pas cosmétique. Sans lui, on prend le PREMIER `.state.json`
    que renvoie le glob — c'est-à-dire un état arbitraire, dans l'ordre du
    système de fichiers. Avec deux modèles installés, « Reprendre » pouvait donc
    repartir sur le travail de l'AUTRE modèle, et l'ajout de chapitres mélanger
    les deux dans un même document. Quand le modèle est connu, on ne consulte
    que son état, et on ne retombe jamais sur celui d'un voisin.
    """
    if modele:
        return charger_etat(build_output_path(chemin, modele))

    # Sans modèle (sondes de statut génériques) : comportement historique.
    base = _base_depuis_source(chemin)
    for chemin_etat in _glob.glob(f"{_glob.escape(base)}_traduit*.state.json"):
        etat = charger_etat(chemin_etat.replace(".state.json", ".md"))
        if etat:
            return etat
    return None


def _horodatage() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S")


def _journaliser(state: EtatJob, message: str) -> None:
    state.journal.append(f"[{_horodatage()}] {message}")


def _interruption_pour(state: EtatJob):
    """Callback consulté par le traducteur pendant le backoff — le retry peut
    durer des minutes, pendant lesquelles Pause/Annuler doivent rester vivants."""
    return lambda: est_annule(state.job_id) or est_en_pause(state.job_id)


NB_TENTATIVES_LANGUE = 3
# Température des tentatives 2, 3… sur un défaut de langue. Mesuré sur le Cycle I (morceau 86, 17/11/2026) : « Seeing
# your confused looks » donnait « perple克斯 » à chaque essai à 0,3 et même à 0 (déterministe) ; 2 fois sur 4 à 0,7,
# 4 fois sur 4 à 1,0. La traduction normale reste à 0,3 ; seul un morceau déjà fautif est retenté plus librement.
TEMPERATURES_LANGUE = (0.7, 1.0)


def _paragraphes(texte: str) -> list[str]:
    """Les paragraphes d'un texte ; un bloc « conserver » reste d'un tenant, sinon ses moitiés partent au modèle."""
    morceaux = re.split(r"(\n\s*\n)", texte.strip())
    blocs = morceaux[:1]
    for separateur, paragraphe in zip(morceaux[1::2], morceaux[2::2]):
        if blocs[-1].count("<!-- conserver -->") > blocs[-1].count("<!-- /conserver -->"):
            blocs[-1] += separateur + paragraphe
        else:
            blocs.append(paragraphe)
    return blocs


def _deux_moities(texte: str) -> list[str] | None:
    """Le texte coupé en deux à la limite de paragraphe la plus proche du milieu (None s'il n'en a qu'un)."""
    paragraphes = _paragraphes(texte)
    if len(paragraphes) < 2:
        return None
    total, cumul, coupe = len(texte), 0, 1
    for i, p in enumerate(paragraphes[:-1], start=1):
        cumul += len(p)
        if cumul >= total / 2:
            coupe = i
            break
        coupe = i
    return ["\n\n".join(paragraphes[:coupe]), "\n\n".join(paragraphes[coupe:])]


def _par_paragraphes(texte: str, traduire, acceptable) -> tuple[str, int]:
    """Chaque paragraphe traduit seul, deux essais (le second plus chaud) ; celui qui échoue encore reste dans sa
    langue d'origine, précédé de MARQUE_NON_TRADUIT. Renvoie (texte, nombre de paragraphes laissés)."""
    sortie, laisses = [], 0
    for p in (p.strip() for p in _paragraphes(texte)):
        if not p:
            continue
        if not re.search(r"[A-Za-z]{2}", re.sub(r"⟦[^⟧]*⟧|\*\*[\d?]{4}\*\*", "", p)):
            sortie.append(p)            # numéro d'entrée, pictogramme seul : rien à traduire
            continue
        t = traduire(p, TEMPERATURES_LANGUE[-1])
        if not acceptable(t, p):
            t = traduire(p, TEMPERATURES_LANGUE[0])
        if not acceptable(t, p):
            t, laisses = f"{MARQUE_NON_TRADUIT}\n{p}", laisses + 1
        sortie.append(t)
    return "\n\n".join(sortie), laisses


def _traduire_avec_controle(texte: str, state: EtatJob, cache: dict[str, str], etiquette: str) -> str:
    """
    Traduit un texte avec cache, glossaire et contrôle qualité anti-résumé.
    - Si le texte est déjà dans le cache (même modèle/langues/glossaire), le retourne.
    - Les termes du glossaire présents dans le texte sont imposés au traducteur,
      puis leur présence est vérifiée dans la traduction (avertissement si perdus).
    - Si la traduction est trop courte (ratio < RATIO_TRADUCTION_SUSPECT), le modèle
      a probablement résumé : une seconde tentative est faite, et un avertissement
      est ajouté au job si le ratio reste suspect (résultat alors non mis en cache,
      pour qu'un re-run retente la section).
    - Si la traduction est trop LONGUE (ratio > RATIO_TRADUCTION_MAX), le modèle a
      probablement bouclé en répétition au lieu de traduire — même traitement,
      symétrique. Sans ce garde, un morceau tronqué par OLLAMA_NUM_PREDICT_MAX
      après une boucle de répétition passait le contrôle qualité sans le moindre
      avertissement : son ratio est très supérieur à 1, jamais vérifié avant.
    """
    # Glossaire du document (E18) devant le glossaire général. Même point de passage pour la traduction et le calque.
    termes = glossaire_document.termes_pour(texte, state.chemin_pdf, state.langue_cible.value)
    cle = cache_traduction.calculer_cle(
        texte, state.modele_ollama, state.langue_source.value, state.langue_cible.value,
        extra=",".join(termes),
    )
    # Une entrée de cache faite avant un contrôle (langue, marqueurs) n'en est pas exemptée : défectueuse, elle est
    # retraduite (mesuré le 17/11/2026 : « perple克斯 » et des numéros d'entrée perdus revenaient du cache).
    if cle in cache and (controle_langue.langue_inattendue(texte, cache[cle], state.langue_cible.value)
                         or marqueurs_perdus(texte, cache[cle]) or entrees_deplacees(texte, cache[cle])
                         or gras_en_trop(texte, cache[cle])):
        _journaliser(state, f"{etiquette} : entrée de cache défectueuse (langue ou marqueurs) — retraduite")
        del cache[cle]
    if cle in cache:
        _journaliser(state, f"{etiquette} : reprise depuis le cache")
        metriques.enregistrer_cache(len(texte))
        return restaurer_structure(texte, cache[cle])

    interruption = _interruption_pour(state)

    def appel(t: str, profondeur: int = 2, **options) -> str:
        """Traduit `t` ; réponse coupée au plafond : en deux moitiés, et à défaut l'erreur remonte."""
        try:
            return traduire_texte(
                t, state.modele_ollama, state.langue_source.value, state.langue_cible.value,
                termes_a_conserver=glossaire.termes_presents(t, termes) if t != texte else termes,
                interruption=interruption, **options,
            )
        except ReponseCoupee:
            moities = _deux_moities(t) if profondeur else None
            if not moities:
                raise
            _journaliser(state, f"{etiquette} : réponse coupée au plafond — traduit par moitiés")
            return "\n\n".join(appel(m, profondeur - 1, **options) for m in moities)

    def traduire(t: str, temperature: float | None) -> str:
        """Une tentative DE PLUS : coupée au plafond, elle est refusée ("") et la première réponse reste."""
        try:
            return appel(t) if temperature is None else appel(t, temperature=temperature)
        except ReponseCoupee:
            _journaliser(state, f"{etiquette} : nouvelle tentative coupée au plafond — écartée")
            return ""

    traduit = appel(texte)
    metriques.enregistrer_morceau(len(texte), len(traduit))
    ratio = len(traduit) / max(len(texte), 1)
    trop_court = ratio < RATIO_TRADUCTION_SUSPECT
    trop_long = ratio > RATIO_TRADUCTION_MAX

    if len(texte) >= CONTROLE_QUALITE_LONGUEUR_MIN and (trop_court or trop_long):
        _journaliser(state, f"{etiquette} : traduction suspecte (ratio {ratio:.2f}) — nouvelle tentative")
        metriques.enregistrer_nouvelle_tentative()
        nouvelle = traduire(texte, None)
        nouveau_ratio = len(nouvelle) / max(len(texte), 1)
        # Garde la tentative la plus proche d'un ratio normal (1.0), quel que
        # soit le sens du défaut — valable pour le résumé (ratio bas) comme
        # pour la répétition (ratio haut).
        if nouvelle and abs(nouveau_ratio - 1) < abs(ratio - 1):
            traduit, ratio = nouvelle, nouveau_ratio
            trop_court = ratio < RATIO_TRADUCTION_SUSPECT
            trop_long = ratio > RATIO_TRADUCTION_MAX
        # Un morceau glissé vers le chinois est aussi trop COURT (les idéogrammes sont denses : ratio 0,41, Cycle I
        # section 3, 19/11/2026) : rendu ici sur le seul avertissement de ratio, il échappait au contrôle de langue
        # ci-dessous et le chinois arrivait dans le PDF. Un défaut de langue ou de structure passe donc d'abord par
        # ses propres tentatives (dont le ratio fait partie de `acceptable`).
        if (trop_court or trop_long) and not (
                controle_langue.langue_inattendue(texte, traduit, state.langue_cible.value)
                or marqueurs_perdus(texte, traduit) or entrees_deplacees(texte, traduit)):
            cause = "possiblement résumée" if trop_court else "possiblement en boucle de répétition"
            avertissement = f"{etiquette} : traduction {cause} (ratio longueur {ratio:.2f})"
            state.avertissements.append(avertissement)
            journaliser_erreur(state.chemin_sortie, avertissement)
            return traduit

    # Langue : un morceau écrit (en partie) dans une autre langue que la cible — chinois, espagnol — a une longueur
    # normale, le ratio ne le voit pas (voir controle_langue). Même traitement que le résumé : une seconde
    # tentative, puis avertissement et pas de cache.
    # Mesuré sur le Cycle I : un morceau qui glisse vers le chinois y retombe souvent (1 réussite sur 3) ; traduit
    # en deux moitiés, il passe. D'où : jusqu'à NB_TENTATIVES_LANGUE essais entiers, puis les deux moitiés.
    cible = state.langue_cible.value
    # Même traitement pour un numéro d'entrée éloigné de son texte (translator.entrees_deplacees).
    # Marqueur perdu (début d'encadré, pictogramme) : le modèle supprimait parfois toutes les sentinelles d'un morceau
    # (8 encadrés sur 8, Cycle I, 17/11/2026) ; même traitement que les autres défauts de structure.
    def perdus_str(source: str, t: str) -> str | None:
        p = marqueurs_perdus(source, t)
        return f"marqueur(s) perdu(s) : {', '.join(sorted(set(p)))}" if p else None

    defaut = (controle_langue.langue_inattendue(texte, traduit, cible) or entrees_deplacees(texte, traduit)
              or ("ligne en gras ajoutée par le modèle" if gras_en_trop(texte, traduit) else None)
              or perdus_str(texte, traduit))

    def acceptable(t: str, source: str) -> bool:
        r = len(t) / max(len(source), 1)
        return (not controle_langue.langue_inattendue(source, t, cible) and not entrees_deplacees(source, t)
                and not gras_en_trop(source, t) and not marqueurs_perdus(source, t)
                and RATIO_TRADUCTION_SUSPECT <= r <= RATIO_TRADUCTION_MAX)

    if defaut:
        reussi = False
        for essai in range(2, NB_TENTATIVES_LANGUE + 1):
            _journaliser(state, f"{etiquette} : {defaut} — tentative {essai}")
            metriques.enregistrer_nouvelle_tentative()
            nouvelle = traduire(texte, TEMPERATURES_LANGUE[min(essai - 2, len(TEMPERATURES_LANGUE) - 1)])
            if acceptable(nouvelle, texte):
                traduit, reussi = nouvelle, True
                break
        def par_moities(t: str, profondeur: int) -> str | None:
            """Traduction de `t` en deux moitiés, chacune recoupée une fois de plus si elle échoue encore
            (Cycle I, morceau 86 : les deux moitiés retombaient dans le chinois)."""
            moities = _deux_moities(t)
            if not moities:
                return None
            parties = []
            for m in moities:
                tm = traduire(m, TEMPERATURES_LANGUE[-1])
                if not acceptable(tm, m):
                    tm = par_moities(m, profondeur - 1) if profondeur > 1 else None
                    if tm is None:
                        return None
                parties.append(tm)
            return "\n\n".join(parties)

        if not reussi:
            _journaliser(state, f"{etiquette} : {defaut} — traduit par moitiés")
            morceaux = par_moities(texte, 2)
            if morceaux is not None:
                traduit, reussi = morceaux, True
        if not reussi and controle_langue.langue_inattendue(texte, traduit, cible):
            # Dernier recours pour la LANGUE : paragraphe par paragraphe ; celui qui reste en chinois (ou dans une autre
            # langue) est remplacé par l'ORIGINAL, signalé par MARQUE_NON_TRADUIT (rendu en couleur : PDF, HTML,
            # Bibliothèque). Mieux vaut un paragraphe anglais visible qu'un paragraphe chinois (demande du 19/11/2026).
            traduit, laisses = _par_paragraphes(texte, traduire, acceptable)
            if laisses:
                avertissement = (f"{etiquette} : {laisses} paragraphe(s) laissé(s) en {state.langue_source.value} "
                                 f"et signalé(s) ({defaut})")
                state.avertissements.append(avertissement)
                journaliser_erreur(state.chemin_sortie, avertissement)
                return traduit
            reussi = True
        if not reussi:
            avertissement = f"{etiquette} : traduction défectueuse ({defaut})"
            state.avertissements.append(avertissement)
            journaliser_erreur(state.chemin_sortie, avertissement)
            return traduit

    perdus = glossaire.termes_perdus(termes, traduit)
    if perdus:
        avertissement = (
            f"{etiquette} : terme(s) du glossaire absent(s) de la traduction : "
            f"{', '.join(perdus)}"
        )
        state.avertissements.append(avertissement)
        journaliser_erreur(state.chemin_sortie, avertissement)
        return traduit  # non mis en cache — un re-run retentera la section

    cache[cle] = traduit
    return traduit


TITRE_ANNEXE_LIENS = "## Liens du document original"


_RE_MARQUEUR_CHAPITRE = re.compile(r"<!-- === chapitre \d+ : .*? === -->")


def _marqueur_chapitre(index: int, titre: str) -> str:
    """Marqueur inséré avant chaque chapitre traduit. Sert AUSSI de sentinelle
    d'idempotence (voir _ecrire_chapitre) et de découpage côté Bibliothèque."""
    return f"<!-- === chapitre {index} : {titre} === -->"


def _ecrire_chapitre(
    output_path: str, chap: dict, traduit: str, implicite: bool, state: EtatJob
) -> None:
    """
    Écrit un chapitre terminé — ÉTAPE D de la phase 9, là où F3 disparaît.

    Le défaut : le chapitre était ajouté au `.md` puis `chapitres_traduits`
    n'était persisté qu'au `sauvegarder_etat` suivant. Un arrêt dans cet
    intervalle laissait le chapitre DANS le fichier sans qu'il soit marqué comme
    fait — donc retraduit ET réajouté à la reprise. Duplication silencieuse, à
    chaque chapitre de chaque document.

    Deux garanties, complémentaires :

    1. **Transaction** : le contenu et l'état partent ensemble dans le store.
       Soit les deux, soit aucun — plus d'état intermédiaire.
    2. **Append idempotent** : le `.md` reste la source de vérité jusqu'à
       l'étape E, donc la transaction seule ne suffit pas à le protéger. On
       vérifie donc que le marqueur du chapitre n'y est pas DÉJÀ avant
       d'ajouter. C'est une vérification par le CONTENU du fichier, pas par
       l'état — donc juste même si l'état a été perdu, ce qui est précisément
       le cas après un arrêt brutal.

    Coût assumé : relire la sortie à chaque chapitre. Sur un livre de 500 Ko et
    100 chapitres, c'est 50 Mo de lecture locale — négligeable devant une seule
    requête Ollama, et le prix d'une garantie qui ne dépend pas de l'état.
    """
    marqueur = "" if implicite else _marqueur_chapitre(chap["index"], chap["titre"])

    # 1. Transaction : contenu + état, atomiquement.
    try:
        store.ecrire_chapitre_et_etat(
            chemin_sortie=output_path,
            index_chapitre=chap["index"],
            titre=chap["titre"],
            contenu=traduit,
            ordre=chap["index"],
            etat_json=state.model_dump_json(),
        )
    except Exception as e:  # noqa: BLE001 — le store ne doit jamais casser un job
        print(f"[traduction] écriture store ignorée : {e}", flush=True)

    # 2. Le .md est REGENERE depuis le store (étape E) quand celui-ci fait foi.
    if _regenerer_sortie(output_path, state, implicite):
        return

    # 3. Repli : append idempotent (étape D). Sert aux documents traduits AVANT
    #    la phase 9, dont le store ne connaît pas les chapitres.
    if marqueur and _sortie_contient(output_path, marqueur):
        _journaliser(state, f"Chapitre {chap['index']} déjà présent dans la sortie — non réécrit")
        return
    with open(output_path, "a", encoding="utf-8") as f:
        if marqueur:
            f.write(f"\n{marqueur}\n\n")
        f.write(traduit + "\n")


def _regenerer_sortie(output_path: str, state: EtatJob, implicite: bool) -> bool:
    """
    Réécrit le `.md` ENTIER depuis le store — étape E de la phase 9.

    Le fichier cesse d'être construit par ajouts successifs pour devenir un
    EXPORT du store. Deux gains : il ne peut plus diverger de ce que la base
    sait, et la réécriture est naturellement idempotente — plus besoin de la
    sentinelle de l'étape D quand ce chemin s'applique.

    ⚠️ Le `.md` continue d'être ÉCRIT SUR LE DISQUE, il ne devient pas virtuel.
    Le frontend dérive le dossier des images de `chemin_sortie`
    (`module-bibliotheque.js`, `urlImage`) : un fichier purement en base ferait
    disparaître les images, en silence.

    ⚠️ REFUSE de régénérer quand le store ne connaît pas tous les chapitres déjà
    traduits. C'est le cas des documents traduits AVANT la phase 9 : leur
    contenu n'est que dans le `.md`, et le régénérer depuis une base vide
    DÉTRUIRAIT la traduction. On retourne alors False et l'appelant garde
    l'append idempotent de l'étape D.

    Retourne True si la sortie a été régénérée.
    """
    try:
        chapitres = store.lire_chapitres(output_path)
    except Exception as e:  # noqa: BLE001
        print(f"[traduction] store illisible, régénération abandonnée : {e}", flush=True)
        return False

    if not chapitres:
        return False
    indices_store = {c["index_chapitre"] for c in chapitres}
    if not set(state.chapitres_traduits).issubset(indices_store):
        # Le store est en retard sur la réalité du fichier — ne rien réécrire.
        return False

    annexe = _extraire_annexe_liens(output_path)

    indices_str = ", ".join(str(i) for i in sorted(state.chapitres_traduits))
    morceaux = [
        f"<!-- modèle : {state.modele_ollama} | source : {state.langue_source.value}"
        f" → {state.langue_cible.value} | chapitres traduits : {indices_str} -->\n"
    ]
    for c in chapitres:
        if not implicite:
            morceaux.append(f"\n{_marqueur_chapitre(c['index_chapitre'], c['titre'] or '')}\n\n")
        morceaux.append(c["contenu"] + "\n")
    if annexe:
        morceaux.append(annexe)

    # Écriture ATOMIQUE : régénérer, c'est écraser un fichier qui contient TOUT
    # le travail. Un `open("w")` interrompu ici le détruirait — exactement le
    # défaut que la phase 1 a corrigé partout ailleurs.
    ecrire_texte_atomique(output_path, "".join(morceaux))
    return True


def _extraire_annexe_liens(output_path: str) -> str:
    """
    Récupère l'annexe des liens si la sortie en a déjà une.

    Elle est ajoutée APRÈS tous les chapitres ; une régénération l'effacerait
    sans ça. `_annexer_liens_source` la reconstruirait au prochain passage, mais
    seulement si la source est encore un PDF lisible — on ne parie pas dessus.
    """
    try:
        with open(output_path, "r", encoding="utf-8") as f:
            contenu = f.read()
    except OSError:
        return ""
    position = contenu.find(TITRE_ANNEXE_LIENS)
    if position == -1:
        return ""
    # On remonte au séparateur qui précède le titre, pour garder la mise en forme.
    debut = contenu.rfind("\n\n---\n\n", 0, position)
    debut = debut if debut != -1 else position

    # ⚠️ BORNER la fin. L'annexe n'est PAS forcément en fin de fichier : un
    # document traduit en plusieurs passes la voit ajoutée après la première,
    # puis d'autres chapitres s'ajoutent APRÈS elle. Constaté sur un livre réel
    # de 716 Ko — annexe ligne 393 sur 3327, suivie de 15 chapitres. Renvoyer
    # « jusqu'à la fin » aurait réinjecté ces 15 chapitres à la régénération,
    # donc dupliqué 90 % du document.
    suite = _RE_MARQUEUR_CHAPITRE.search(contenu, position)
    return contenu[debut : suite.start()] if suite else contenu[debut:]


def _sortie_contient(output_path: str, marqueur: str) -> bool:
    try:
        with open(output_path, "r", encoding="utf-8") as f:
            return marqueur in f.read()
    except OSError:
        return False


def _annexer_liens_source(state: EtatJob) -> None:
    """
    Ajoute en fin de fichier traduit la liste des liens cliquables du PDF source
    (annotations extraites par pdfplumber — le texte traduit peut les avoir perdus).
    Sans effet si la source n'est pas un PDF ou si l'annexe existe déjà (re-run).
    """
    source = state.chemin_pdf
    if not source.lower().endswith(".pdf"):
        return
    try:
        with open(state.chemin_sortie, "r", encoding="utf-8") as f:
            if TITRE_ANNEXE_LIENS in f.read():
                return
        urls = extraire_urls(source)
    except Exception:
        return  # Non critique — la traduction reste valide sans l'annexe

    uniques = list(dict.fromkeys(urls))
    if not uniques:
        return
    with open(state.chemin_sortie, "a", encoding="utf-8") as f:
        f.write(f"\n\n---\n\n{TITRE_ANNEXE_LIENS}\n\n")
        for url in uniques:
            f.write(f"- <{url}>\n")
    _journaliser(state, f"{len(uniques)} lien(s) du PDF source ajoutés en annexe")


# ── Construction des chapitres (structure réelle ou chapitre implicite) ───────

TITRE_IMPLICITE = "Document entier"


def _lire_source_markdown(source_path: str, extracteur: str) -> str:
    """
    Retourne le contenu Markdown.
    - Si source_path est un .md : le lit directement.
    - Si c'est un PDF : cherche un _converti_*.md existant, sinon re-extrait.
    """
    # Une seule règle de lecture de la source (PC-28) : celle de pdf_extractor, qui choisit le `_converti` de
    # l'extracteur demandé. Une copie locale prenait le premier trouvé.
    from app.services.pdf_extractor import _lire_source

    return _lire_source(source_path, extracteur)


def _chapitres_ou_implicite(source_path: str, extracteur: str) -> tuple[list[dict], bool]:
    """
    Retourne (chapitres, implicite).
    - Si le document a des titres → ses chapitres, implicite=False.
    - Sinon → un unique chapitre « Document entier » couvrant tout le texte,
      implicite=True (on n'écrira alors pas de marqueur `=== chapitre === `).
    """
    chapitres = chapitres_avec_contenu(source_path, extracteur)
    if chapitres:
        return chapitres, False
    texte = _lire_source_markdown(source_path, extracteur)
    implicite = [{
        "index": 0,
        "titre": TITRE_IMPLICITE,
        "niveau": 0,
        "contenu": texte,
        "ligne_debut": 0,
        "ligne_fin": len(texte.splitlines()),
    }]
    return implicite, True


def _ancetre_couvrant(chap: dict, tous: list[dict], candidats: set[int]) -> int | None:
    """
    Index du premier (le plus englobant) ancêtre A de B parmi `candidats`, ou None. A couvre B si A précède B,
    A est d'un niveau supérieur (moins de #) et la ligne de début de B tombe dans la plage [ligne_debut, ligne_fin)
    de A. Le contenu d'un chapitre incluant déjà celui de ses sous-chapitres, traduire B en plus de A traduirait
    deux fois le même texte.

    `candidats` = la sélection du passage ET les chapitres déjà traduits : une partie traduite lors d'un passage
    précédent couvre encore ses sous-chapitres. Sans ce second ensemble, sélectionner « Part 1 » puis, une autre
    fois, ses chapitres 2 à 5 les retraduisait en double (Advances in Financial ML, 22/11/2026 : un tiers du
    fichier traduit deux fois).
    """
    for autre in tous:
        if autre["index"] >= chap["index"]:
            break
        if autre["index"] in candidats and autre["niveau"] < chap["niveau"]:
            if autre["ligne_debut"] < chap["ligne_debut"] < autre["ligne_fin"]:
                return autre["index"]
    return None


def _est_couvert_par_ancetre(chap: dict, tous: list[dict], selection: set[int]) -> bool:
    return _ancetre_couvrant(chap, tous, selection) is not None


def repartir_chapitres(
    tous: list[dict], selection: set[int], traduits: set[int], couverts: set[int],
) -> tuple[list[dict], list[int], dict[int, list[int]]]:
    """
    Répartit les chapitres sélectionnés d'un passage, une seule règle pour tous les modes (neuf, ajout, reprise) :
      - à traduire : sélectionnés, ni faits ni couverts par un ancêtre ;
      - couverts dès maintenant : leur ancêtre est déjà traduit ;
      - couverts par un ancêtre de CE passage ({ancêtre: [enfants]}) : ils ne seront marqués couverts que si
        l'ancêtre est écrit — un ancêtre en échec ne doit pas les faire passer pour faits.
    """
    candidats = selection | traduits
    a_traduire, couverts_maintenant, couverts_par = [], [], {}
    for c in tous:
        i = c["index"]
        if i not in selection or i in traduits or i in couverts:
            continue
        ancetre = _ancetre_couvrant(c, tous, candidats)
        if ancetre is None:
            a_traduire.append(c)
        elif ancetre in traduits:
            couverts_maintenant.append(i)
        else:
            couverts_par.setdefault(ancetre, []).append(i)
    return a_traduire, couverts_maintenant, couverts_par


class SourceModifiee(SelectionInvalide):
    """La source a changé depuis le passage à poursuivre (422 côté API)."""


def _empreinte_source(source_path: str, chapitres: list[dict]) -> str:
    """
    Empreinte de la source : les chapitres d'un `.md` (un nouveau scan le réécrit), le fichier d'un PDF (qu'un autre
    peut remplacer). Vide si le PDF n'est plus là : la poursuite se fait alors sur son texte converti.
    """
    if not source_path.lower().endswith(".md"):
        return empreinte_fichier(source_path) or ""
    brut = json.dumps([(c["niveau"], c["titre"], c["contenu"]) for c in chapitres], ensure_ascii=False)
    return hashlib.sha256(brut.encode("utf-8")).hexdigest()


def _repartir_a_neuf(output_path: str, modele: str, langue_source: Langue, langue_cible: Langue) -> None:
    """Sortie vidée et blocs du store oubliés, sinon la régénération ressort les anciens chapitres."""
    try:
        store.supprimer_chapitres(output_path)
    except Exception as e:  # noqa: BLE001 — le store ne doit jamais casser un job
        print(f"[traduction] purge des chapitres ignorée : {e}", flush=True)
    _ecrire_entete(output_path, modele, langue_source, langue_cible)


def _nb_sous_chunks(chap: dict) -> int:
    return len(decouper_en_chunks(chap["contenu"], taille_max=CHAPITRE_SOUS_CHUNK_TAILLE_MAX))


# ── En-tête du fichier de sortie ──────────────────────────────────────────────

def _ecrire_entete(output_path: str, modele: str, langue_source: Langue, langue_cible: Langue) -> None:
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(
            f"<!-- modèle : {modele} | source : {langue_source.value}"
            f" → {langue_cible.value} | chapitres traduits : -->\n"
        )


# Marqueur des placeholders écrits par l'ANCIEN moteur « sections ». Le moteur
# unifié n'en écrit jamais ; on le garde uniquement pour DÉTECTER les sorties
# legacy trouées lors d'une reprise (voir _a_des_trous).
MARQUEUR_ECHEC = "[ERREUR DE TRADUCTION"


def _a_des_trous(state: EtatJob, output_path: str) -> bool:
    """
    Vrai si la sortie existante contient des brèches à recoudre : chapitres/sections
    en échec dans l'état, ou placeholder legacy dans le fichier. Dans ce cas la
    reprise réécrit tout DANS L'ORDRE (rejeu à cache chaud) plutôt que d'ajouter en
    fin de fichier — sinon un chapitre du milieu recousu se retrouverait à la fin.
    """
    if state.chapitres_echoues or state.sections_echouees:
        return True
    try:
        with open(output_path, "r", encoding="utf-8") as f:
            return MARQUEUR_ECHEC in f.read()
    except OSError:
        return False


def _mettre_a_jour_entete_chapitres(chemin_sortie: str, chapitres_traduits: list[int], state: EtatJob) -> None:
    """Met à jour la ligne d'en-tête du fichier de sortie pour refléter les chapitres traduits."""
    try:
        with open(chemin_sortie, "r", encoding="utf-8") as f:
            contenu = f.read()
        indices_str = ", ".join(str(i) for i in sorted(chapitres_traduits))
        nouvelle_entete = (
            f"<!-- modèle : {state.modele_ollama} | source : {state.langue_source.value}"
            f" → {state.langue_cible.value} | chapitres traduits : {indices_str} -->\n"
        )
        reste = contenu.split("\n", 1)[1] if "\n" in contenu else ""
        with open(chemin_sortie, "w", encoding="utf-8") as f:
            f.write(nouvelle_entete + reste)
    except Exception:
        pass  # Non-critique — state.json fait foi


# ── Moteur unifié ─────────────────────────────────────────────────────────────

def _cle_partielle(texte: str, state: EtatJob) -> str:
    """Morceau déjà traduit d'un chapitre pas encore écrit. Sans le glossaire ni les contrôles qualité, exprès :
    « Reprendre » continue le travail, il ne le refait pas (constaté le 24/12/2026 : pause au 23e morceau d'un
    chapitre de 61, glossaire complété entre-temps, et tout repartait chez le modèle). La `serie` borne ce
    raccourci au passage en cours."""
    return "partiel:" + cache_traduction.calculer_cle(
        texte, state.modele_ollama, state.langue_source.value, state.langue_cible.value, state.serie)


def _executer_traduction(
    state: EtatJob, chapitres: list[dict], implicite: bool, couverts_par: dict[int, list[int]] | None = None,
    apres_pause: bool = False,
) -> None:
    """
    Traduit la liste ordonnée `chapitres`, en append dans le fichier de sortie.
    Progression au grain du sous-morceau, un chapitre écrit seulement s'il réussit
    entièrement. Vérifie pause/annulation avant chaque sous-morceau.
    `couverts_par` ({chapitre: [sous-chapitres]}) : sous-chapitres marqués couverts quand leur chapitre est écrit.
    """
    couverts_par = couverts_par or {}
    output_path = state.chemin_sortie

    if est_annule(state.job_id):
        state.statut = StatutJob.ANNULE
        _journaliser(state, "Job annulé avant démarrage")
        sauvegarder_etat(state)
        supprimer_job_registre(state.job_id)
        return

    state.statut = StatutJob.EN_COURS
    _journaliser(state, "Démarrage de la traduction")
    sauvegarder_etat(state)

    session_debut = time.time()
    compteurs = metriques.demarrer()   # jetons et durées réels de CE passage (stats.py)
    base_ecoule = state.temps_ecoule_secondes  # figé pendant la boucle (pas de O(n²))
    cache = cache_traduction.charger_cache(output_path)
    unites_faites = 0  # sous-morceaux comptabilisés (chapitres déjà parcourus ce run)

    def _maj_eta() -> None:
        elapsed = base_ecoule + (time.time() - session_debut)
        if state.derniere_section_completee > 0:
            pace = elapsed / state.derniere_section_completee
            state.estimation_temps_total_secondes = pace * max(state.total_sections, 1)

    try:
        for chap in chapitres:
            if est_annule(state.job_id):
                raise AnnulationDemandee
            sous_chunks = decouper_en_chunks(chap["contenu"], taille_max=CHAPITRE_SOUS_CHUNK_TAILLE_MAX)
            nb_sc = len(sous_chunks)
            _journaliser(state, f"Début chapitre {chap['index']} — {chap['titre']} ({nb_sc} morceau·x)")
            sauvegarder_etat(state)

            parties = []
            chapitre_ok = True
            for j, sous_chunk in enumerate(sous_chunks):
                # Pause / annulation vérifiées AVANT chaque sous-morceau (un seul endroit).
                if est_annule(state.job_id):
                    raise AnnulationDemandee
                if est_en_pause(state.job_id):
                    state.derniere_section_completee = unites_faites + j
                    state.temps_ecoule_secondes = base_ecoule + (time.time() - session_debut)
                    state.statut = StatutJob.EN_PAUSE
                    _journaliser(state, f"Mise en pause — chapitre {chap['index']}, morceau {j + 1}/{nb_sc}")
                    sauvegarder_etat(state)
                    supprimer_job_registre(state.job_id)
                    return

                try:
                    partielle = _cle_partielle(sous_chunk, state)
                    if apres_pause and partielle in cache:
                        partie = cache[partielle]
                        metriques.enregistrer_cache(len(sous_chunk))
                    else:
                        partie = _traduire_avec_controle(
                            sous_chunk, state, cache,
                            f"Chapitre {chap['index']} ({chap['titre']}), partie {j + 1}/{nb_sc}",
                        )
                        cache[partielle] = partie
                    parties.append(partie)
                    cache_traduction.sauvegarder_cache(output_path, cache)
                except (OllamaIndisponible, AppelInterrompu):
                    # Panne réseau/Ollama ou interruption pendant le backoff : on
                    # ARRÊTE le job ici. Ne rien écrire pour ce chapitre — la
                    # reprise le rejouera intégralement à cache chaud.
                    raise
                except Exception as e:
                    msg = f"Erreur chapitre {chap['index']} ({chap['titre']}), partie {j + 1} : {e}"
                    state.erreurs.append(msg)
                    journaliser_erreur(output_path, msg)
                    if chap["index"] not in state.chapitres_echoues:
                        state.chapitres_echoues.append(chap["index"])
                    chapitre_ok = False
                    break  # on n'écrit pas un chapitre troué ; il reste re-sélectionnable

                # Succès du sous-morceau → progression fine
                state.derniere_section_completee = unites_faites + j + 1
                state.mots_traduits += len(sous_chunk.split())
                _maj_eta()
                sauvegarder_etat(state)

            if chapitre_ok:
                traduit = "\n\n".join(parties)
                if chap["index"] not in state.chapitres_traduits:
                    state.chapitres_traduits.append(chap["index"])
                # Avant l'écriture : la même transaction du store enregistre le bloc et ses sous-chapitres couverts.
                for enfant in couverts_par.get(chap["index"], []):
                    if enfant not in state.chapitres_couverts:
                        state.chapitres_couverts.append(enfant)
                # Un chapitre qui réussit après un échec antérieur quitte la liste des échoués.
                if chap["index"] in state.chapitres_echoues:
                    state.chapitres_echoues.remove(chap["index"])
                _ecrire_chapitre(output_path, chap, traduit, implicite, state)

            unites_faites += nb_sc
            state.derniere_section_completee = unites_faites  # aligne la barre après le chapitre
            state.temps_ecoule_secondes = base_ecoule + (time.time() - session_debut)
            _journaliser(state, f"Fin chapitre {chap['index']} — {chap['titre']}")
            if not implicite:
                _mettre_a_jour_entete_chapitres(output_path, state.chapitres_traduits, state)
            sauvegarder_etat(state)

        _annexer_liens_source(state)
        state.temps_ecoule_secondes = base_ecoule + (time.time() - session_debut)
        # Une seule brèche disqualifie le job : `termine` doit rester une promesse
        # fiable. On bascule sur chapitres_echoues (jamais erreurs/avertissements,
        # qui portent aussi les avertissements qualité inoffensifs).
        if state.chapitres_echoues:
            state.statut = StatutJob.ERREUR
            _journaliser(
                state,
                f"Traduction terminée avec {len(state.chapitres_echoues)} chapitre(s) en échec : "
                f"{sorted(state.chapitres_echoues)} — relancer avec « Reprendre » pour recoudre",
            )
        else:
            state.statut = StatutJob.TERMINE
            _journaliser(state, "Traduction terminée")
        sauvegarder_etat(state)

    except (AnnulationDemandee, AppelInterrompu):
        state.temps_ecoule_secondes = base_ecoule + (time.time() - session_debut)
        state.statut = StatutJob.EN_PAUSE if est_en_pause(state.job_id) else StatutJob.ANNULE
        _journaliser(
            state,
            f"Interruption — {state.derniere_section_completee}/{state.total_sections} morceaux",
        )
        sauvegarder_etat(state)
    except OllamaIndisponible as e:
        # Panne fatale d'Ollama : job en erreur (donc reprenable), sans placeholder.
        state.temps_ecoule_secondes = base_ecoule + (time.time() - session_debut)
        state.statut = StatutJob.ERREUR
        state.erreurs.append(f"Ollama indisponible : {e}")
        _journaliser(state, f"Ollama indisponible — reprise possible : {e}")
        sauvegarder_etat(state)
    except Exception as e:
        msg = f"Erreur fatale du job : {e}"
        state.erreurs.append(msg)
        journaliser_erreur(output_path, msg)
        state.statut = StatutJob.ERREUR
        state.temps_ecoule_secondes = base_ecoule + (time.time() - session_debut)
        _journaliser(state, f"Erreur fatale : {e}")
        sauvegarder_etat(state)
    finally:
        # L'historique ne doit JAMAIS faire échouer un traitement : stats.py avale ses propres erreurs.
        stats.enregistrer_traduction(state, compteurs, session_debut, len(chapitres))
        metriques.terminer()
        supprimer_job_registre(state.job_id)


# ── Point d'entrée : démarrer ou reprendre ────────────────────────────────────

def demarrer_traduction(
    source_path: str,
    langue_source: Langue,
    langue_cible: Langue,
    modele: str,
    extracteur: str = "pymupdf4llm",
    resume: bool = False,
    estimation_temps_total: float | None = None,
    chapitres_selectionnes: list[int] | None = None,
    avertissements_source: list[str] | None = None,
) -> str:
    """
    Démarre (ou reprend) un job de traduction en arrière-plan. Retourne le job_id.

    Trois modes, un seul moteur :
    - **Reprise** (`resume=True`, état existant reprenable) : termine la sélection
      d'origine (`chapitres_selectionnes` persisté), en excluant les chapitres déjà
      faits. Rejeu à cache chaud pour recoudre les trous.
    - **Ajout** (état existant, `chapitres_selectionnes` fourni, pas de resume) :
      poursuit avec de nouveaux chapitres, en append.
    - **Neuf** (sinon) : traduit la sélection donnée, ou tout le document
      (`chapitres_selectionnes=None` → tous les chapitres / le chapitre implicite).
    """
    output_path = build_output_path(source_path, modele)

    # Modèle transmis : l'état consulté est celui de CE modèle, jamais celui d'un
    # autre (voir _trouver_etat_existant). Lu AVANT tout effet : une reprise ou un
    # ajout suit les options du DOCUMENT (langues, extracteur), pas celles de la
    # requête, qui viennent d'un menu (piège 2, audit frontend du 16/11/2026).
    existing = _trouver_etat_existant(source_path, modele)
    reprendre = bool(resume and existing and existing.statut in STATUTS_REPRENABLES)
    ajout = bool(
        not resume and existing and chapitres_selectionnes is not None
        and existing.chapitres_traduits
    )
    if reprendre or ajout:
        langue_source = existing.langue_source
        langue_cible = existing.langue_cible
        extracteur = existing.extracteur_pdf or extracteur

    # Sélection vérifiée AVANT tout effet (registre, en-tête) : des index inconnus donnaient un job de 0 morceau,
    # fini `termine`, qui écrasait la sortie par son en-tête (audit api, 10/11/2026). La reprise suit la
    # sélection persistée, pas celle de la requête.
    tous_chapitres, implicite = _chapitres_ou_implicite(source_path, extracteur)
    tous_index = {c["index"] for c in tous_chapitres}
    if not resume:
        chapitres_selectionnes = _controler_choix(source_path, tous_chapitres, implicite, chapitres_selectionnes)
        if chapitres_selectionnes is None:
            ajout = False

    empreinte = _empreinte_source(source_path, tous_chapitres)
    if (reprendre or ajout) and existing.empreinte_source and empreinte and existing.empreinte_source != empreinte:
        raise SourceModifiee(
            "La source a changé depuis cette traduction (nouveau nettoyage, PDF remplacé ?) : la poursuivre mélangerait les "
            "chapitres. Retraduisez le document en entier depuis « Nouveau document »."
        )

    # Registre de la Bibliothèque — le statut réel reste lu depuis le .state.json
    from app.services.bibliotheque import enregistrer_document
    enregistrer_document(
        chemin_source=source_path,
        chemin_sortie=output_path,
        modele=modele,
        langue_source=langue_source.value,
        langue_cible=langue_cible.value,
    )
    # Double écriture (feature 328) : best-effort, ne doit jamais casser le
    # lancement d'un job — le JSON ci-dessus a déjà réussi.
    try:
        store.enregistrer_document(
            chemin_sortie=output_path,
            chemin_source=source_path,
            modele=modele,
            langue_source=langue_source.value,
            langue_cible=langue_cible.value,
        )
    except Exception as e:  # noqa: BLE001
        print(f"[traduction] enregistrement store ignoré : {e}", flush=True)

    # Après une pause ou un arrêt, les morceaux déjà faits se reprennent tels quels ; après une erreur, on retente.
    apres_pause = reprendre and existing.statut in (StatutJob.EN_PAUSE, StatutJob.EN_COURS, StatutJob.EN_ATTENTE)

    # Un état d'avant l'empreinte la reçoit maintenant : un remplacement ultérieur sera vu.
    if (reprendre or ajout) and not existing.empreinte_source:
        existing.empreinte_source = empreinte

    if reprendre:
        state = existing
        run_selection = set(state.chapitres_selectionnes or tous_index)
        state.job_id = str(uuid.uuid4())
        state.statut = StatutJob.EN_ATTENTE
        if _a_des_trous(state, output_path):
            # Trous à recoudre → on réécrit tout DANS L'ORDRE. Le cache chaud
            # (indexé par contenu) fait revenir les chapitres déjà bons
            # instantanément ; seuls les trous repartent chez Ollama.
            _ecrire_entete(output_path, modele, langue_source, langue_cible)
            state.chapitres_traduits = []
            state.chapitres_couverts = []   # recalculés avec les chapitres qui les couvrent
            state.chapitres_echoues = []
            state.sections_echouees = []
            _journaliser(state, "Rejeu à cache chaud — recoud les trous, dans l'ordre")
        elif state.chapitres_traduits:
            # Sortie propre (chapitres déjà faits, aucun trou) → on poursuit en append.
            _journaliser(
                state,
                f"Reprise additive — déjà faits : {sorted(state.chapitres_traduits)}",
            )
        else:
            # Rien de fait et pas de trou (ex. pause avant le 1er chapitre) →
            # redémarrage propre de la sélection.
            _ecrire_entete(output_path, modele, langue_source, langue_cible)
            _journaliser(state, "Reprise — redémarrage propre de la sélection")

    elif ajout:
        state = existing
        run_selection = set(chapitres_selectionnes)
        # Mémorise l'union pour qu'une future reprise connaisse toute la portée voulue.
        state.chapitres_selectionnes = sorted(
            set(state.chapitres_selectionnes or []) | run_selection
        )
        state.job_id = str(uuid.uuid4())
        state.statut = StatutJob.EN_ATTENTE
        state.temps_ecoule_secondes = 0.0  # timing propre au nouveau run
        _journaliser(
            state,
            f"Ajout de chapitres {sorted(run_selection)} — déjà faits : {sorted(state.chapitres_traduits)}",
        )
        if not os.path.exists(output_path):
            _ecrire_entete(output_path, modele, langue_source, langue_cible)

    else:
        run_selection = (
            set(chapitres_selectionnes) if chapitres_selectionnes is not None else set(tous_index)
        )
        try:
            nb_pages = compter_pages(source_path) if not source_path.lower().endswith(".md") else 0
        except Exception:
            nb_pages = 0
        state = EtatJob(
            job_id=str(uuid.uuid4()),
            chemin_pdf=source_path,
            chemin_sortie=output_path,
            langue_source=langue_source,
            langue_cible=langue_cible,
            modele_ollama=modele,
            statut=StatutJob.EN_ATTENTE,
            derniere_section_completee=0,
            total_sections=0,
            total_pages=nb_pages,
            total_mots=0,
            mots_traduits=0,
            temps_debut=time.time(),
            chapitres_selectionnes=sorted(run_selection),
            extracteur_pdf=extracteur,
            serie=uuid.uuid4().hex,
            empreinte_source=empreinte,
        )
        _repartir_a_neuf(output_path, modele, langue_source, langue_cible)

    if state.extracteur_pdf is None:
        state.extracteur_pdf = extracteur
    # Nature de la source (soumission.controler_source) : visible avec le job, sans doublon d'un run à l'autre.
    for a in avertissements_source or []:
        if a not in state.avertissements:
            state.avertissements.append(a)

    # Chapitres réellement à traduire ce run : dans la sélection, ni faits ni couverts par un ancêtre sélectionné
    # ou déjà traduit (évite de traduire deux fois le même texte).
    chapitres_a_traduire, couverts_maintenant, couverts_par = repartir_chapitres(
        tous_chapitres, run_selection, set(state.chapitres_traduits), set(state.chapitres_couverts),
    )
    if couverts_maintenant:
        state.chapitres_couverts = sorted(set(state.chapitres_couverts) | set(couverts_maintenant))
        _journaliser(state, f"Déjà couverts par une partie traduite : {couverts_maintenant}")
    if couverts_par:
        _journaliser(state, "Couverts par une partie de ce passage : "
                            + ", ".join(f"{a} → {e}" for a, e in sorted(couverts_par.items())))

    total_sc = sum(_nb_sous_chunks(c) for c in chapitres_a_traduire)
    state.total_sections = total_sc
    state.derniere_section_completee = 0
    state.total_mots = sum(len(c["contenu"].split()) for c in chapitres_a_traduire)
    state.mots_traduits = 0
    # Reculé du temps déjà passé : « écoulé » = maintenant - temps_debut reste juste après une reprise.
    state.temps_debut = time.time() - state.temps_ecoule_secondes
    state.estimation_temps_total_secondes = (
        estimation_temps_total or total_sc * SECONDES_PAR_CHUNK_ESTIME
    )

    _journaliser(
        state,
        f"Traduction de {len(chapitres_a_traduire)} chapitre(s) "
        f"{[c['index'] for c in chapitres_a_traduire]} — {total_sc} morceau·x",
    )
    _journaliser(state, "Job ajouté à la file d'attente")
    enregistrer_job(state.job_id)
    sauvegarder_etat(state)

    soumettre_travail(
        state.job_id,
        lambda: _executer_traduction(state, chapitres_a_traduire, implicite, couverts_par, apres_pause),
    )
    return state.job_id


# ── Récupération au démarrage ─────────────────────────────────────────────────

def recuperer_jobs_interrompus() -> int:
    """
    Appelée au démarrage du backend. Le registre mémoire des jobs est vide après
    un redémarrage : tout job dont le .state.json est resté `en_cours` ou `en_attente`
    a donc été interrompu. On le bascule `en_pause` pour qu'il redevienne visible
    et reprenable depuis « Nouveau document ».

    - en_cours : job coupé net en plein run (crash/arrêt serveur)
    - en_attente : job enfilé mais jamais exécuté (file vidée au redémarrage)

    Retourne le nombre de jobs récupérés.
    """
    from app.services.bibliotheque import lister_documents

    recuperes = 0
    try:
        documents = lister_documents()
    except Exception:
        return 0

    for doc in documents:
        statut = doc.get("statut")
        if statut not in (StatutJob.EN_COURS.value, StatutJob.EN_ATTENTE.value):
            continue
        etat = charger_etat(doc["chemin_sortie"])
        if etat is None or etat.statut not in (StatutJob.EN_COURS, StatutJob.EN_ATTENTE):
            continue
        etat.statut = StatutJob.EN_PAUSE
        if statut == StatutJob.EN_COURS.value:
            _journaliser(etat, "Interrompu par un arrêt du serveur — reprise possible")
        else:
            _journaliser(etat, "En attente avant redémarrage — reprise possible")
        sauvegarder_etat(etat)
        recuperes += 1
    return recuperes


def lire_statut(job_id: str, chemin: str) -> EtatJob | None:
    return _trouver_etat_existant(chemin)


def check_resume(chemin: str, modele: str = "") -> EtatJob | None:
    """État reprenable de CE modèle (piège 5) ; sans modèle, le premier trouvé (ancien comportement)."""
    return _trouver_etat_existant(chemin, modele)
