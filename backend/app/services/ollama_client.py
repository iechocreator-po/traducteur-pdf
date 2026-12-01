"""
Point unique d'envoi d'une génération à Ollama, et consentement aux modèles cloud.

Tout `POST /api/generate` du backend passe par `poster()`, qui applique deux règles qu'aucun appelant ne doit
pouvoir oublier :

1. **Réflexion coupée** (`think: false`). Un modèle « qui réfléchit » (gemma4, et sans doute les qwen3.x) le fait
   par défaut quand la requête ne dit rien : mesuré le 1/12/2026 sur trois phrases, gemma4:12b produisait
   1 016 jetons en 17,5 s (dont ~3 800 caractères de réflexion) contre 70 jetons en 1,1 s avec `think: false`.
   La réflexion consomme le plafond `num_predict` : sur un vrai morceau, la traduction était coupée. Sans effet
   sur un modèle sans réflexion (llama3.1, qwen2.5 répondent pareil) ; `think: true` les ferait échouer (HTTP 400).

2. **Pas de modèle cloud sans consentement.** Un modèle Ollama « cloud » (`glm-5.3-flash:cloud`,
   `gpt-oss:120b-cloud`…) ne tourne pas sur le poste : le texte part sur les serveurs d'Ollama. toledo promet
   « 100 % local » ; on ne déroge que si l'utilisateur l'a accepté explicitement (⚙ Réglages), et ce choix est
   vérifié ICI, au moment de l'envoi, pas seulement dans l'interface.
"""

import os
import threading
import time
from datetime import datetime, timezone

import requests

OLLAMA_URL = "http://localhost:11434/api/generate"
OLLAMA_TAGS_URL = "http://localhost:11434/api/tags"

_FICHIER_CONSENTEMENT = os.path.join(os.path.dirname(__file__), "..", "..", "consentement_cloud.json")


class ModeleCloudNonAutorise(Exception):
    """Un modèle cloud a été demandé alors que l'utilisateur n'a pas consenti à la sortie de ses données."""


# ── Consentement ────────────────────────────────────────────────────────────────

def lire_consentement() -> dict:
    """{"autorise": bool, "date": str | None}. Fichier absent ou illisible → refus (le défaut reste local)."""
    from app.services.persistance import lire_json_tolerant

    data = lire_json_tolerant(_FICHIER_CONSENTEMENT, defaut=None)
    if not isinstance(data, dict) or data.get("autorise") is not True:
        return {"autorise": False, "date": None}
    date = data.get("date")
    return {"autorise": True, "date": date if isinstance(date, str) else None}


def enregistrer_consentement(autorise: bool) -> dict:
    from app.services.persistance import ecrire_json_atomique

    etat = {"autorise": bool(autorise), "date": datetime.now(timezone.utc).isoformat() if autorise else None}
    ecrire_json_atomique(_FICHIER_CONSENTEMENT, etat)
    return etat


def cloud_autorise() -> bool:
    return lire_consentement()["autorise"]


# ── Reconnaître un modèle cloud ─────────────────────────────────────────────────

_CACHE_TTL_SECONDES = 60
_cache_lock = threading.Lock()
_cache: dict = {"instant": 0.0, "modeles": None}


def _tags_ollama() -> list[dict]:
    """Modèles déclarés par Ollama (/api/tags), mis en cache 60 s. Ollama injoignable → liste vide."""
    with _cache_lock:
        if _cache["modeles"] is not None and time.monotonic() - _cache["instant"] < _CACHE_TTL_SECONDES:
            return _cache["modeles"]
    try:
        r = requests.get(OLLAMA_TAGS_URL, timeout=5)
        r.raise_for_status()
        modeles = [m for m in r.json().get("models", []) if isinstance(m, dict) and m.get("name")]
    except Exception:
        return []   # pas mis en cache : la prochaine lecture réessaie
    with _cache_lock:
        _cache.update(instant=time.monotonic(), modeles=modeles)
    return modeles


def _nom_dit_cloud(nom: str) -> bool:
    """Convention de nommage d'Ollama : la balise vaut `cloud` ou finit par `-cloud`."""
    balise = nom.rsplit(":", 1)[1] if ":" in nom else ""
    return balise == "cloud" or balise.endswith("-cloud")


def _entree_est_cloud(m: dict) -> bool:
    # Ollama marque un modèle distant par `remote_host` / `remote_model` dans /api/tags : plus sûr que le nom seul.
    return bool(m.get("remote_host") or m.get("remote_model")) or _nom_dit_cloud(m["name"])


def est_modele_cloud(nom: str) -> bool:
    """Vrai si ce modèle envoie le texte hors du poste. Le nom suffit à le dire ; sinon, ce qu'Ollama déclare."""
    if _nom_dit_cloud(nom):
        return True
    candidats = {nom, f"{nom}:latest"}
    return any(m["name"] in candidats and _entree_est_cloud(m) for m in _tags_ollama())


def lister_modeles(inclure_cloud: bool | None = None) -> list[dict]:
    """[{"nom", "cloud"}] des modèles Ollama. Par défaut, les modèles cloud ne sont listés qu'avec consentement."""
    if inclure_cloud is None:
        inclure_cloud = cloud_autorise()
    modeles = [{"nom": m["name"], "cloud": _entree_est_cloud(m)} for m in _tags_ollama()]
    return [m for m in modeles if inclure_cloud or not m["cloud"]]


def exiger_modele_autorise(modele: str) -> None:
    """Lève ModeleCloudNonAutorise si `modele` est un modèle cloud et que l'utilisateur n'a pas consenti."""
    if est_modele_cloud(modele) and not cloud_autorise():
        raise ModeleCloudNonAutorise(
            f"« {modele} » est un modèle cloud : le texte quitterait ce poste. Activez « Modèles cloud » dans "
            "⚙ Réglages pour l'autoriser, ou choisissez un modèle local."
        )


# ── Envoi ───────────────────────────────────────────────────────────────────────

def poster(payload: dict, timeout: float) -> requests.Response:
    """POST /api/generate avec les deux règles du module. Ne lève pas sur un statut HTTP : à l'appelant de juger."""
    exiger_modele_autorise(str(payload.get("model", "")))
    return requests.post(OLLAMA_URL, json={**payload, "think": False}, timeout=timeout)
