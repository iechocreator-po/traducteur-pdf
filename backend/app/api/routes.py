"""
Routes HTTP exposées par l'API. Cette couche ne contient aucune logique
métier — elle valide les entrées et délègue aux services/agents.
"""

import os
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import AfterValidator, BaseModel, Field, model_validator

from app.config.feature_flags import charger_flags, EXTRACTEURS_PDF, EXTRACTEUR_PAR_DEFAUT
from app.models.schemas import DemandeTraduction, EtatJob, EtatJobEtude, EtatJobIllustration, ResultatAnalyse
from app.services.illustration_styles import STYLE_PAR_DEFAUT, graine_du_document, liste_styles, style_choisi
from app.services import illustration_images, illustration_moteurs
from app.services.illustration_fiche import FicheVisuelle, charger_fiche, enregistrer_fiche, noms_suggeres
from app.services.illustration_prompts import OptionsPrompt
from app.services.translator import lister_modeles_disponibles
from app.api.validation import EXTENSIONS_IMAGE, resoudre_source, valider_chemin_source

router = APIRouter()


def _verifier_extracteur(valeur: str) -> str:
    """Un extracteur inconnu finissait en 500 (« Extracteur inconnu » avalé par un `except Exception`)."""
    connus = [e["id"] for e in EXTRACTEURS_PDF]
    if valeur not in connus:
        raise ValueError(f"Extracteur inconnu : {valeur!r} (attendu : {', '.join(connus)}).")
    return valeur


# Validé par Pydantic (422) sur toutes les requêtes qui en portent un.
Extracteur = Annotated[str, AfterValidator(_verifier_extracteur)]


@router.get("/health")
def health_check() -> dict[str, str]:
    modeles = lister_modeles_disponibles()
    return {
        "statut": "ok",
        "ollama_accessible": "oui" if modeles else "non",
    }


@router.get("/modeles")
def modeles_disponibles() -> dict:
    """`modeles` : les modèles utilisables (cloud seulement avec consentement) ; `cloud` : ceux d'entre eux qui
    envoient le texte hors du poste ; `recommandes` : les modèles de MODELES_RECOMMANDES installés, dans leur ordre,
    avec leur usage (qualité, rapidité) ; `defaut` : le modèle à présélectionner (None si aucun modèle)."""
    from app.config.settings import MODELES_RECOMMANDES
    from app.services.ollama_client import lister_modeles

    modeles = lister_modeles()
    noms = [m["nom"] for m in modeles]
    recommandes = []
    for r in MODELES_RECOMMANDES:
        installe = next((n for n in (r["nom"], f"{r['nom']}:latest") if n in noms), None)
        if installe:
            recommandes.append({**r, "nom": installe})
    defaut = recommandes[0]["nom"] if recommandes else (noms[0] if noms else None)
    return {"modeles": noms, "cloud": [m["nom"] for m in modeles if m["cloud"]],
            "recommandes": recommandes, "defaut": defaut}


class DemandeConsentementCloud(BaseModel):
    autorise: bool


@router.get("/reglages/cloud")
def lire_reglage_cloud() -> dict:
    """Consentement aux modèles cloud, et les modèles cloud qu'Ollama déclare (listés même sans consentement :
    l'utilisateur doit voir ce qu'il autoriserait)."""
    from app.services.ollama_client import lire_consentement, lister_modeles

    cloud = [m["nom"] for m in lister_modeles(inclure_cloud=True) if m["cloud"]]
    return {**lire_consentement(), "modeles_cloud": cloud}


@router.post("/reglages/cloud")
def ecrire_reglage_cloud(req: DemandeConsentementCloud) -> dict:
    """Donne ou retire le consentement. Retiré, tout appel à un modèle cloud est refusé dès l'envoi suivant."""
    from app.services.ollama_client import enregistrer_consentement

    enregistrer_consentement(req.autorise)
    return lire_reglage_cloud()


@router.get("/feature-flags")
def feature_flags() -> dict[str, bool]:
    return charger_flags()


@router.get("/anticipation")
def anticipation_etat() -> dict:
    """Cartes de l'onglet Anticipation, en lecture seule (voir services/anticipation.py)."""
    from app.services.anticipation import etat_lecture_seule

    return etat_lecture_seule()


@router.get("/anticipation/{id_carte}/maquette")
def anticipation_maquette(id_carte: str) -> Response:
    """HTML autonome de la page d'une carte, pour une iframe `sandbox` ; seule une page nommée par une carte sort."""
    from app.services.anticipation import entetes_maquette, html_page

    html = html_page(id_carte)
    if html is None:
        raise HTTPException(status_code=404, detail="Maquette inconnue.")
    return Response(content=html, media_type="text/html; charset=utf-8", headers=entetes_maquette())


@router.get("/config/extracteurs")
def liste_extracteurs() -> dict:
    return {"extracteurs": EXTRACTEURS_PDF, "defaut": EXTRACTEUR_PAR_DEFAUT}


@router.post("/upload")
async def uploader_document(request: Request, fichier: UploadFile = File(...)) -> dict:
    """
    Reçoit un PDF ou un Markdown depuis le navigateur (« Parcourir » / glisser-
    déposer) et l'écrit dans backend/uploads/<hash>/. Retourne le chemin absolu,
    que le frontend réinjecte tel quel dans le flux existant (analyse/traduction).
    """
    from app.api.validation import verifier_origine_upload
    from app.services import uploads

    verifier_origine_upload(request.headers.get("origin"))

    # fichier.file est le SpooledTemporaryFile sous-jacent : lecture SYNCHRONE par
    # blocs, sans rapatrier tout le fichier en RAM (un PDF scanné peut être gros).
    def lire_morceau() -> bytes:
        return fichier.file.read(1024 * 1024)

    try:
        return uploads.enregistrer_flux(lire_morceau, fichier.filename)
    except uploads.UploadInvalide as e:
        raise HTTPException(status_code=422, detail=str(e))


class ConvertRequest(BaseModel):
    chemin_pdf: str
    extracteur_pdf: Extracteur = EXTRACTEUR_PAR_DEFAUT


@router.post("/convert")
def convertir_pdf(req: ConvertRequest) -> dict:
    """Converts a PDF to Markdown using the chosen extractor. Returns the output path."""
    req.chemin_pdf = valider_chemin_source(req.chemin_pdf, extensions=(".pdf",), label="Fichier PDF")

    from app.services.pdf_extractor import convertir_et_sauvegarder

    try:
        chemin_sortie, contenu_md = convertir_et_sauvegarder(req.chemin_pdf, req.extracteur_pdf)
    except NotImplementedError as e:
        raise HTTPException(status_code=501, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erreur lors de l'extraction : {e}")

    return {"chemin_sortie": chemin_sortie, "nb_caracteres": len(contenu_md)}


@router.get("/image")
def servir_image(chemin: str):
    """
    Sert un fichier image extrait d'un PDF (Bibliothèque + export HTML du
    document traduit — le navigateur ne peut pas lire un fichier disque par
    chemin). Même garde que les autres routes de fichiers (chemin absolu,
    extension allowlistée, fichier existant).
    """
    from fastapi.responses import FileResponse
    chemin = valider_chemin_source(chemin, extensions=EXTENSIONS_IMAGE, label="Image")
    return FileResponse(chemin)


class ResumeCheckRequest(BaseModel):
    chemin_pdf: str | None = None
    chemin_md: str | None = None
    # Sans lui, l'état d'un modèle arbitraire (premier .state.json trouvé) : piège 5.
    modele_ollama: str = ""

    @model_validator(mode="after")
    def valider_source(self):
        if not self.chemin_pdf and not self.chemin_md:
            raise ValueError("chemin_pdf ou chemin_md est requis.")
        return self


class ChapitresRequest(BaseModel):
    chemin_pdf: str | None = None
    chemin_md: str | None = None
    extracteur_pdf: Extracteur = EXTRACTEUR_PAR_DEFAUT

    @model_validator(mode="after")
    def valider_source(self):
        if not self.chemin_pdf and not self.chemin_md:
            raise ValueError("chemin_pdf ou chemin_md est requis.")
        return self


def _aligner_sur_source(chemin_sortie: str, chapitres: list[dict]) -> None:
    from app.services.job_manager import charger_etat
    from app.services.pdf_extractor import aligner_niveaux_sur_source, extraire_toc_pdf, identifier_chapitres

    etat = charger_etat(chemin_sortie)
    if not etat or not etat.chemin_pdf or not os.path.isfile(etat.chemin_pdf):
        return
    try:
        source = extraire_toc_pdf(etat.chemin_pdf) or identifier_chapitres(etat.chemin_pdf, etat.extracteur_pdf)
    except Exception as e:  # noqa: BLE001 — l'arborescence devinée reste affichable
        print(f"[chapitres] niveaux source indisponibles : {e}", flush=True)
        return
    aligner_niveaux_sur_source(chapitres, source)


@router.post("/chapitres")
def lister_chapitres(req: ChapitresRequest) -> dict:
    """
    Identifie les chapitres d'un PDF ou Markdown.
    Priorité : signets PDF intégrés → fallback titres Markdown.
    """
    chemin = resoudre_source(req.chemin_pdf, req.chemin_md)

    from app.services.pdf_extractor import extraire_toc_pdf, identifier_chapitres

    # Essaie d'abord les signets PDF (TOC officielle)
    if req.chemin_pdf:
        toc = extraire_toc_pdf(req.chemin_pdf)
        if toc:
            return {"chapitres": toc, "source": "signets_pdf"}

    # Fallback : analyse des titres Markdown
    try:
        chapitres = identifier_chapitres(chemin, req.extracteur_pdf)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erreur lors de l'identification : {e}")

    # Document traduit (chapitres lus sur les marqueurs) : niveaux repris de la source, pour que la Bibliothèque
    # montre la même arborescence que « Nouveau document ». Best-effort : la source peut avoir été déplacée.
    if req.chemin_md and chapitres and "titre_traduit" in chapitres[0]:
        _aligner_sur_source(req.chemin_md, chapitres)

    # ligne_debut/ligne_fin restent exposés (ajout additif, non-destructif) : le
    # frontend en a besoin pour détecter les sous-titres imbriqués (export du
    # document complet, cf. construireDocumentHtml) — seul "contenu" est lourd
    # et retiré de cette liste, le détail par chapitre reste sur /chapitres/contenu.
    chapitres_publics = [
        {k: v for k, v in c.items() if k != "contenu"}
        for c in chapitres
    ]
    return {"chapitres": chapitres_publics, "source": "titres_markdown"}


class ChapitreContenuRequest(BaseModel):
    chemin_pdf: str | None = None
    chemin_md: str | None = None
    index: int
    extracteur_pdf: Extracteur = EXTRACTEUR_PAR_DEFAUT

    @model_validator(mode="after")
    def valider_source(self):
        if not self.chemin_pdf and not self.chemin_md:
            raise ValueError("chemin_pdf ou chemin_md est requis.")
        return self


@router.post("/chapitres/contenu")
def contenu_chapitre(req: ChapitreContenuRequest) -> dict:
    """Retourne le contenu Markdown d'un chapitre (lecture dans la Bibliothèque)."""
    chemin = resoudre_source(req.chemin_pdf, req.chemin_md)

    from app.services.pdf_extractor import chapitres_avec_contenu

    try:
        chapitres = chapitres_avec_contenu(chemin, req.extracteur_pdf)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erreur lors de l'extraction : {e}")

    chapitre = next((c for c in chapitres if c["index"] == req.index), None)
    if chapitre is None:
        raise HTTPException(status_code=404, detail=f"Chapitre {req.index} introuvable.")
    return {
        "index": chapitre["index"],
        "titre": chapitre["titre"],
        "niveau": chapitre.get("niveau", 1),
        "contenu": chapitre.get("contenu", ""),
    }


@router.get("/bibliotheque")
def bibliotheque() -> dict:
    """Documents traduits connus du registre, avec statut et progression."""
    from app.services.bibliotheque import lister_documents
    return {"documents": lister_documents()}


class SupprimerDocumentRequest(BaseModel):
    chemin_sortie: str

    @model_validator(mode="after")
    def valider(self):
        if not self.chemin_sortie.strip():
            raise ValueError("chemin_sortie est requis.")
        return self


@router.delete("/bibliotheque")
def supprimer_document(req: SupprimerDocumentRequest) -> dict:
    """
    Retire un document du registre (liste seulement — les fichiers sur disque
    sont conservés). Utilisé par le bouton « Supprimer » de chaque document
    dans « Reprendre une traduction ».
    """
    from app.services.bibliotheque import retirer_document
    retire = retirer_document(req.chemin_sortie)
    if not retire:
        raise HTTPException(status_code=404, detail="Document introuvable dans le registre.")
    return {"supprime": True}


# ── Espace disque (services/espace.py) ───────────────────────────────────────

class EspaceRequest(BaseModel):
    id: str | None = None


@router.get("/espace")
def espace_inventaire() -> dict:
    """Taille de chaque document importé et ce qui peut être libéré."""
    from app.services import espace
    return espace.inventaire()


@router.post("/espace/nettoyer")
def espace_nettoyer(req: EspaceRequest) -> dict:
    """Met à la corbeille les fichiers régénérables d'un document (ou de tous si `id` est absent)."""
    from app.services import espace
    try:
        return espace.nettoyer(req.id)
    except espace.EspaceRefuse as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/espace/supprimer")
def espace_supprimer(req: EspaceRequest) -> dict:
    """Met à la corbeille tout le dossier d'un document importé."""
    from app.services import espace
    if not req.id:
        raise HTTPException(status_code=422, detail="id est requis.")
    try:
        return espace.supprimer_dossier(req.id)
    except espace.EspaceRefuse as e:
        raise HTTPException(status_code=409, detail=str(e))


class InteretRequest(BaseModel):
    fonctionnalite: str
    email: str

    @model_validator(mode="after")
    def valider(self):
        from app.services.interet import email_valide
        if not self.fonctionnalite.strip():
            raise ValueError("fonctionnalite est requise.")
        if not email_valide(self.email):
            raise ValueError("Adresse email invalide.")
        return self


@router.post("/interet")
def manifester_interet(req: InteretRequest) -> dict:
    """Trace l'intérêt d'un utilisateur pour une fonctionnalité en développement."""
    from app.services.interet import enregistrer_interet
    enregistrer_interet(req.fonctionnalite, req.email)
    return {"statut": "enregistre"}


@router.post("/check-resume", response_model=EtatJob | None)
def check_resume(req: ResumeCheckRequest) -> EtatJob | None:
    from app.services.translation_runner import check_resume as _check
    return _check(req.chemin_md or req.chemin_pdf, req.modele_ollama)


class TranslateRequest(BaseModel):
    chemin_pdf: str | None = None
    chemin_md: str | None = None
    langue_source: str = "anglais"
    langue_cible: str = "français"
    modele_ollama: str = "llama3.1"
    extracteur_pdf: Extracteur = EXTRACTEUR_PAR_DEFAUT
    resume: bool = False
    estimation_temps_total: float | None = None
    chapitres_selectionnes: list[int] | None = None
    # Qualité observée par /analyser (« Excellente », « Correcte »…). Optionnelle
    # et purement informative : le moteur ne s'en sert pas, elle sert à ce que
    # l'indicateur reste visible pendant et après la traduction (feature 320).
    qualite: str | None = None

    @model_validator(mode="after")
    def valider_source(self):
        if not self.chemin_pdf and not self.chemin_md:
            raise ValueError("chemin_pdf ou chemin_md est requis.")
        return self


@router.post("/translate")
def translate(req: TranslateRequest) -> dict:
    """Starts or resumes a translation job (from PDF or Markdown) in background. Returns job_id and output path."""
    chemin_source = resoudre_source(req.chemin_pdf, req.chemin_md)

    from app.api.erreurs import langue_invalide
    from app.models.schemas import Langue
    from app.services.soumission import soumettre_traduction
    from app.services.translation_runner import SelectionInvalide, build_output_path

    try:
        langue_source = Langue(req.langue_source)
        langue_cible = Langue(req.langue_cible)
    except ValueError as e:
        raise langue_invalide(str(e))

    # Point d'entrée UNIQUE (principe cible ⑨) : le preflight Ollama et la clé
    # d'idempotence vivent dans `soumettre_traduction`, que le planificateur
    # emprunte aussi. Ne jamais rappeler `demarrer_traduction` directement ici —
    # c'est ainsi que le planificateur avait fini par contourner le garde (F9).
    try:
        job_id, deja_soumis = soumettre_traduction(
            source_path=chemin_source,
            langue_source=langue_source,
            langue_cible=langue_cible,
            modele=req.modele_ollama,
            extracteur=req.extracteur_pdf,
            resume=req.resume,
            estimation_temps_total=req.estimation_temps_total,
            chapitres_selectionnes=req.chapitres_selectionnes,
        )
    except SelectionInvalide as e:
        raise HTTPException(status_code=422, detail=str(e))
    chemin_sortie = build_output_path(chemin_source, req.modele_ollama)

    # Qualité observée à l'analyse (feature 320) : le frontend la connaît, le
    # backend ne la recalcule pas. On l'attache au registre pour qu'elle survive
    # au passage du lot vers « Vos traductions ». Annotation APRÈS soumission :
    # l'entrée du registre est créée par le moteur, et un échec d'annotation ne
    # doit jamais faire échouer un lancement.
    if req.qualite:
        from app.services.bibliotheque import annoter_document
        annoter_document(chemin_sortie, qualite=req.qualite)

    return {
        "job_id": job_id,
        "chemin_sortie": chemin_sortie,
        # Permet à l'interface de dire « déjà en cours » au lieu de laisser croire
        # à un second lancement (F10).
        "deja_soumis": deja_soumis,
    }


@router.post("/job/{job_id}/pause")
def pause_job(job_id: str, chemin_sortie: str | None = None) -> dict:
    """
    Demande la mise en pause d'un job en cours ou en file d'attente.

    Deux chemins :
    - chemin_sortie fourni → charger l'état depuis le disque (résilient après redémarrage)
    - sinon, chercher le job dans le registre en mémoire (rapide, cas de la pause immédiate)
    """
    from app.services.job_manager import mettre_en_pause, charger_etat, sauvegarder_etat
    from app.models.schemas import StatutJob

    # Essayer d'abord le registre en mémoire (job actif)
    if mettre_en_pause(job_id):
        return {"statut": "pause_demandee"}

    # Sinon, chercher sur disque si le chemin est fourni
    if chemin_sortie:
        etat = charger_etat(chemin_sortie)
        if etat and etat.statut in (StatutJob.EN_ATTENTE, StatutJob.EN_COURS):
            etat.statut = StatutJob.EN_PAUSE
            sauvegarder_etat(etat)
            return {"statut": "pause_demandee"}

    raise HTTPException(status_code=404, detail="Job introuvable ou déjà terminé.")



class ScheduleRequest(BaseModel):
    chemin_pdf: str | None = None
    chemin_md: str | None = None
    langue_source: str = "anglais"
    langue_cible: str = "français"
    modele_ollama: str = "llama3.1"
    extracteur_pdf: Extracteur = EXTRACTEUR_PAR_DEFAUT
    executer_a: str  # ISO 8601 datetime
    chapitres_selectionnes: list[int] | None = None

    @model_validator(mode="after")
    def valider_source(self):
        if not self.chemin_pdf and not self.chemin_md:
            raise ValueError("chemin_pdf ou chemin_md est requis.")
        return self


def _valider_planification(executer_a: str, modele: str):
    """
    Piège 11 : tout ce qui vient de l'API est validé à la création, jamais à l'échéance de nuit. Date avec fuseau
    (une date naïve était lue comme UTC, 5 h d'écart à Montréal) et pas déjà passée (elle partait aussitôt, ou
    expirait au tick suivant) ; modèle installé, si Ollama répond (sinon on ne peut pas le savoir : accepté, et
    le preflight tranchera à l'échéance). Retourne la date.
    """
    from datetime import datetime, timedelta, timezone

    try:
        date = datetime.fromisoformat(executer_a)
    except ValueError:
        raise HTTPException(status_code=422, detail="Format de date invalide (attendu ISO 8601).")
    if date.tzinfo is None:
        raise HTTPException(status_code=422, detail="Date sans fuseau horaire : attendu ISO 8601 avec Z ou ±hh:mm.")
    if date < datetime.now(timezone.utc) - timedelta(minutes=1):
        raise HTTPException(status_code=422, detail="Date déjà passée : choisissez une heure à venir.")
    from app.services.ollama_client import ModeleCloudNonAutorise, exiger_modele_autorise

    try:
        exiger_modele_autorise(modele)
    except ModeleCloudNonAutorise as e:
        raise HTTPException(status_code=422, detail=str(e))
    installes = lister_modeles_disponibles()
    if installes and modele not in installes and f"{modele}:latest" not in installes:
        raise HTTPException(status_code=422, detail=f"Modèle Ollama non installé : {modele!r}.")
    return date


def _valider_langues_planifiees(langue_source: str, langue_cible: str) -> None:
    """422 immédiat : sinon l'erreur n'éclate qu'à l'échéance (la nuit) et brûle les tentatives."""
    from app.models.schemas import Langue

    try:
        Langue(langue_source)
        Langue(langue_cible)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/schedule")
def creer_job_planifie(req: ScheduleRequest) -> dict:
    chemin_source = resoudre_source(req.chemin_pdf, req.chemin_md)

    _valider_langues_planifiees(req.langue_source, req.langue_cible)
    executer_a = _valider_planification(req.executer_a, req.modele_ollama)

    from app.services.scheduler import planifier_job
    from app.services.translation_runner import SelectionInvalide, verifier_selection_document

    try:
        verifier_selection_document(chemin_source, req.extracteur_pdf, req.chapitres_selectionnes)
    except SelectionInvalide as e:
        raise HTTPException(status_code=422, detail=str(e))
    from app.services.soumission import controler_source
    controler_source(chemin_source, req.extracteur_pdf)

    job = planifier_job(
        chemin_source=chemin_source,
        langue_source=req.langue_source,
        langue_cible=req.langue_cible,
        modele_ollama=req.modele_ollama,
        extracteur_pdf=req.extracteur_pdf,
        executer_a=executer_a,
        chapitres_selectionnes=req.chapitres_selectionnes,
    )
    return job


class ScheduleBatchRequest(BaseModel):
    chemins: list[str]
    langue_source: str = "anglais"
    langue_cible: str = "français"
    modele_ollama: str = "llama3.1"
    extracteur_pdf: Extracteur = EXTRACTEUR_PAR_DEFAUT
    executer_a: str  # ISO 8601 datetime
    # Sélection partielle par fichier (clé = chemin tel qu'envoyé dans `chemins`) : sans elle, un lot
    # planifié traduisait chaque fichier EN ENTIER, quels que soient les chapitres cochés (audit
    # frontend du 16/11/2026). Un fichier absent de la table est traduit en entier.
    chapitres_par_chemin: dict[str, list[int]] = Field(default_factory=dict)
    # Extracteur qui a produit la liste de chapitres d'un fichier : les index n'ont de sens qu'avec lui.
    extracteurs_par_chemin: dict[str, Extracteur] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valider_chemins(self):
        if not self.chemins:
            raise ValueError("Au moins un chemin de fichier est requis.")
        return self


@router.post("/schedule/batch")
def creer_jobs_planifies(req: ScheduleBatchRequest) -> dict:
    """
    Planifie plusieurs fichiers d'un coup, à la même heure de départ.
    La file d'attente séquentielle les traduira l'un après l'autre.
    """
    _valider_langues_planifiees(req.langue_source, req.langue_cible)
    executer_a = _valider_planification(req.executer_a, req.modele_ollama)

    from app.services.scheduler import planifier_job
    from app.services.translation_runner import SelectionInvalide, verifier_selection_document

    # (chemin validé, sélection, extracteur) — tout est vérifié AVANT de planifier quoi que ce soit (piège 11).
    a_planifier = []
    for brut in req.chemins:
        if not brut.strip():
            continue
        chemin = valider_chemin_source(brut.strip())
        selection = req.chapitres_par_chemin.get(brut)
        if selection is None:
            selection = req.chapitres_par_chemin.get(brut.strip())
        extracteur = req.extracteurs_par_chemin.get(brut) or req.extracteurs_par_chemin.get(brut.strip()) \
            or req.extracteur_pdf
        if selection is not None:
            try:
                verifier_selection_document(chemin, extracteur, selection)
            except SelectionInvalide as e:
                raise HTTPException(status_code=422, detail=f"{brut} : {e}")
        from app.services.soumission import controler_source
        controler_source(chemin, extracteur)
        a_planifier.append((chemin, selection, extracteur))
    if not a_planifier:
        raise HTTPException(status_code=422, detail="Au moins un chemin de fichier est requis.")

    jobs = [
        planifier_job(
            chemin_source=chemin,
            langue_source=req.langue_source,
            langue_cible=req.langue_cible,
            modele_ollama=req.modele_ollama,
            extracteur_pdf=extracteur,
            executer_a=executer_a,
            chapitres_selectionnes=selection,
        )
        for chemin, selection, extracteur in a_planifier
    ]
    return {"jobs": jobs}


@router.get("/scheduled")
def liste_jobs_planifies() -> dict:
    from app.services.scheduler import lister_jobs_planifies
    return {"jobs": lister_jobs_planifies()}


@router.get("/scheduled/tous")
def liste_tous_jobs_planifies() -> dict:
    """Tous les jobs planifiés (y compris déclenchés/annulés), pour la vue liste."""
    from app.services.scheduler import lister_tous_jobs
    return {"jobs": lister_tous_jobs()}


@router.get("/jobs/events")
async def flux_evenements_jobs(request: Request):
    """
    Flux SSE de l'état des jobs (principe cible ⑥).

    Remplace six boucles `setInterval` aux cadences et conditions d'arrêt
    divergentes, dont deux pouvaient tourner indéfiniment. Le serveur pousse, le
    client ne devine plus.

    Deux choix à ne pas « optimiser » par erreur :

    - **On n'émet que sur CHANGEMENT.** Un flux qui répète le même état chaque
      seconde coûterait plus cher que le poll qu'il remplace.
    - **On garde un battement régulier** (`: keep-alive`) même sans changement.
      Sans lui, un proxy ou le navigateur ferme une connexion inactive, et le
      client croit le backend mort alors qu'il n'a simplement rien à dire.

    Le poll reste en repli côté client : SSE indisponible ne doit jamais priver
    l'utilisateur de sa progression.
    """
    import asyncio
    import json as _json

    from fastapi.responses import StreamingResponse

    from app.services.bibliotheque import lister_documents

    async def flux():
        dernier = None
        battements = 0
        while True:
            if await request.is_disconnected():
                break
            try:
                documents = lister_documents()
            except Exception as e:
                # La garde par document rend ce cas très improbable, mais un flux
                # qui meurt en silence serait pire que le poll qu'il remplace.
                yield f"event: erreur\ndata: {_json.dumps({'message': str(e)})}\n\n"
                await asyncio.sleep(5)
                continue

            # Empreinte de ce qui intéresse l'interface : inutile de repousser un
            # document dont seule une date de mise à jour a bougé.
            instantane = [
                {
                    "chemin_sortie": d.get("chemin_sortie"),
                    "nom": d.get("nom"),
                    "statut": d.get("statut"),
                    "sections_completees": d.get("sections_completees"),
                    "total_sections": d.get("total_sections"),
                    "job_id": d.get("job_id"),
                    "nb_sections_echouees": d.get("nb_sections_echouees"),
                }
                for d in documents
            ]
            if instantane != dernier:
                dernier = instantane
                yield f"event: documents\ndata: {_json.dumps(instantane)}\n\n"
                battements = 0
            else:
                battements += 1
                if battements >= 10:  # ~20 s sans changement
                    yield ": keep-alive\n\n"
                    battements = 0
            await asyncio.sleep(2)

    return StreamingResponse(
        flux(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # Désactive la mise en tampon d'un éventuel proxy : sans ça le flux
            # arrive par paquets et perd tout son intérêt.
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/scheduler/sante")
def sante_planificateur() -> dict:
    """
    Santé du planificateur (principe cible ⑫).

    Un composant qui travaille quand personne ne regarde doit pouvoir dire qu'il
    ne travaille plus. Sans cette route, une boucle de surveillance morte n'avait
    pour seul signe qu'une ligne sur stdout toutes les 60 s, et l'interface
    affichait une liste vide indiscernable d'un « rien à faire » (F13).

    `en_panne` et `echeances_depassees` sont les deux champs à afficher : une
    échéance passée alors que le thread est vivant est une anomalie.
    """
    from app.services.persistance import corruptions_rencontrees
    from app.services.scheduler import sante

    etat = sante()
    # Les corruptions rencontrées depuis le démarrage : c'est ici qu'une perte de
    # cache autrefois silencieuse (F2) devient constatable.
    etat["corruptions"] = corruptions_rencontrees()
    return etat


@router.delete("/scheduled/{job_id}")
def supprimer_job_planifie(job_id: str) -> dict:
    """
    Retire un job de la liste des planifiées, quel que soit son statut
    (planifié, déclenché ou annulé). Permet de nettoyer la liste 1 à 1.
    """
    from app.services.scheduler import supprimer_job
    ok = supprimer_job(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Job introuvable.")
    return {"supprime": True}


class EtudeRequest(BaseModel):
    chemin_pdf: str | None = None
    chemin_md: str | None = None
    chapitres_selectionnes: list[int]
    modele_ollama: str = "llama3.1"
    extracteur_pdf: Extracteur = EXTRACTEUR_PAR_DEFAUT
    langue_fiche: str = "français"
    # 0 (ou absent) = AUTOMATIQUE : le nombre est dérivé de la longueur du
    # chapitre. Cinq points fixes pour un chapitre de livre de 50 000 caractères
    # ne pouvaient qu'être vagues. Une valeur explicite reste respectée.
    nb_points: int = Field(default=0, ge=0, le=20)
    nb_questions: int = Field(default=0, ge=0, le=20)
    # « sections » (défaut depuis le 19/8) ou « condensation ». Le nom de la
    # fiche porte la stratégie : les deux coexistent pour être comparées.
    # La valeur vient de la constante du service, pour qu'un futur changement de
    # défaut n'ait pas à être répété ici.
    strategie: str = ""
    # Quoi générer pour les chapitres sélectionnés (au moins l'un des deux) ; ce qui existe déjà n'est refait que
    # si `regenerer` (bouton « Régénérer » d'une fiche de chapitre).
    avec_points: bool = True
    avec_quiz: bool = True
    regenerer: bool = False

    @model_validator(mode="after")
    def defaut_strategie(self):
        if not self.strategie:
            from app.services.study_runner import STRATEGIE_PAR_DEFAUT
            self.strategie = STRATEGIE_PAR_DEFAUT
        return self

    @model_validator(mode="after")
    def valider_strategie(self):
        from app.services.study_runner import STRATEGIES
        if self.strategie not in STRATEGIES:
            raise ValueError(f"strategie inconnue : {self.strategie} (attendu : {', '.join(STRATEGIES)})")
        return self

    @model_validator(mode="after")
    def valider(self):
        if not self.chemin_pdf and not self.chemin_md:
            raise ValueError("chemin_pdf ou chemin_md est requis.")
        if not self.chapitres_selectionnes:
            raise ValueError("Au moins un chapitre doit être sélectionné.")
        if not (self.avec_points or self.avec_quiz):
            raise ValueError("Rien à générer : choisis les points clés, le quiz, ou les deux.")
        return self


@router.post("/etude")
def generer_fiche_etude(req: EtudeRequest) -> dict:
    """
    Enfile la génération d'une fiche d'étude (points à retenir et/ou questions de
    compréhension) pour les chapitres sélectionnés. Les chapitres déjà générés
    sont conservés ; seul ce qui manque est fait (tout, avec `regenerer`).
    `taches` = 0 : rien à faire, rien n'a été enfilé.
    """
    chemin_source = resoudre_source(req.chemin_pdf, req.chemin_md)

    from app.services.study_runner import demarrer_etude

    try:
        etat = demarrer_etude(
            source_path=chemin_source,
            chapitres_selectionnes=req.chapitres_selectionnes,
            modele=req.modele_ollama,
            langue_fiche=req.langue_fiche,
            strategie=req.strategie,
            nb_points=req.nb_points,
            nb_questions=req.nb_questions,
            extracteur=req.extracteur_pdf,
            avec_points=req.avec_points,
            avec_quiz=req.avec_quiz,
            regenerer=req.regenerer,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {"job_id": etat.job_id, "chemin_sortie": etat.chemin_sortie, "taches": etat.total_etapes}


@router.post("/etude/estimation")
def estimer_fiche_etude(req: EtudeRequest) -> dict:
    """
    Ce que ferait `POST /etude` avec ces options (chapitres et étapes à traiter, caractères) et sa durée estimée
    d'après les fiches déjà mesurées (Chronique). Ne lance rien. Sous 3 fiches comparables : « insuffisant »,
    jamais un chiffre inventé.
    """
    chemin_source = resoudre_source(req.chemin_pdf, req.chemin_md)

    from app.services.study_runner import decrire_base_estimation, estimer_etude, planifier_etude

    try:
        chapitres, contenus = planifier_etude(
            chemin_source, req.chapitres_selectionnes, req.modele_ollama, req.langue_fiche, req.strategie,
            req.avec_points, req.avec_quiz, req.regenerer, req.extracteur_pdf,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    est = estimer_etude(chapitres, contenus, req.modele_ollama, req.strategie, req.avec_points, req.avec_quiz)
    return {**est, "description_base": decrire_base_estimation(est)}


class IllustrationRequest(BaseModel):
    chemin_md: str
    chapitres_selectionnes: list[int]
    # Absent : le modèle qui a traduit le document (jamais un menu, piège 2).
    modele_ollama: str | None = None
    regenerer: bool = False

    @model_validator(mode="after")
    def valider(self):
        if not self.chemin_md.strip():
            raise ValueError("chemin_md est requis.")
        if self.modele_ollama is not None and not self.modele_ollama.strip():
            raise ValueError("modele_ollama ne peut pas être vide.")
        return self


@router.post("/illustration")
def extraire_scenes_illustration(req: IllustrationRequest) -> dict:
    """
    Enfile l'extraction des scènes illustrables des chapitres TRADUITS choisis (épopée E16, flag `illustration_recit`).
    Les chapitres déjà analysés sont gardés (tous refaits avec `regenerer`). `taches` = 0 : rien à faire.
    """
    _exiger_flag("illustration_recit")
    chemin_sortie = resoudre_source(None, req.chemin_md, extensions=(".md",))

    from app.services.illustration_runner import demarrer_illustration

    try:
        etat = demarrer_illustration(
            chemin_sortie, req.chapitres_selectionnes, (req.modele_ollama or "").strip(), req.regenerer,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {"job_id": etat.job_id, "chemin_sortie": etat.chemin_sortie, "taches": etat.total_etapes}


@router.get("/illustration/statut", response_model=EtatJobIllustration | None)
def statut_illustration(chemin_md: str) -> EtatJobIllustration | None:
    """État (et scènes) de l'extraction pour ce document traduit. Reste ouvert flag éteint : une extraction déjà faite se lit."""
    chemin_sortie = resoudre_source(None, chemin_md, extensions=(".md",))

    from app.services.illustration_runner import lire_statut_illustration

    return lire_statut_illustration(chemin_sortie)


class PromptsIllustrationRequest(BaseModel):
    chemin_md: str
    # Vide ou absent : tous les chapitres qui ont des scènes.
    chapitres: list[int] | None = None
    options: OptionsPrompt = Field(default_factory=OptionsPrompt)

    @model_validator(mode="after")
    def valider(self):
        if not self.chemin_md.strip():
            raise ValueError("chemin_md est requis.")
        return self


def _etat_illustration_avec_scenes(chemin_md: str) -> EtatJobIllustration:
    _exiger_flag("illustration_recit")
    chemin_sortie = resoudre_source(None, chemin_md, extensions=(".md",))

    from app.services.illustration_runner import lire_statut_illustration

    etat = lire_statut_illustration(chemin_sortie)
    if etat is None or not any(c.scenes for c in etat.chapitres):
        raise HTTPException(status_code=404, detail="Aucune scène extraite pour ce document : lance d'abord l'extraction.")
    return etat


@router.post("/illustration/prompts")
def prompts_illustration(req: PromptsIllustrationRequest) -> dict:
    """Un prompt d'image par scène (composé, sans appel au modèle). Rien n'est envoyé à Midjourney : l'utilisateur copie."""
    from app.services.illustration_prompts import lister_prompts

    etat = _etat_illustration_avec_scenes(req.chemin_md)
    return {"prompts": lister_prompts(etat, req.options, req.chapitres, charger_fiche(etat.chemin_sortie))}


@router.post("/illustration/export")
def export_illustration(req: PromptsIllustrationRequest) -> dict:
    """Document Markdown des prompts (par chapitre), que le navigateur propose en téléchargement."""
    from app.services.illustration_prompts import exporter_markdown

    etat = _etat_illustration_avec_scenes(req.chemin_md)
    base = os.path.splitext(os.path.basename(etat.chemin_sortie))[0]
    suffixe = "_".join(str(i) for i in sorted(req.chapitres)) if req.chapitres else "tout"
    return {"nom": f"{base}_prompts_ch{suffixe}.md", "markdown": exporter_markdown(etat, req.options, req.chapitres, charger_fiche(etat.chemin_sortie))}


@router.get("/illustration/styles")
def styles_illustration() -> dict:
    """Préréglages de style : un par document, appliqué à toutes ses scènes."""
    _exiger_flag("illustration_recit")
    return {"styles": liste_styles(), "defaut": STYLE_PAR_DEFAUT}


@router.get("/illustration/fiche")
def lire_fiche_illustration(chemin_md: str) -> dict:
    """Fiche visuelle du document (personnages, lieux, style) et noms des scènes extraites pas encore décrits."""
    from app.services.illustration_runner import lire_statut_illustration

    _exiger_flag("illustration_recit")
    chemin_sortie = resoudre_source(None, chemin_md, extensions=(".md",))
    fiche = charger_fiche(chemin_sortie)
    return {"fiche": fiche, "suggestions": noms_suggeres(lire_statut_illustration(chemin_sortie), fiche)}


class FicheIllustrationRequest(BaseModel):
    chemin_md: str
    fiche: FicheVisuelle

    @model_validator(mode="after")
    def valider(self):
        if not self.chemin_md.strip():
            raise ValueError("chemin_md est requis.")
        return self


@router.put("/illustration/fiche")
def enregistrer_fiche_illustration(req: FicheIllustrationRequest) -> dict:
    """Enregistre la fiche (remplace la précédente). Les entrées sans description sont gardées : le nom reste suggéré."""
    _exiger_flag("illustration_recit")
    chemin_sortie = resoudre_source(None, req.chemin_md, extensions=(".md",))
    return {"fiche": enregistrer_fiche(chemin_sortie, req.fiche)}


def _chemin_et_etat_illustration(chemin_md: str):
    from app.services.illustration_runner import lire_statut_illustration

    _exiger_flag("illustration_recit")
    chemin_sortie = resoudre_source(None, chemin_md, extensions=(".md",))
    return chemin_sortie, lire_statut_illustration(chemin_sortie)


@router.get("/illustration/images")
def images_illustration(chemin_md: str) -> dict:
    """Scènes qui ont une image rattachée : {id: {taille_octets, version}}."""
    chemin_sortie, etat = _chemin_et_etat_illustration(chemin_md)
    return {"images": illustration_images.lister_images(chemin_sortie, etat)}


@router.post("/illustration/image")
async def envoyer_image_illustration(
    request: Request, chemin_md: Annotated[str, Form()], scene: Annotated[str, Form()],
    fichier: UploadFile = File(...),
) -> dict:
    """Rattache une image (PNG, JPEG, WebP) à une scène ; remplace la précédente. Garde `Origin` comme /upload."""
    from app.api.validation import verifier_origine_upload

    verifier_origine_upload(request.headers.get("origin"))
    chemin_sortie, etat = _chemin_et_etat_illustration(chemin_md)
    try:
        return illustration_images.enregistrer_image(
            chemin_sortie, etat, scene, lambda: fichier.file.read(1024 * 1024),
        )
    except illustration_images.ImageInvalide as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/illustration/image")
def lire_image_illustration(chemin_md: str, scene: str):
    """Sert l'image d'une scène (le navigateur ne lit pas le disque). 404 sans image."""
    from fastapi.responses import FileResponse

    chemin_sortie, _ = _chemin_et_etat_illustration(chemin_md)
    chemin = illustration_images.trouver_image(chemin_sortie, scene)
    if chemin is None:
        raise HTTPException(status_code=404, detail="Aucune image pour cette scène.")
    ext = os.path.splitext(chemin)[1].lstrip(".")
    return FileResponse(chemin, media_type=illustration_images.media_type(ext), headers={"Cache-Control": "no-cache"})


@router.delete("/illustration/image")
def retirer_image_illustration(chemin_md: str, scene: str) -> dict:
    """Retire l'image d'une scène (le fichier seulement ; la scène et son prompt restent)."""
    chemin_sortie, _ = _chemin_et_etat_illustration(chemin_md)
    if not illustration_images.retirer_image(chemin_sortie, scene):
        raise HTTPException(status_code=404, detail="Aucune image pour cette scène.")
    return {"ok": True}


# ── Moteurs d'image (#619 ComfyUI local, #620 API cloud avec consentement) ──────────────────────────────────────

@router.get("/illustration/moteurs")
def moteurs_illustration() -> dict:
    """Moteurs d'image et leur état réel (joignable ou non, avec la raison) + réglages sans la clé."""
    _exiger_flag("illustration_recit")
    return {"moteurs": illustration_moteurs.etats_moteurs(), "reglages": illustration_moteurs.reglages_publics()}


class ReglagesMoteursRequest(BaseModel):
    comfyui_url: str | None = None
    comfyui_checkpoint: str | None = None
    cloud_url: str | None = None
    cloud_modele: str | None = None
    cloud_cle: str | None = None
    retirer_cle: bool = False


@router.put("/illustration/reglages")
def regler_moteurs_illustration(req: ReglagesMoteursRequest) -> dict:
    """Enregistre les réglages fournis. La clé n'est jamais renvoyée : seulement « définie »."""
    _exiger_flag("illustration_recit")
    try:
        return illustration_moteurs.enregistrer_reglages(**req.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


class ConsentementImageRequest(BaseModel):
    autorise: bool


@router.post("/illustration/reglages/cloud")
def consentement_cloud_illustration(req: ConsentementImageRequest) -> dict:
    """Donne ou retire le consentement à envoyer le texte des scènes à l'API cloud. Vérifié à chaque envoi."""
    _exiger_flag("illustration_recit")
    try:
        return illustration_moteurs.enregistrer_consentement_cloud(req.autorise)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/illustration/reglages/cloud/verifier")
def verifier_cloud_illustration() -> dict:
    """Vérifie la clé et liste les modèles d'image du fournisseur. N'envoie aucun texte du récit : pas de consentement requis."""
    _exiger_flag("illustration_recit")
    try:
        return illustration_moteurs.moteurs()["cloud"].verifier()
    except illustration_moteurs.MoteurIndisponible as e:
        raise HTTPException(status_code=409, detail=str(e))
    except illustration_moteurs.GenerationEchouee as e:
        raise HTTPException(status_code=502, detail=str(e))


class GenererImageRequest(BaseModel):
    chemin_md: str
    scene: str
    moteur: Literal["comfyui", "cloud"]
    options: OptionsPrompt = Field(default_factory=OptionsPrompt)
    variation: bool = False   # True : tirage au hasard (« Regénérer ») ; False : le tirage du document


@router.post("/illustration/generer")
def generer_image_illustration(req: GenererImageRequest) -> dict:
    """
    Enfile la génération de l'image d'UNE scène par le moteur choisi (jamais Midjourney : pas d'API publique). Moteur
    non joignable, clé absente ou consentement manquant : 409 avec la raison, aucune image factice, aucun repli sur un
    autre moteur. L'image générée remplace celle de la scène.
    """
    import io

    from app.services.illustration_prompts import corps_prompt

    chemin_sortie, etat = _chemin_et_etat_illustration(req.chemin_md)
    scene = next((s for c in (etat.chapitres if etat else []) for s in c.scenes if s.id == req.scene), None)
    if scene is None:
        raise HTTPException(status_code=422, detail="Scène inconnue : extrais d'abord les scènes de ce chapitre.")
    fiche = charger_fiche(chemin_sortie)
    prompt = corps_prompt(scene, req.options, fiche)
    preset = style_choisi(fiche.style_id, fiche.style)

    def ecrire(octets: bytes) -> None:
        illustration_moteurs.exiger_scene_inchangee(chemin_sortie, scene)
        illustration_images.enregistrer_image(chemin_sortie, etat, req.scene, io.BytesIO(octets).read)

    try:
        job_id = illustration_moteurs.demarrer_generation(
            chemin_sortie, req.scene, req.moteur, prompt, req.options.ratio, ecrire,
            negatif=preset["negatif"] if preset else "",
            graine=None if req.variation else graine_du_document(chemin_sortie, fiche.graine))
    except illustration_moteurs.MoteurIndisponible as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"job_id": job_id}


@router.get("/illustration/generer/statut")
def statut_generation_illustration(job_id: str) -> dict:
    _exiger_flag("illustration_recit")
    g = illustration_moteurs.etat_generation(job_id)
    if g is None:
        raise HTTPException(status_code=404, detail="Génération inconnue.")
    return {k: g[k] for k in ("job_id", "scene", "moteur", "statut", "erreur")}


@router.get("/etude/statut", response_model=EtatJobEtude | None)
def statut_etude(
    chemin_source: str, modele: str = "", strategie: str = "",
) -> EtatJobEtude | None:
    """
    État du job de fiche pour ce document.

    `modele` et `strategie` sont optionnels — sans eux, on retourne la fiche la
    plus récente, comme avant. Les fournir cible UNE fiche précise, ce qui est
    indispensable dès qu'il en existe deux pour le même document : sinon
    l'interface en affiche une au hasard.
    """
    from app.services.study_runner import lire_statut_etude
    return lire_statut_etude(chemin_source, modele, strategie)


class GlossaireRequest(BaseModel):
    termes: list[str]


@router.get("/glossaire")
def lire_glossaire() -> dict:
    """Retourne les termes du glossaire (jamais traduits)."""
    from app.services.glossaire import charger_termes
    return {"termes": charger_termes()}


@router.put("/glossaire")
def modifier_glossaire(req: GlossaireRequest) -> dict:
    """Remplace le glossaire par la liste fournie (nettoyée et dédupliquée)."""
    from app.services.glossaire import sauvegarder_termes
    return {"termes": sauvegarder_termes(req.termes)}


class TTSExtraitRequest(BaseModel):
    texte: str
    moteur: str
    voix: str
    langue: str = "français"


class TTSGenerationRequest(BaseModel):
    chemin_md: str
    moteur: str
    voix: str
    langue: str = "français"


@router.get("/tts/moteurs")
def moteurs_tts() -> dict:
    """Moteurs TTS locaux, leurs voix et leur disponibilité (dropdowns UI)."""
    from app.services.tts import lister_moteurs
    return {"moteurs": lister_moteurs()}


@router.post("/tts/extrait")
def ecouter_extrait(req: TTSExtraitRequest) -> Response:
    """Synthétise un court extrait et renvoie le WAV (pour écoute directe)."""
    if not req.texte.strip():
        raise HTTPException(status_code=422, detail="Le texte est vide.")
    from app.services.tts import synthetiser_extrait_wav
    try:
        wav = synthetiser_extrait_wav(req.texte, req.moteur, req.voix, req.langue)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erreur de synthèse : {e}")
    return Response(content=wav, media_type="audio/wav")


@router.post("/tts")
def generer_audio(req: TTSGenerationRequest) -> dict:
    """Enfile la génération audio d'un fichier Markdown complet."""
    req.chemin_md = valider_chemin_source(
        req.chemin_md, extensions=(".md",), label="Fichier Markdown"
    )
    from app.services.tts_runner import demarrer_generation_audio
    try:
        etat = demarrer_generation_audio(req.chemin_md, req.moteur, req.voix, req.langue)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {"job_id": etat["job_id"], "chemin_sortie": etat["chemin_sortie"]}


@router.get("/tts/statut")
def statut_audio(chemin_md: str) -> dict | None:
    """État du job audio le plus récent pour ce fichier source."""
    from app.services.tts_runner import lire_etat
    return lire_etat(chemin_md)


@router.get("/tts/audio")
def telecharger_audio(chemin_wav: str):
    """
    Sert un fichier audio généré (lecture dans la barre audio de la Bibliothèque —
    le navigateur ne peut pas lire un fichier disque par chemin).
    """
    from fastapi.responses import FileResponse
    if not chemin_wav.lower().endswith(".wav"):
        raise HTTPException(status_code=422, detail="Seuls les fichiers .wav générés sont servis.")
    if not os.path.exists(chemin_wav):
        raise HTTPException(status_code=404, detail="Fichier audio introuvable.")
    return FileResponse(chemin_wav, media_type="audio/wav", filename=os.path.basename(chemin_wav))


# ── Historique des traitements (onglet « Chronique ») ────────────────────────

_TYPES_STATS = ("traduction", "etude")


@router.get("/stats/traitements")
def historique_traitements(type: str | None = None, limite: int = 300) -> dict:
    """
    Historique des passages du moteur (traduction, fiche d'étude) : une ligne par passage avec
    taille du texte, modèle, jetons, durées ; plus des agrégats par modèle (vitesse médiane).
    Les colonnes « non mesurées » (lignes reconstituées) valent null, jamais 0.
    """
    if type is not None and type not in _TYPES_STATS:
        raise HTTPException(status_code=422, detail=f"type inconnu : {type} (attendu : {', '.join(_TYPES_STATS)})")
    from app.services import stats

    return {
        "runs": stats.lister_runs(type, limite),
        "agregats": stats.agreger(stats.lister_runs(type, 5000)),
    }


@router.post("/stats/reconstituer")
def reconstituer_historique() -> dict:
    """Crée des lignes « reconstituées » pour les documents déjà traduits (durée et mots du
    .state.json ; ni jetons ni durée de calcul). Idempotent."""
    from app.services import stats

    return {"ajoutes": stats.reconstituer_depuis_documents()}


@router.get("/stats/durees")
def durees_de_traduction(chemin_source: str) -> dict:
    """Durée de traduction du document entier avec chaque modèle recommandé installé, d'après la Chronique. Sous 3
    traductions mesurées pour un modèle : « insuffisant »."""
    chemin = valider_chemin_source(chemin_source, extensions=(".pdf", ".md"), label="Document")

    import fitz

    from app.config.settings import MODELES_RECOMMANDES
    from app.services import stats
    from app.services.ollama_client import lister_modeles

    if chemin.lower().endswith(".md"):
        with open(chemin, encoding="utf-8", errors="replace") as f:
            texte = f.read()
    else:
        # Seul le nombre de caractères compte : la lecture brute suffit (0,1 s), contre 27 s pour 10 pages avec
        # l'extraction Markdown complète, à quelques pour cent près.
        with fitz.open(chemin) as pdf:
            texte = "".join(page.get_text() for page in pdf)
    installes = {m["nom"] for m in lister_modeles()}
    modeles = [m for m in MODELES_RECOMMANDES if m["nom"] in installes]
    caracteres = len(texte.strip())
    return {"durees": stats.durees_traduction(caracteres, modeles) if caracteres else []}


@router.get("/stats/estimation")
def estimation_duree(modele: str, caracteres: int | None = None, mots: int | None = None,
                     type: str = "traduction", strategie: str | None = None, parties: str | None = None) -> dict:
    """Durée estimée d'un traitement d'après ce que le même modèle a réellement coûté (fourchette
    en quartiles). Répond « insuffisant » sous 3 échantillons plutôt qu'un chiffre trompeur."""
    if type not in _TYPES_STATS:
        raise HTTPException(status_code=422, detail=f"type inconnu : {type}")
    if not caracteres and not mots:
        raise HTTPException(status_code=422, detail="caracteres ou mots est requis.")
    from app.services import stats

    return stats.estimer(modele, caracteres=caracteres, mots=mots, type_=type, strategie=strategie, parties=parties)


# ── Scan multi-colonnes (Laboratoire) ────────────────────────────────────────

class ScanColonnesRequest(BaseModel):
    chemin_pdf: str
    page_debut: int | None = Field(default=None, ge=1)
    page_fin: int | None = Field(default=None, ge=1)
    langue_ocr: str = "eng"
    # "auto" : double page si la page est nettement plus large que haute ; "oui"/"non" imposent.
    double_page: str = Field(default="auto", pattern="^(auto|oui|non)$")


def _double_page(valeur: str) -> bool | None:
    return {"auto": None, "oui": True, "non": False}[valeur]


@router.post("/labo/scan-colonnes")
def lancer_scan_colonnes(req: ScanColonnesRequest) -> dict:
    """
    Enfile le nettoyage d'un PDF scanné à colonnes : l'OCR est refait région par
    région (colonnes, encadrés, titres numérotés) au lieu de reprendre la couche
    texte du scan. Écrit `<nom>_scan_colonnes.md` à côté du PDF ; les pages déjà
    traitées d'un passage précédent sont reprises, pas refaites. SANS LLM.
    Flag désactivé : on ne LANCE plus rien ; statut et annulation restent ouverts pour un scan déjà parti.
    """
    _exiger_flag("extraction_scan_colonnes")
    chemin = valider_chemin_source(req.chemin_pdf, extensions=(".pdf",), label="PDF scanné")
    from app.services.scan_colonnes import ScanColonnesEchec, demarrer_scan

    try:
        etat = demarrer_scan(chemin, req.page_debut, req.page_fin, req.langue_ocr,
                             double_page=_double_page(req.double_page))
    except ScanColonnesEchec as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {k: etat[k] for k in ("job_id", "chemin_sortie", "pages_total", "page_debut", "page_fin")}


@router.get("/labo/scan-colonnes/statut")
def statut_scan_colonnes(chemin_pdf: str) -> dict | None:
    """État du dernier nettoyage de ce PDF (None si aucun)."""
    chemin = valider_chemin_source(chemin_pdf, extensions=(".pdf",), label="PDF scanné")
    from app.services.scan_colonnes import lire_etat

    return lire_etat(chemin)


@router.post("/labo/scan-colonnes/annuler")
def annuler_scan_colonnes(chemin_pdf: str) -> dict:
    """
    Arrête le nettoyage en cours ou en file de ce PDF. Les pages déjà traitées sont conservées :
    relancer le scan les reprend au lieu de les refaire (c'est ce qui rend l'arrêt « reprenable »).
    """
    chemin = valider_chemin_source(chemin_pdf, extensions=(".pdf",), label="PDF scanné")
    from app.services.job_manager import demander_annulation
    from app.services.scan_colonnes import lire_etat

    etat = lire_etat(chemin)
    if not etat or etat.get("statut") not in ("en_attente", "en_cours"):
        raise HTTPException(status_code=409, detail="Aucun nettoyage en cours pour ce PDF.")
    return {"annulation_demandee": demander_annulation(etat["job_id"])}


@router.post("/labo/scan-colonnes/reinitialiser")
def reinitialiser_scan_colonnes(chemin_pdf: str) -> dict:
    """
    Repart de zéro pour ce PDF : efface les pages en cache, le Markdown produit et l'état du nettoyage.
    Le PDF d'origine n'est pas touché. 409 si un nettoyage tourne ou si une traduction a ce Markdown pour source.
    """
    chemin = valider_chemin_source(chemin_pdf, extensions=(".pdf",), label="PDF scanné")
    from app.services.scan_colonnes import ScanColonnesEchec, reinitialiser

    try:
        supprimes = reinitialiser(chemin)
    except ScanColonnesEchec as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"supprimes": supprimes}


@router.get("/labo/scan-colonnes/apercu")
def apercu_scan_colonnes(chemin_pdf: str, page: int = 1, double_page: str = "auto", edition: bool = False):
    """
    PNG d'UNE page avec les régions détectées (gouttière, colonnes, encadrés,
    candidats-titres), sans OCR : à regarder AVANT de lancer un long traitement.
    """
    chemin = valider_chemin_source(chemin_pdf, extensions=(".pdf",), label="PDF scanné")
    from app.services.scan_colonnes import ScanColonnesEchec, apercu_pdf

    try:
        png = apercu_pdf(chemin, page, _double_page(double_page) if double_page in ("auto", "oui", "non") else None,
                         edition)
    except ScanColonnesEchec as e:
        raise HTTPException(status_code=422, detail=str(e))
    return Response(content=png, media_type="image/png")


@router.get("/labo/scan-colonnes/geometrie")
def geometrie_scan_colonnes(chemin_pdf: str, page: int = 1, double_page: str = "auto") -> dict:
    """
    Régions d'UNE page en données (gouttière, colonnes et mode de chaque demi-page, illustrations, alertes
    de détection, réglage manuel en vigueur) : c'est ce que l'éditeur de l'aperçu rend déplaçable.
    Coordonnées en pixels du rendu à 200 dpi, celles du PNG de l'aperçu.
    """
    chemin = valider_chemin_source(chemin_pdf, extensions=(".pdf",), label="PDF scanné")
    from app.services.scan_colonnes import ScanColonnesEchec, geometrie_pdf

    try:
        return geometrie_pdf(chemin, page, _double_page(double_page) if double_page in ("auto", "oui", "non") else None)
    except ScanColonnesEchec as e:
        raise HTTPException(status_code=422, detail=str(e))


class ReglagePageRequest(BaseModel):
    chemin_pdf: str
    page: int = Field(ge=1)
    reglage: dict | None = None     # None : la page revient à la détection automatique


@router.put("/labo/scan-colonnes/reglage-page")
def reglage_page_scan_colonnes(req: ReglagePageRequest) -> dict:
    """
    Enregistre les régions posées à la main pour une page (mode de chaque demi-page, gouttière, bornes des
    colonnes, illustrations retirées) dans `<nom>_scan_colonnes_regions.json`, à côté du PDF. Le prochain
    nettoyage refait cette page seulement. 409 pendant un nettoyage.
    """
    _exiger_flag("extraction_scan_colonnes")
    chemin = valider_chemin_source(req.chemin_pdf, extensions=(".pdf",), label="PDF scanné")
    from app.services.scan_colonnes import ScanColonnesEchec, enregistrer_reglage_page, nombre_de_pages

    try:
        if req.page > nombre_de_pages(chemin):
            raise HTTPException(status_code=422, detail="Page hors du document.")
        return {"reglage": enregistrer_reglage_page(chemin, req.page, req.reglage)}
    except ScanColonnesEchec as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/labo/scan-colonnes/info")
def info_scan_colonnes(chemin_pdf: str) -> dict:
    """Nombre de pages + disponibilité de Tesseract et de ses langues (lecture seule, rapide)."""
    chemin = valider_chemin_source(chemin_pdf, extensions=(".pdf",), label="PDF scanné")
    from app.services.scan_colonnes import ScanColonnesEchec, langues_tesseract, nombre_de_pages, tesseract_disponible

    try:
        pages = nombre_de_pages(chemin)
    except ScanColonnesEchec as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {"pages": pages, "tesseract": tesseract_disponible(), "langues": langues_tesseract()}


# ── Reconstruction d'un scan traduit (PDF mis en page + HTML interactif) ─────

def _exiger_flag(nom: str) -> None:
    if not charger_flags().get(nom, False):
        raise HTTPException(status_code=403, detail=f"Fonctionnalité désactivée (flag {nom}).")


# ── Découpe d'un PDF en sections (Laboratoire) ───────────────────────────────

class DecoupeRequest(BaseModel):
    chemin_pdf: str
    # « pages » : sections de N pages ; « chapitres » : une section par chapitre détecté (N ignoré).
    mode: Literal["pages", "chapitres"] = "pages"
    # strict : « 12 » ou true ne passent pas pour un nombre de pages ; 12.5 non plus.
    pages_par_section: int | None = Field(default=None, ge=1, le=100_000, strict=True)
    remplacer: bool = False


@router.get("/labo/decoupe/plan")
def planifier_decoupe(chemin_pdf: str, pages_par_section: int | None = None,
                      mode: Literal["pages", "chapitres"] = "pages") -> dict:
    """Aperçu : sections prévues (titres détectés en mode chapitres), fichiers déjà présents. N'écrit rien."""
    _exiger_flag("decoupe_pdf")
    chemin = valider_chemin_source(chemin_pdf, extensions=(".pdf",), label="PDF")
    from app.services.decoupe import DecoupeInvalide, planifier
    try:
        return planifier(chemin, pages_par_section, mode)
    except DecoupeInvalide as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/labo/decoupe")
def lancer_decoupe(req: DecoupeRequest) -> dict:
    """Écrit `<base>_section_NN_pXXX-YYY.pdf` à côté du PDF, qui n'est jamais modifié. 409 si la même découpe existe."""
    _exiger_flag("decoupe_pdf")
    chemin = valider_chemin_source(req.chemin_pdf, extensions=(".pdf",), label="PDF")
    from app.services.decoupe import DecoupeInvalide, SectionsExistantes, decouper
    try:
        return decouper(chemin, req.pages_par_section, req.remplacer, req.mode)
    except SectionsExistantes as e:
        raise HTTPException(status_code=409, detail=str(e))
    except DecoupeInvalide as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/reconstruction/info")
def info_reconstruction(chemin_sortie: str) -> dict:
    """
    Exports « mis en page » disponibles ? Scan multi-colonnes → reconstruction (mode « scan ») ; tout autre document
    → export recomposé (mode « document », services/export_document.py). Lecture seule, rapide.
    """
    chemin = valider_chemin_source(chemin_sortie, extensions=(".md",), label="Traduction")
    from app.services import export_document, reconstruction
    try:
        reconstruction.localiser(chemin)
    except reconstruction.PasUnScan:
        return export_document.info(chemin)
    except reconstruction.ReconstructionImpossible:
        pass   # scan aux fichiers manquants : info() en donne la raison
    return {"mode": "scan", **reconstruction.info(chemin)}


@router.post("/reconstruction/{format_sortie}")
def generer_reconstruction(format_sortie: str, chemin_sortie: str, titre: str | None = None) -> dict:
    """
    Écrit à côté de la traduction `_mise_en_page.pdf` (format=pdf) ou `_interactif.html` (format=html), pour un scan
    (reconstruction) comme pour un document natif (export recomposé). Synchrone : quelques secondes pour un scan de
    3 pages ; de l'ordre de la minute pour un livre entier en PDF. format=docx : `_mise_en_page.docx`, texte recomposé
    pour tous les documents, scans compris (services/export_word.py).
    """
    _exiger_flag("reconstruction_scan")
    if format_sortie not in ("pdf", "html", "docx"):
        raise HTTPException(status_code=404, detail="Format inconnu (pdf, html ou docx).")
    chemin = valider_chemin_source(chemin_sortie, extensions=(".md",), label="Traduction")
    from app.services import export_document, export_word, reconstruction

    try:
        if format_sortie == "docx":
            return export_word.generer_docx(chemin, titre=titre)
        try:
            if format_sortie == "pdf":
                return reconstruction.generer_pdf(chemin)
            return reconstruction.generer_html(chemin, titre=titre)
        except reconstruction.PasUnScan:
            # Document natif : pas de géométrie de scan, le texte traduit est recomposé (A4 / page continue).
            if format_sortie == "pdf":
                return export_document.generer_pdf(chemin, titre=titre)
            return export_document.generer_html(chemin, titre=titre)
    except (reconstruction.ReconstructionImpossible, export_document.ExportImpossible) as e:
        raise HTTPException(status_code=409, detail=str(e))


# ── Calque : PDF à couche texte, fond conservé, texte traduit reposé (épopée E17) ─

class CalqueRequest(BaseModel):
    chemin_pdf: str
    langue_source: str = "anglais"
    langue_cible: str = "français"
    modele_ollama: str = "llama3.1"
    # Numéros de pages à partir de 1 ; absent = tout le document. Utile pour essayer sur quelques pages.
    pages: list[int] | None = Field(default=None, max_length=5000)


@router.post("/calque")
def lancer_calque(req: CalqueRequest) -> dict:
    """
    Lance le calque en tâche de fond (file d'attente commune, avec les traductions). Écrit `_calque.pdf` à côté de la
    traduction de ce document et de ce modèle. 422 `calque_impossible` si le PDF n'a aucun texte à reprendre, ou si Tesseract (ou sa langue) manque pour un scan.
    """
    _exiger_flag("export_calque")
    chemin = valider_chemin_source(req.chemin_pdf, extensions=(".pdf",), label="PDF")
    from app.api.erreurs import langue_invalide
    from app.models.schemas import Langue
    from app.services.calque_runner import soumettre_calque

    try:
        langue_source, langue_cible = Langue(req.langue_source), Langue(req.langue_cible)
    except ValueError as e:
        raise langue_invalide(str(e))
    job_id, chemin_sortie, deja_soumis = soumettre_calque(
        chemin, langue_source, langue_cible, req.modele_ollama, pages=req.pages)
    return {"job_id": job_id, "chemin_sortie": chemin_sortie, "deja_soumis": deja_soumis}


class ZonesCalqueRequest(BaseModel):
    chemin_pdf: str
    page: int = Field(ge=1)
    zones: list[dict] = Field(default_factory=list, max_length=200)


def _page_du_calque(chemin_pdf: str, page: int):
    """(chemin validé, document ouvert) pour l'éditeur de zones ; 422 si la page n'existe pas."""
    import fitz

    chemin = valider_chemin_source(chemin_pdf, extensions=(".pdf",), label="PDF")
    try:
        doc = fitz.open(chemin)
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=422, detail="PDF illisible.")
    if page < 1 or page > len(doc):
        doc.close()
        raise HTTPException(status_code=422, detail=f"Page absente du document : {page}.")
    return chemin, doc


@router.get("/calque/zones")
def lire_zones_calque(chemin_pdf: str, page: int = 1) -> dict:
    _exiger_flag("export_calque")
    from app.services import calque_zones

    chemin, doc = _page_du_calque(chemin_pdf, page)
    with doc:
        return {"nb_pages": len(doc), "page": page, "zones": calque_zones.lire(chemin).get(page, [])}


@router.post("/calque/zones")
def enregistrer_zones_calque(req: ZonesCalqueRequest) -> dict:
    _exiger_flag("export_calque")
    from app.services import calque_zones

    chemin, doc = _page_du_calque(req.chemin_pdf, req.page)
    doc.close()
    return {"page": req.page, "zones": calque_zones.enregistrer(chemin, req.page, req.zones)}


class ChoixRedressementRequest(BaseModel):
    chemin_pdf: str
    page: int = Field(ge=1)
    redresser: bool


@router.get("/redressement")
def mesurer_redressement(chemin_pdf: str, page: int = 1) -> dict:
    """
    La page est-elle croche ? Une page à la fois : l'interface avance et le montre. `applicable` = faux pour un PDF
    à vrai texte, que le calque ne redresse pas (il n'est alors pas mesuré).
    """
    _exiger_flag("export_calque")
    from app.services import calque_runner, nature_source, redressement

    chemin, doc = _page_du_calque(chemin_pdf, page)
    with doc:
        nature = nature_source.analyser_nature(chemin)
        if nature is None or nature.type not in calque_runner.NATURES_SCAN:
            return {"applicable": False, "nb_pages": len(doc), "page": page}
        _image, angles, croche = redressement.redresser_page(doc[page - 1])
        return {"applicable": True, "nb_pages": len(doc), "page": page, "croche": croche, "angles": angles,
                "choisie": page in redressement.lire(chemin)}


@router.post("/redressement")
def choisir_redressement(req: ChoixRedressementRequest) -> dict:
    _exiger_flag("export_calque")
    from app.services import redressement

    chemin, doc = _page_du_calque(req.chemin_pdf, req.page)
    doc.close()
    return {"pages": redressement.choisir(chemin, req.page, req.redresser)}


# ── Édition des pages et onglet PDF (services/edition_pages.py) ──

class PageSource(BaseModel):
    chemin: str
    page: int = Field(ge=1)
    rotation: Literal[0, 90, 180, 270] = 0


class MetadonneesPdf(BaseModel):
    titre: str = Field(default="", max_length=500)
    auteur: str = Field(default="", max_length=500)
    sujet: str = Field(default="", max_length=500)
    mots_cles: str = Field(default="", max_length=500)


class EditionPdfRequest(BaseModel):
    pages: list[PageSource] = Field(max_length=5000)
    nom: str = Field(default="", max_length=200)
    compresser: bool = False
    mot_de_passe: str = Field(default="", max_length=127)
    metadonnees: MetadonneesPdf | None = None


@router.get("/edition-pdf/info")
def infos_edition_pdf(chemin_pdf: str) -> dict:
    from app.services import edition_pages
    chemin = valider_chemin_source(chemin_pdf, extensions=(".pdf",), label="PDF")
    try:
        return edition_pages.infos(chemin)
    except edition_pages.EditionInvalide as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/edition-pdf/vignette")
def vignette_edition_pdf(chemin_pdf: str, page: int = 1, largeur: int = Query(180, ge=80, le=2400)):
    from fastapi.responses import Response

    from app.services import edition_pages
    chemin = valider_chemin_source(chemin_pdf, extensions=(".pdf",), label="PDF")
    try:
        return Response(edition_pages.vignette(chemin, page, largeur), media_type="image/png")
    except edition_pages.EditionInvalide as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/edition-pdf")
def composer_pdf(req: EditionPdfRequest) -> dict:
    """Écrit un nouveau PDF à côté de la première source ; aucun fichier existant n'est modifié."""
    from app.services import edition_pages
    sources = {p.chemin for p in req.pages}
    valides = {c: valider_chemin_source(c, extensions=(".pdf",), label="PDF") for c in sources}
    try:
        return edition_pages.composer(
            [(valides[p.chemin], p.page) for p in req.pages], req.nom,
            rotations=[p.rotation for p in req.pages], compresser=req.compresser, mot_de_passe=req.mot_de_passe,
            metadonnees=req.metadonnees.model_dump() if req.metadonnees else None)
    except edition_pages.EditionInvalide as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/calque/apercu")
def apercu_page_calque(chemin_pdf: str, page: int = 1, redresser: bool | None = None):
    """La page en PNG, fond de l'éditeur de zones. `redresser` absent : le choix enregistré pour cette page."""
    _exiger_flag("export_calque")
    from fastapi.responses import Response

    import io

    from PIL import Image

    from app.services import redressement

    chemin, doc = _page_du_calque(chemin_pdf, page)
    if redresser is None:
        redresser = page in redressement.lire(chemin)
    with doc:
        if redresser:
            tampon = io.BytesIO()
            Image.fromarray(redressement.redresser_page(doc[page - 1])[0]).save(tampon, "PNG")
            png = tampon.getvalue()
        else:
            png = doc[page - 1].get_pixmap(dpi=144, alpha=False).tobytes("png")
    return Response(png, media_type="image/png")


@router.get("/calque/statut", response_model=EtatJob | None)
def statut_calque(chemin_sortie: str) -> EtatJob | None:
    """État d'un calque (progression en paragraphes, avertissements, erreurs). None si aucun n'a été lancé."""
    _exiger_flag("export_calque")
    if not os.path.isabs(chemin_sortie) or not chemin_sortie.lower().endswith("_calque.pdf"):
        raise HTTPException(status_code=422, detail="Calque : chemin `_calque.pdf` absolu attendu.")
    from app.services.calque_runner import lire_statut

    return lire_statut(chemin_sortie)


@router.post("/calque/annuler")
def annuler_calque(chemin_sortie: str) -> dict:
    _exiger_flag("export_calque")
    if not os.path.isabs(chemin_sortie) or not chemin_sortie.lower().endswith("_calque.pdf"):
        raise HTTPException(status_code=422, detail="Calque : chemin `_calque.pdf` absolu attendu.")
    from app.services.calque_runner import lire_statut
    from app.services.job_manager import demander_annulation

    etat = lire_statut(chemin_sortie)
    if etat is None:
        raise HTTPException(status_code=404, detail="Aucun calque pour ce document.")
    return {"annulation_demandee": demander_annulation(etat.job_id)}


@router.get("/telecharger")
def telecharger_fichier(chemin: str):
    """
    Sert un PDF (d'origine, mis en page, signé), un HTML interactif ou un document Word produit par l'app, en pièce
    jointe. Même garde que /image ; HTML et Word sont limités aux fichiers générés ici.
    """
    from fastapi.responses import FileResponse
    chemin = valider_chemin_source(chemin, extensions=(".pdf", ".html", ".docx"), label="Fichier")
    if chemin.lower().endswith(".html") and not chemin.endswith("_interactif.html"):
        raise HTTPException(status_code=422, detail="Seul un HTML interactif généré par l'app peut être téléchargé.")
    if chemin.lower().endswith(".docx") and not chemin.endswith("_mise_en_page.docx"):
        raise HTTPException(status_code=422, detail="Seul un document Word généré par l'app peut être téléchargé.")
    return FileResponse(chemin, filename=os.path.basename(chemin))


@router.get("/traduction")
def lire_traduction(chemin: str) -> PlainTextResponse:
    """Le Markdown traduit en entier : lecture d'un document sans titres de chapitre (Bibliothèque)."""
    chemin = valider_chemin_source(chemin, extensions=(".md",), label="Traduction")
    with open(chemin, encoding="utf-8", errors="replace") as f:
        return PlainTextResponse(f.read())


# ── Signature électronique (visuelle) d'un PDF ───────────────────────────────

class PlacementSignature(BaseModel):
    page: int = Field(ge=1)
    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)
    largeur: float = Field(gt=0, le=1)
    hauteur: float = Field(gt=0, le=1)


class SignatureRequest(BaseModel):
    chemin_pdf: str
    signature_png_base64: str
    placements: list[PlacementSignature] = Field(min_length=1)
    mention: str | None = None


@router.get("/signature/pdfs")
def lister_pdfs_signables(chemin_sortie: str | None = None, chemin_source: str | None = None) -> dict:
    _exiger_flag("signature_pdf")
    chemin = None
    if chemin_sortie:
        try:
            chemin = valider_chemin_source(chemin_sortie, extensions=(".md",), label="Traduction")
        except HTTPException as e:
            # Traduction pas encore écrite (en attente, échec total) : l'original reste signable.
            if e.status_code != 404 or not chemin_source:
                raise
    if chemin is None:
        chemin_source = valider_chemin_source(chemin_source, extensions=(".pdf",), label="PDF")
    from app.services.signature import pdfs_signables
    return {"pdfs": pdfs_signables(chemin, chemin_source)}


@router.get("/signature/info")
def info_pdf_a_signer(chemin_pdf: str) -> dict:
    _exiger_flag("signature_pdf")
    chemin = valider_chemin_source(chemin_pdf, extensions=(".pdf",), label="PDF")
    from app.services.signature import SignatureInvalide, info_pdf
    try:
        return info_pdf(chemin)
    except SignatureInvalide as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/signature/apercu")
def apercu_pdf_a_signer(chemin_pdf: str, page: int = 1, largeur: int = 900):
    _exiger_flag("signature_pdf")
    chemin = valider_chemin_source(chemin_pdf, extensions=(".pdf",), label="PDF")
    from app.services.signature import SignatureInvalide, apercu_page
    try:
        return Response(content=apercu_page(chemin, page, largeur), media_type="image/png")
    except SignatureInvalide as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/signature")
def signer_pdf(req: SignatureRequest) -> dict:
    """Écrit `<base>_signe.pdf` (le PDF d'origine n'est jamais modifié)."""
    _exiger_flag("signature_pdf")
    import base64
    import binascii
    chemin = valider_chemin_source(req.chemin_pdf, extensions=(".pdf",), label="PDF")
    from app.services.signature import SignatureInvalide, signer

    donnees = req.signature_png_base64.split(",", 1)[-1]   # accepte un data-URI
    try:
        octets = base64.b64decode(donnees, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="Signature : base64 invalide.")
    try:
        return signer(chemin, octets, [p.model_dump() for p in req.placements], req.mention)
    except SignatureInvalide as e:
        raise HTTPException(status_code=422, detail=str(e))


# ── Voix clonées (capture micro → clonage OpenVoice) ─────────────────────────

DUREE_MIN_ECHANTILLON_SECONDES = 3.0
TAILLE_MAX_ECHANTILLON_OCTETS = 30 * 1024 * 1024  # 30 Mo


class VoixClonageRenommerRequest(BaseModel):
    nom: str


@router.post("/voix-clonees/capturer")
async def capturer_voix(nom: str = Form(...), fichier: UploadFile = File(...)) -> dict:
    """
    Reçoit un échantillon vocal capturé au micro (WAV), le sauvegarde et
    démarre l'extraction de l'embedding de locuteur en tâche asynchrone.
    """
    import wave
    import io

    from app.services import voix_clonees
    from app.services.voix_clonage_runner import demarrer_traitement

    contenu = await fichier.read()
    if not contenu:
        raise HTTPException(status_code=422, detail="Échantillon vide.")
    if len(contenu) > TAILLE_MAX_ECHANTILLON_OCTETS:
        raise HTTPException(status_code=422, detail="Échantillon trop volumineux (max 30 Mo).")

    try:
        with wave.open(io.BytesIO(contenu), "rb") as wav:
            duree = wav.getnframes() / wav.getframerate()
    except (wave.Error, EOFError):
        raise HTTPException(status_code=422, detail="Fichier audio invalide (WAV attendu).")

    if duree < DUREE_MIN_ECHANTILLON_SECONDES:
        raise HTTPException(
            status_code=422,
            detail=f"Échantillon trop court ({duree:.1f}s) — au moins "
                   f"{DUREE_MIN_ECHANTILLON_SECONDES:.0f}s sont nécessaires "
                   "(20-30s recommandées pour un meilleur résultat).",
        )

    try:
        entree = voix_clonees.creer_voix(nom)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    chemin_wav = voix_clonees.chemin_echantillon(entree["id"])
    with open(chemin_wav, "wb") as f:
        f.write(contenu)
    voix_clonees.mettre_a_jour_voix(entree["id"], chemin_echantillon=chemin_wav)

    demarrer_traitement(entree["id"])
    return {"id_voix": entree["id"], "nom": entree["nom"]}


@router.get("/voix-clonees")
def lister_voix_clonees() -> dict:
    from app.services import voix_clonees
    return {"voix": voix_clonees.lister_voix()}


@router.get("/voix-clonees/statut")
def statut_voix_clonee(id_voix: str) -> dict | None:
    from app.services.voix_clonage_runner import lire_statut
    return lire_statut(id_voix)


@router.patch("/voix-clonees/{id_voix}")
def renommer_voix_clonee(id_voix: str, req: VoixClonageRenommerRequest) -> dict:
    from app.services import voix_clonees
    try:
        entree = voix_clonees.renommer_voix(id_voix, req.nom)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if entree is None:
        raise HTTPException(status_code=404, detail="Voix clonée introuvable.")
    return entree


@router.delete("/voix-clonees/{id_voix}")
def supprimer_voix_clonee(id_voix: str) -> dict:
    from app.services import voix_clonees
    if not voix_clonees.supprimer_voix(id_voix):
        raise HTTPException(status_code=404, detail="Voix clonée introuvable.")
    return {"supprime": True}


@router.post("/analyser", response_model=ResultatAnalyse)
def analyser_document(demande: DemandeTraduction) -> ResultatAnalyse:
    """Lance l'analyse préliminaire d'un PDF."""
    chemin_pdf = valider_chemin_source(demande.chemin_pdf, extensions=(".pdf",), label="Fichier PDF")

    from app.agents.analysis_agent import analyser_pdf

    return analyser_pdf(chemin_pdf, modele=demande.modele_ollama)


class EstimationSegmentationRequest(BaseModel):
    chemin_pdf: str | None = None
    chemin_md: str | None = None
    extracteur_pdf: Extracteur = EXTRACTEUR_PAR_DEFAUT

    @model_validator(mode="after")
    def valider_source(self):
        if not self.chemin_pdf and not self.chemin_md:
            raise ValueError("chemin_pdf ou chemin_md est requis.")
        return self


@router.post("/labo/segmentation/estimation")
def estimer_segmentation_document(req: EstimationSegmentationRequest) -> dict:
    """
    Lecture seule et rapide (AUCUN appel Ollama) : longueur du document et
    nombre de chapitres suggéré, pour préremplir « Chapitres visés » avant de
    lancer la vraie segmentation — plutôt que de faire deviner un nombre à
    l'utilisateur à l'aveugle.
    """
    chemin = resoudre_source(req.chemin_pdf, req.chemin_md)

    from app.services.segmentation import estimer_segmentation

    return estimer_segmentation(chemin, req.extracteur_pdf)


class SegmentationRequest(BaseModel):
    chemin_pdf: str | None = None
    chemin_md: str | None = None
    extracteur_pdf: Extracteur = EXTRACTEUR_PAR_DEFAUT
    modele_ollama: str = "llama3.1"
    cible_max_chapitres: int = 8

    @model_validator(mode="after")
    def valider_source(self):
        if not self.chemin_pdf and not self.chemin_md:
            raise ValueError("chemin_pdf ou chemin_md est requis.")
        return self


@router.post("/labo/segmentation")
def tester_segmentation(req: SegmentationRequest) -> dict:
    """
    Prototype (Laboratoire) : propose une segmentation en chapitres virtuels
    pour un document SANS structure (transcription brute — aucun signet PDF,
    aucun titre Markdown), via deux passes Ollama (candidats par fenêtre
    glissante, puis consolidation). Lecture seule — ne modifie aucun fichier,
    n'insère aucun marqueur.
    """
    chemin = resoudre_source(req.chemin_pdf, req.chemin_md)

    from app.services.segmentation import SegmentationEchec, segmenter_document

    try:
        return segmenter_document(
            chemin,
            modele=req.modele_ollama,
            extracteur=req.extracteur_pdf,
            cible_max=req.cible_max_chapitres,
        )
    except SegmentationEchec as e:
        raise HTTPException(status_code=503, detail=str(e))


class GenererSegmenteRequest(BaseModel):
    chemin_pdf: str | None = None
    chemin_md: str | None = None
    extracteur_pdf: Extracteur = EXTRACTEUR_PAR_DEFAUT
    chapitres: list[dict]

    @model_validator(mode="after")
    def valider_source(self):
        if not self.chemin_pdf and not self.chemin_md:
            raise ValueError("chemin_pdf ou chemin_md est requis.")
        if not self.chapitres:
            raise ValueError("chapitres est requis — le résultat d'un test de /labo/segmentation.")
        return self


@router.post("/labo/segmentation/generer")
def generer_document_segmente(req: GenererSegmenteRequest) -> dict:
    """
    Écrit un `.md` avec les chapitres consolidés insérés en titres Markdown, à
    partir d'un résultat DÉJÀ calculé par /labo/segmentation — pas de nouvel
    appel Ollama, on ne fait qu'insérer ce que l'utilisateur a déjà sous les
    yeux. Le fichier produit est un document Markdown ordinaire, exploitable
    partout ailleurs dans l'app (analyse, traduction) sans mécanisme séparé.
    """
    chemin = resoudre_source(req.chemin_pdf, req.chemin_md)

    from app.services.segmentation import generer_fichier_segmente

    return generer_fichier_segmente(chemin, req.extracteur_pdf, req.chapitres)


# ── Glossaire rattaché à un document (épopée E18) ────────────────────────────

class _DocumentGlossaire(BaseModel):
    chemin_source: str


class TermeRequest(_DocumentGlossaire):
    source: str
    cible: str | None = None
    langue_source: str | None = None
    langue_cible: str | None = None


class ModificationTermeRequest(_DocumentGlossaire):
    source: str
    cible: str | None = None
    type: str | None = None
    statut: Literal["accepte", "a_valider"] | None = None


class PropositionsRequest(_DocumentGlossaire):
    action: Literal["accepter", "ecarter"]


class ImportGlossaireRequest(_DocumentGlossaire):
    # Soit `contenu` + `format` (liste collée, fichier), soit `depuis` (source listée par /reutilisables).
    contenu: str | None = Field(default=None, max_length=2_000_000)
    format: Literal["liste", "json", "csv"] = "liste"
    depuis: str | None = None
    mode: Literal["ajouter", "remplacer"] = "ajouter"
    langue_source: str | None = None
    langue_cible: str | None = None


class SuggestionGlossaireRequest(_DocumentGlossaire):
    modele_ollama: str
    langue_source: str = "anglais"
    langue_cible: str = "français"


def _source_glossaire(chemin_source: str, document_seul: bool = False) -> str:
    """Un document, le glossaire général (« general ») ou un glossaire nommé existant (« modele:<nom> »), sauf pour
    ce qui lit le texte d'un document."""
    from app.services import glossaire_document as gd

    if not document_seul and chemin_source == gd.GENERAL:
        return chemin_source
    if not document_seul and chemin_source.startswith(gd.PREFIXE_MODELE):
        if not _appeler_glossaire(gd.modele_existe, chemin_source):
            raise HTTPException(status_code=404, detail="Ce glossaire n'existe plus.")
        return chemin_source
    return valider_chemin_source(chemin_source, label="Document")


def _verifier_langues(*langues: str | None) -> None:
    from app.api.erreurs import langue_invalide
    from app.models.schemas import Langue

    try:
        for langue in langues:
            if langue is not None:
                Langue(langue)
    except ValueError as e:
        raise langue_invalide(str(e))


def _appeler_glossaire(fonction, *args):
    """Traduit les erreurs du service en statuts HTTP."""
    from app.services import glossaire_document as gd
    from app.services.glossaire_suggestion import TexteIndisponible

    try:
        return fonction(*args)
    except gd.TermeEnDouble as e:
        raise HTTPException(status_code=409, detail=str(e))
    except gd.TermeInconnu:
        raise HTTPException(status_code=404, detail="Ce terme n'est plus dans le glossaire.")
    except (gd.TermeInvalide, TexteIndisponible) as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/glossaire-document")
def lire_glossaire_document(chemin_source: str) -> dict:
    """Termes du document (avec leurs occurrences, None si le texte est illisible), termes hérités, génération."""
    chemin = _source_glossaire(chemin_source)
    from app.services import glossaire_document as gd
    from app.services import glossaire_suggestion as gs

    donnees = gd.charger(chemin)
    # Ni le général ni un glossaire nommé n'ont de texte, d'héritage ou de génération.
    modele = chemin == gd.GENERAL or chemin.startswith(gd.PREFIXE_MODELE)
    vus = {} if modele else gs.compter([t["source"] for t in donnees["termes"]], chemin)
    return {
        "termes": [{**t, "vu": vus.get(t["source"])} for t in donnees["termes"]],
        "herites": [] if modele else gd.herites(),
        "langue_source": donnees["langue_source"],
        "langue_cible": donnees["langue_cible"],
        "fichier": gd.chemin_glossaire(chemin),
        "suggestion": None if modele else gs.etat(chemin),
    }


@router.post("/glossaire-document/termes")
def ajouter_terme_document(req: TermeRequest) -> dict:
    chemin = _source_glossaire(req.chemin_source)
    _verifier_langues(req.langue_source, req.langue_cible)
    from app.services import glossaire_document as gd

    return _appeler_glossaire(gd.ajouter, chemin, req.source, req.cible, req.langue_source, req.langue_cible)


@router.patch("/glossaire-document/termes")
def modifier_terme_document(req: ModificationTermeRequest) -> dict:
    """Seuls les champs envoyés changent ; `cible` vide ou null = garder tel quel."""
    chemin = _source_glossaire(req.chemin_source)
    from app.services import glossaire_document as gd

    changements = req.model_dump(exclude_unset=True, include={"cible", "type", "statut"})
    return _appeler_glossaire(gd.modifier, chemin, req.source, changements)


@router.delete("/glossaire-document/termes")
def supprimer_terme_document(chemin_source: str, source: str) -> dict:
    chemin = _source_glossaire(chemin_source)
    from app.services import glossaire_document as gd

    _appeler_glossaire(gd.supprimer, chemin, source)
    return {"supprime": source}


@router.post("/glossaire-document/propositions")
def traiter_propositions_document(req: PropositionsRequest) -> dict:
    chemin = _source_glossaire(req.chemin_source)
    from app.services import glossaire_document as gd

    return {"traitees": gd.traiter_propositions(chemin, req.action == "accepter")}


@router.post("/glossaire-document/import")
def importer_glossaire_document(req: ImportGlossaireRequest) -> dict:
    """`ajouter` n'écrase rien ; `remplacer` remplace la liste du document."""
    chemin = _source_glossaire(req.chemin_source)
    _verifier_langues(req.langue_source, req.langue_cible)
    from app.services import glossaire_document as gd

    if (req.contenu is None) == (req.depuis is None):
        raise HTTPException(status_code=422, detail="Indiquez un contenu à importer ou une source à reprendre.")
    entrees = _appeler_glossaire(gd.entrees_de, req.depuis, chemin) if req.depuis is not None \
        else _appeler_glossaire(gd.lire_contenu, req.contenu, req.format)
    a_revoir, langue_cible = 0, req.langue_cible
    if req.depuis is not None:
        entrees, a_revoir, langue_cible = _appeler_glossaire(
            gd.adapter_a_la_langue, req.depuis, entrees, chemin, req.langue_cible, req.mode)
    bilan = _appeler_glossaire(gd.importer, chemin, entrees, req.mode, req.langue_source, langue_cible)
    return {**bilan, "a_revoir": a_revoir}


@router.get("/glossaire-document/reutilisables")
def glossaires_reutilisables(chemin_source: str) -> dict:
    chemin = _source_glossaire(chemin_source)
    from app.services import glossaire_document as gd

    return {"sources": gd.reutilisables(chemin)}


@router.get("/glossaire-document/export")
def exporter_glossaire_document(chemin_source: str, format: Literal["json", "csv"] = "json") -> Response:
    chemin = _source_glossaire(chemin_source)
    from app.services import glossaire_document as gd

    contenu = _appeler_glossaire(gd.exporter, chemin, format)
    types = {"json": "application/json", "csv": "text/csv"}
    return Response(content=contenu.encode("utf-8"), media_type=f"{types[format]}; charset=utf-8")


class NouveauGlossaireRequest(BaseModel):
    nom: str | None = Field(default=None, max_length=200)
    depuis: str | None = None      # « general », « modele:<nom> » ou « document:<chemin> »


class NomGlossaireRequest(BaseModel):
    id: str
    nom: str = Field(max_length=200)


@router.get("/glossaires")
def lister_glossaires() -> dict:
    from app.services import glossaire_document as gd

    return gd.lister()


@router.post("/glossaires")
def creer_glossaire(req: NouveauGlossaireRequest) -> dict:
    """Nouveau glossaire, vide ou cloné."""
    from app.services import glossaire_document as gd

    if req.depuis and req.depuis.startswith("document:"):
        _source_glossaire(req.depuis.removeprefix("document:"), document_seul=True)
    return _appeler_glossaire(gd.creer, req.nom, req.depuis)


@router.patch("/glossaires")
def renommer_glossaire(req: NomGlossaireRequest) -> dict:
    from app.services import glossaire_document as gd

    return _appeler_glossaire(gd.renommer_modele, req.id, req.nom)


@router.delete("/glossaires")
def supprimer_glossaire(id: str) -> dict:
    from app.services import glossaire_document as gd

    _appeler_glossaire(gd.supprimer_modele, id)
    return {"supprime": id}


@router.get("/glossaire-document/occurrences")
def occurrences_terme_document(chemin_source: str, terme: str) -> dict:
    chemin = _source_glossaire(chemin_source, document_seul=True)
    from app.services import glossaire_suggestion as gs

    if not terme.strip() or len(terme) > 100:
        raise HTTPException(status_code=422, detail="Terme manquant ou trop long.")
    return {"extraits": _appeler_glossaire(gs.occurrences, chemin, terme)}


@router.post("/glossaire-document/suggestions")
def suggerer_glossaire_document(req: SuggestionGlossaireRequest) -> dict:
    """Lance la génération en tâche de fond ; suivre par GET /glossaire-document (champ `suggestion`)."""
    chemin = _source_glossaire(req.chemin_source, document_seul=True)
    _verifier_langues(req.langue_source, req.langue_cible)
    from app.services import glossaire_suggestion as gs

    return _appeler_glossaire(gs.lancer, chemin, req.modele_ollama, req.langue_source, req.langue_cible)


@router.post("/glossaire-document/suggestions/annuler")
def annuler_suggestions_glossaire(req: _DocumentGlossaire) -> dict:
    chemin = _source_glossaire(req.chemin_source)
    from app.services import glossaire_suggestion as gs

    return {"annulation_demandee": gs.annuler(chemin)}
