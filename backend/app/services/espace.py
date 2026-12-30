"""
Espace disque : ce que pèse chaque document importé, et comment libérer de la place.

Portée volontairement limitée à `backend/uploads/` (et `backend/processed/`, résidus OpenVoice) : un document
ouvert par « chemin absolu » vit au milieu des fichiers de l'utilisateur, on n'y touche jamais.

Rien n'est effacé : tout part à la corbeille du système, dans un dossier daté. La place n'est libérée
qu'une fois la corbeille vidée.
"""

import datetime
import os
import re
import shutil
import time
import urllib.parse

from app.services import bibliotheque, glossaire_suggestion, illustration_moteurs, store, uploads

DOSSIER_PROCESSED = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "processed"))
CORBEILLE = os.path.expanduser("~/.Trash")

# Un fichier écrit il y a moins longtemps signale un traitement peut-être en cours sans état sur disque
# (analyse, découpe, export) : on ne déplace rien sous ses pieds.
DELAI_REPOS_SECONDES = 120

_NOM_DOSSIER = re.compile(r"^[0-9a-f]{16}$")
# Export régénérable : <traduction>_<suffixe>, et seulement si <traduction>.md existe encore.
# Le calque (coûte des appels au modèle) et le PDF signé (non reproductible) n'en sont pas.
_EXPORT = re.compile(r"^(?P<base>.+)_(mise_en_page\.pdf|mise_en_page\.docx|interactif\.html|mise_en_page_images)$")
_STATUT_ACTIF = re.compile(r'"statut"\s*:\s*"(en_cours|en_attente)"')


class EspaceRefuse(Exception):
    """Le nettoyage demandé n'est pas possible maintenant (traitement en cours, dossier inconnu)."""


def _taille(chemin: str) -> int:
    if os.path.islink(chemin):
        return 0
    if os.path.isfile(chemin):
        return os.path.getsize(chemin)
    total = 0
    for racine, _, fichiers in os.walk(chemin):
        for nom in fichiers:
            p = os.path.join(racine, nom)
            if not os.path.islink(p):
                total += os.path.getsize(p)
    return total


def _dossier(identifiant: str) -> str:
    chemin = os.path.join(uploads.DOSSIER_UPLOADS, identifiant)
    if not _NOM_DOSSIER.match(identifiant) or os.path.islink(chemin) or not os.path.isdir(chemin):
        raise EspaceRefuse("Dossier de document introuvable.")
    return chemin


def _occupe(dossier: str) -> str | None:
    """Raison pour laquelle le dossier ne doit pas être touché, ou None."""
    seuil = time.time() - DELAI_REPOS_SECONDES
    for racine, _, fichiers in os.walk(dossier):
        for nom in fichiers:
            chemin = os.path.join(racine, nom)
            if os.path.getmtime(chemin) > seuil:
                return "Un fichier vient d'être modifié : réessayez dans quelques minutes."
            # Les illustrations nomment leur état `.scenes.json`, pas `.state.json`.
            if nom.endswith((".state.json", ".scenes.json")):
                with open(chemin, encoding="utf-8", errors="ignore") as f:
                    if _STATUT_ACTIF.search(f.read()):
                        return "Un traitement est en cours sur ce document."
    from app.services.scheduler import lister_jobs_planifies

    reel = os.path.realpath(dossier) + os.sep
    # Ces traitements n'ont leur état qu'en mémoire : rien sur le disque ne les signale.
    actifs = glossaire_suggestion.chemins_actifs() + illustration_moteurs.chemins_actifs()
    if any(os.path.realpath(c).startswith(reel) for c in actifs):
        return "Un traitement est en cours sur ce document."
    if any(os.path.realpath(j.get("chemin_pdf") or "").startswith(reel) for j in lister_jobs_planifies()):
        return "Une traduction est planifiée sur ce document."
    return None


def _regenerables(dossier: str) -> list[str]:
    """
    Ce qui se reconstruit sans appel au modèle ni saisie de l'utilisateur : exports mis en page, journaux
    d'erreurs, et dossiers d'images extraites qu'aucun Markdown ne cite.
    """
    noms = os.listdir(dossier)
    markdowns = []
    for nom in noms:
        if nom.endswith(".md"):
            with open(os.path.join(dossier, nom), encoding="utf-8", errors="ignore") as f:
                markdowns.append(f.read())
    sources = {os.path.realpath(d["chemin_source"]) for d in bibliotheque._charger() if d.get("chemin_source")}

    retenus = []
    for nom in noms:
        chemin = os.path.join(dossier, nom)
        if os.path.islink(chemin) or os.path.realpath(chemin) in sources:
            continue
        export = _EXPORT.match(nom)
        if export and f"{export['base']}.md" in noms:
            retenus.append(chemin)
        elif nom.endswith(".errors.log"):
            retenus.append(chemin)
        elif os.path.isdir(chemin) and nom.endswith("_images") and not nom.endswith("_mise_en_page_images"):
            # Une référence peut être écrite encodée (%20) : on décode avant de chercher.
            if not any(nom in texte or nom in urllib.parse.unquote(texte) for texte in markdowns):
                retenus.append(chemin)
    return retenus


def _nom_source(dossier: str) -> str:
    """Le plus ancien PDF (ou Markdown) du dossier : c'est celui que l'import a écrit."""
    fichiers = [f for f in os.listdir(dossier) if f.lower().endswith((".pdf", ".md")) and not _EXPORT.match(f)]
    pdfs = [f for f in fichiers if f.lower().endswith(".pdf")]
    candidats = pdfs or fichiers
    if not candidats:
        return os.path.basename(dossier)
    return min(candidats, key=lambda f: (os.path.getmtime(os.path.join(dossier, f)), len(f)))


def inventaire() -> dict:
    documents = []
    racine = uploads.DOSSIER_UPLOADS
    registre = bibliotheque._charger()
    for identifiant in sorted(os.listdir(racine)) if os.path.isdir(racine) else []:
        try:
            dossier = _dossier(identifiant)
        except EspaceRefuse:
            continue
        reel = os.path.realpath(dossier) + os.sep
        documents.append({
            "id": identifiant,
            "nom": _nom_source(dossier),
            "taille": _taille(dossier),
            "liberable": sum(_taille(c) for c in _regenerables(dossier)),
            "dans_bibliotheque": any(
                os.path.realpath(d.get("chemin_source") or "").startswith(reel) for d in registre
            ),
        })
    documents.sort(key=lambda d: d["taille"], reverse=True)
    residus = _taille(DOSSIER_PROCESSED) if os.path.isdir(DOSSIER_PROCESSED) else 0
    return {
        "documents": documents,
        "total": sum(d["taille"] for d in documents) + residus,
        "liberable": sum(d["liberable"] for d in documents) + residus,
        "residus_voix": residus,
    }


def _jeter(chemins: list[str], etiquette: str) -> int:
    """Déplace vers la corbeille. Retourne le nombre d'octets sortis du projet."""
    if not chemins:
        return 0
    horodatage = datetime.datetime.now().strftime("%Y-%m-%d %H.%M.%S.%f")
    destination = os.path.join(CORBEILLE, f"Toledo {horodatage}", etiquette)
    os.makedirs(destination, exist_ok=True)
    octets = 0
    for chemin in chemins:
        taille = _taille(chemin)
        shutil.move(chemin, os.path.join(destination, os.path.basename(chemin)))
        octets += taille
    return octets


def nettoyer(identifiant: str | None = None) -> dict:
    """
    Met à la corbeille les fichiers régénérables d'un document, ou de tous (avec les résidus vocaux).
    Un document occupé est sauté et signalé, jamais nettoyé à moitié.
    """
    ids = [identifiant] if identifiant else [d["id"] for d in inventaire()["documents"]]
    octets, ignores = 0, []
    for ident in ids:
        dossier = _dossier(ident)
        chemins = _regenerables(dossier)
        if not chemins:
            continue
        raison = _occupe(dossier)
        if raison:
            ignores.append({"id": ident, "raison": raison})
            continue
        octets += _jeter(chemins, ident)
    if identifiant is None and os.path.isdir(DOSSIER_PROCESSED):
        vieux = time.time() - DELAI_REPOS_SECONDES
        residus = [os.path.join(DOSSIER_PROCESSED, n) for n in os.listdir(DOSSIER_PROCESSED)]
        octets += _jeter([c for c in residus if os.path.getmtime(c) < vieux], "residus-voix")
    return {"octets": octets, "ignores": ignores}


def supprimer_dossier(identifiant: str) -> dict:
    """
    Met à la corbeille tout le dossier d'un document (source, traductions, exports) et oublie ce que le
    registre et le store en savaient : l'identifiant vient du contenu, un réimport retomberait sur le même
    chemin et ressusciterait l'ancien état.
    """
    dossier = _dossier(identifiant)
    raison = _occupe(dossier)
    if raison:
        raise EspaceRefuse(raison)
    prefixes = {dossier + os.sep, os.path.realpath(dossier) + os.sep}
    # Déplacer d'abord : si la corbeille refuse, la bibliothèque et le cache doivent rester intacts.
    octets = _jeter([dossier], "document")
    for doc in bibliotheque._charger():
        sortie = doc.get("chemin_sortie") or ""
        if any(sortie.startswith(p) for p in prefixes):
            bibliotheque.retirer_document(sortie)
    for prefixe in prefixes:
        store.purger_prefixe(prefixe)
    return {"octets": octets, "ignores": []}
