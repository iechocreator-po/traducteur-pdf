"""
Moteurs d'image (épopée E16, #619 et #620) : UNE interface, deux adaptateurs.

    ComfyUI (local)  — API HTTP de ComfyUI sur ce poste ; le texte ne quitte jamais l'ordinateur.
    API cloud        — API OFFICIELLE d'un fournisseur d'images (OpenAI Images par défaut) ; le texte de la scène part sur
                       ses serveurs. OFF par défaut : clé saisie dans les réglages ET consentement explicite, vérifié
                       à CHAQUE envoi (retirer le consentement coupe un envoi déjà demandé), comme les modèles Ollama cloud.

Midjourney n'est PAS un moteur : il n'a pas d'API publique officielle, il reste en export de prompts à coller soi-même.

Vérité des états : un moteur qui ne répond pas est « non joignable », avec la raison ; jamais d'image factice ni de repli
silencieux sur un autre moteur (le cloud ne se déclenche jamais à la place du local).

Réglages dans `backend/reglages_illustration.json` (ignoré par git : il porte la clé). La clé n'est JAMAIS renvoyée par
l'API ni écrite dans un message d'erreur ; l'API ne dit que « clé définie : oui/non ».
"""

import base64
import ipaddress
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests

from app.services.persistance import ecrire_json_atomique, lire_json_tolerant

_FICHIER_REGLAGES = os.path.join(os.path.dirname(__file__), "..", "..", "reglages_illustration.json")

COMFYUI_URL_DEFAUT = "http://127.0.0.1:8188"
CLOUD_URL_DEFAUT = "https://api.openai.com/v1"
CLOUD_MODELE_DEFAUT = "gpt-image-1"
DELAI_SONDE_S = 2.5
DELAI_COMFYUI_S = 600          # une génération locale peut durer plusieurs minutes sur un petit GPU
DELAI_CLOUD_S = 180
NEGATIF_COMFYUI = "text, watermark, signature, blurry, low quality, deformed, extra fingers"


class MoteurIndisponible(Exception):
    """Le moteur ne peut pas travailler maintenant (non joignable, clé absente, consentement retiré…). Message affichable."""


class GenerationEchouee(Exception):
    """Le moteur a répondu, mais n'a pas produit d'image. Message affichable, sans clé ni texte du récit."""


# ── Réglages ─────────────────────────────────────────────────────────────────────

def _est_boucle_locale(hote: str | None) -> bool:
    if not hote:
        return False
    if hote == "localhost":
        return True
    try:
        return ipaddress.ip_address(hote).is_loopback
    except ValueError:
        return False


def valider_url(valeur: str, *, cloud: bool) -> str:
    """URL de base normalisée (sans « / » final). ComfyUI : http(s) sur CETTE machine seulement (le texte ne doit pas
    partir ailleurs sans passer par le consentement cloud). Cloud : https, ou http sur la boucle locale (faux serveur)."""
    url = (valeur or "").strip().rstrip("/")
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password or p.query or p.fragment:
        raise ValueError("Adresse invalide : attendu http(s)://hôte[:port] sans identifiants ni paramètres.")
    local = _est_boucle_locale(p.hostname)
    if not cloud and not local:
        raise ValueError("Le moteur local doit tourner sur cet ordinateur (127.0.0.1 ou localhost) : "
                         "une autre adresse enverrait le texte hors du poste ; utilise l'API cloud avec consentement.")
    if cloud and p.scheme != "https" and not local:
        raise ValueError("L'API cloud doit être jointe en https.")
    return url


def _lire() -> dict:
    data = lire_json_tolerant(_FICHIER_REGLAGES, defaut=None)
    return data if isinstance(data, dict) else {}


def reglages() -> dict:
    """Réglages complets, AVEC la clé : usage interne seulement, jamais renvoyé tel quel."""
    d = _lire()
    return {
        "comfyui_url": d.get("comfyui_url") or COMFYUI_URL_DEFAUT,
        "comfyui_checkpoint": d.get("comfyui_checkpoint") or "",
        "cloud_url": d.get("cloud_url") or CLOUD_URL_DEFAUT,
        "cloud_modele": d.get("cloud_modele") or CLOUD_MODELE_DEFAUT,
        "cloud_cle": d.get("cloud_cle") or "",
        "cloud_autorise": d.get("cloud_autorise") is True,
        "cloud_date": d.get("cloud_date") if isinstance(d.get("cloud_date"), str) else None,
    }


def reglages_publics() -> dict:
    r = reglages()
    cle = r.pop("cloud_cle")
    return {**r, "cloud_cle_definie": bool(cle)}


def enregistrer_reglages(*, comfyui_url=None, comfyui_checkpoint=None, cloud_url=None, cloud_modele=None,
                         cloud_cle=None, retirer_cle=False) -> dict:
    """Met à jour les champs fournis (None = inchangé). Valide les adresses avant d'écrire quoi que ce soit."""
    r = reglages()
    if comfyui_url is not None:
        r["comfyui_url"] = valider_url(comfyui_url, cloud=False)
    if cloud_url is not None:
        nouvelle = valider_url(cloud_url, cloud=True)
        if urlparse(nouvelle)[:2] != urlparse(r["cloud_url"])[:2]:
            # La clé et le consentement ont été donnés à l'ancien fournisseur : ils ne le suivent pas.
            r["cloud_cle"], r["cloud_autorise"], r["cloud_date"] = "", False, None
        r["cloud_url"] = nouvelle
    if comfyui_checkpoint is not None:
        if len(comfyui_checkpoint) > 200 or "\n" in comfyui_checkpoint:
            raise ValueError("Nom de modèle ComfyUI invalide.")
        r["comfyui_checkpoint"] = comfyui_checkpoint.strip()
    if cloud_modele is not None:
        m = cloud_modele.strip()
        if not m or len(m) > 100 or any(c.isspace() for c in m):
            raise ValueError("Nom de modèle cloud invalide.")
        r["cloud_modele"] = m
    if retirer_cle:
        r["cloud_cle"] = ""
        r["cloud_autorise"] = False          # sans clé, plus de consentement qui traîne
        r["cloud_date"] = None
    elif cloud_cle is not None:
        cle = cloud_cle.strip()
        if not cle or len(cle) > 300 or any(c.isspace() for c in cle):
            raise ValueError("Clé invalide.")
        r["cloud_cle"] = cle
    ecrire_json_atomique(_FICHIER_REGLAGES, r)
    return reglages_publics()


def enregistrer_consentement_cloud(autorise: bool) -> dict:
    r = reglages()
    if autorise and not r["cloud_cle"]:
        raise ValueError("Saisis d'abord la clé de l'API : le consentement porte sur l'envoi vers ce fournisseur.")
    r["cloud_autorise"] = bool(autorise)
    r["cloud_date"] = datetime.now(timezone.utc).isoformat() if autorise else None
    ecrire_json_atomique(_FICHIER_REGLAGES, r)
    return reglages_publics()


# ── Tailles ──────────────────────────────────────────────────────────────────────

def _ratio(ratio: str) -> float:
    try:
        w, h = ratio.split(":")
        return max(0.25, min(4.0, float(w) / float(h)))
    except (ValueError, ZeroDivisionError):
        return 1.5


def taille_comfyui(ratio: str) -> tuple[int, int]:
    """≈ 1 mégapixel, multiples de 64 (taille de travail de SDXL/FLUX)."""
    r = _ratio(ratio)
    h = (1_000_000 / r) ** 0.5
    return max(512, round(h * r / 64) * 64), max(512, round(h / 64) * 64)


def taille_cloud(ratio: str) -> str:
    r = _ratio(ratio)
    return "1536x1024" if r > 1.2 else "1024x1536" if r < 0.83 else "1024x1024"


# ── Adaptateurs ──────────────────────────────────────────────────────────────────

@dataclass
class EtatMoteur:
    id: str
    nom: str
    local: bool
    disponible: bool
    raison: str = ""


class MoteurComfyUI:
    id = "comfyui"
    nom = "ComfyUI (local)"
    local = True

    def __init__(self, url: str, checkpoint: str = "") -> None:
        self.url, self.checkpoint = url, checkpoint

    def _get(self, chemin: str, **kw):
        try:
            rep = requests.get(f"{self.url}{chemin}", **kw)
            rep.raise_for_status()
            return rep
        except requests.RequestException as e:
            raise MoteurIndisponible(f"ComfyUI n'est pas joignable sur {self.url} ({type(e).__name__}). "
                                     "Lance ComfyUI, ou règle son adresse dans ⚙ Réglages.") from e

    def etat(self) -> EtatMoteur:
        try:
            self._get("/system_stats", timeout=DELAI_SONDE_S)
            return EtatMoteur(self.id, self.nom, True, True)
        except MoteurIndisponible as e:
            return EtatMoteur(self.id, self.nom, True, False, f"Moteur non joignable : {e}")

    def _checkpoint(self) -> str:
        if self.checkpoint:
            return self.checkpoint
        info = self._get("/object_info/CheckpointLoaderSimple", timeout=DELAI_SONDE_S * 2).json()
        try:
            noms = info["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
        except (KeyError, IndexError, TypeError):
            noms = []
        if not noms:
            raise GenerationEchouee("ComfyUI n'a aucun modèle (checkpoint) installé : ajoutes-en un, "
                                    "ou indique son nom dans ⚙ Réglages.")
        return noms[0]

    def generer(self, prompt: str, ratio: str, negatif: str = "", graine: int | None = None) -> bytes:
        largeur, hauteur = taille_comfyui(ratio)
        flux = {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": self._checkpoint()}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": ", ".join(t for t in (NEGATIF_COMFYUI, negatif) if t), "clip": ["1", 1]}},
            "4": {"class_type": "EmptyLatentImage", "inputs": {"width": largeur, "height": hauteur, "batch_size": 1}},
            "5": {"class_type": "KSampler", "inputs": {
                "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0],
                "seed": graine if graine is not None else int.from_bytes(os.urandom(6), "big"), "steps": 25, "cfg": 7.0,
                "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0}},
            "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
            "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": "toledo"}},
        }
        try:
            rep = requests.post(f"{self.url}/prompt", json={"prompt": flux, "client_id": uuid.uuid4().hex}, timeout=30)
        except requests.RequestException as e:
            raise MoteurIndisponible(f"ComfyUI n'est pas joignable sur {self.url} ({type(e).__name__}).") from e
        if rep.status_code != 200:
            raise GenerationEchouee(f"ComfyUI a refusé le travail (HTTP {rep.status_code}) : {_extrait(rep)}")
        id_travail = rep.json().get("prompt_id")
        if not id_travail:
            raise GenerationEchouee("ComfyUI n'a pas rendu d'identifiant de travail.")
        fin = time.monotonic() + DELAI_COMFYUI_S
        while time.monotonic() < fin:
            hist = self._get(f"/history/{id_travail}", timeout=10).json().get(id_travail)
            if hist:
                for sortie in (hist.get("outputs") or {}).values():
                    for img in sortie.get("images") or []:
                        r = self._get("/view", params={"filename": img["filename"], "subfolder": img.get("subfolder", ""),
                                                       "type": img.get("type", "output")}, timeout=60)
                        return r.content
                statut = (hist.get("status") or {}).get("status_str")
                if statut == "error":
                    raise GenerationEchouee("ComfyUI a signalé une erreur pendant la génération.")
            time.sleep(1.0)
        raise GenerationEchouee("ComfyUI n'a pas terminé à temps : la génération a peut-être continué de son côté.")


class MoteurCloud:
    id = "cloud"
    nom = "API cloud (OpenAI Images)"
    local = False

    def __init__(self, url: str, modele: str, cle: str, autorise: bool) -> None:
        self.url, self.modele, self._cle, self.autorise = url, modele, cle, autorise

    def etat(self) -> EtatMoteur:
        if not self._cle:
            return EtatMoteur(self.id, self.nom, False, False, "Aucune clé d'API saisie dans ⚙ Réglages.")
        if not self.autorise:
            return EtatMoteur(self.id, self.nom, False, False,
                              "Consentement non donné : le texte des scènes ne part pas hors du poste (⚙ Réglages).")
        return EtatMoteur(self.id, self.nom, False, True)

    def verifier(self) -> dict:
        """Vérifie la clé et liste les modèles d'image du fournisseur (GET /models), SANS envoyer de texte du récit ni
        consommer de crédit d'image. Sert à repérer un nom de modèle périmé avant la première vraie génération."""
        if not self._cle:
            raise MoteurIndisponible("Aucune clé d'API saisie dans ⚙ Réglages.")
        try:
            rep = requests.get(f"{self.url}/models", headers={"Authorization": f"Bearer {self._cle}"}, timeout=DELAI_SONDE_S * 4)
        except requests.RequestException as err:
            raise MoteurIndisponible(f"L'API cloud n'est pas joignable ({type(err).__name__}).") from err
        if rep.status_code in (401, 403):
            raise GenerationEchouee("L'API cloud a refusé la clé (vérifie-la dans ⚙ Réglages).")
        if rep.status_code != 200:
            raise GenerationEchouee(f"L'API cloud a répondu HTTP {rep.status_code} : {_extrait(rep, self._cle)}")
        try:
            ids = [m["id"] for m in rep.json()["data"] if isinstance(m, dict) and isinstance(m.get("id"), str)]
        except (KeyError, ValueError, TypeError):
            raise GenerationEchouee("L'API cloud n'a pas rendu la liste de ses modèles (réponse inattendue).") from None
        images = sorted(i for i in ids if "image" in i.lower() or i.lower().startswith("dall-e"))
        return {"cle_acceptee": True, "modeles_image": images, "modele_regle": self.modele,
                "modele_regle_liste": self.modele in images}

    def generer(self, prompt: str, ratio: str, negatif: str = "", graine: int | None = None) -> bytes:
        # L'API d'images n'a ni prompt négatif ni tirage fixe : seul le style écrit dans le prompt assure la cohérence.
        e = self.etat()
        if not e.disponible:
            raise MoteurIndisponible(e.raison)
        try:
            rep = requests.post(
                f"{self.url}/images/generations",
                headers={"Authorization": f"Bearer {self._cle}"},
                json={"model": self.modele, "prompt": prompt, "size": taille_cloud(ratio), "n": 1},
                timeout=DELAI_CLOUD_S,
            )
        except requests.RequestException as err:
            raise MoteurIndisponible(f"L'API cloud n'est pas joignable ({type(err).__name__}).") from err
        if rep.status_code in (401, 403):
            raise GenerationEchouee("L'API cloud a refusé la clé (vérifie-la dans ⚙ Réglages).")
        if rep.status_code == 429:
            raise GenerationEchouee("L'API cloud limite le débit ou le crédit est épuisé (HTTP 429) : réessaie plus tard.")
        if rep.status_code != 200:
            detail = _extrait(rep, self._cle)
            indice = (" Le nom du modèle est peut-être périmé : « Vérifier la clé » (⚙ Réglages) liste ceux du fournisseur."
                      if rep.status_code in (400, 404) and "model" in detail.lower() else "")
            raise GenerationEchouee(f"L'API cloud a répondu HTTP {rep.status_code} : {detail}.{indice}")
        try:
            donnees = rep.json()["data"][0]
            if donnees.get("b64_json"):
                return base64.b64decode(donnees["b64_json"], validate=True)
        except (KeyError, IndexError, ValueError, TypeError):
            pass
        raise GenerationEchouee("L'API cloud n'a pas rendu d'image exploitable (réponse inattendue).")


def _extrait(rep, cle: str = "") -> str:
    """Début de la réponse d'erreur, sans la clé ni de longs textes ; jamais le prompt."""
    try:
        corps = rep.json()
        texte = (corps.get("error") or {}).get("message") if isinstance(corps.get("error"), dict) else str(corps)[:200]
    except ValueError:
        texte = rep.text
    texte = " ".join(str(texte or "").split())[:200]
    return texte.replace(cle, "***") if cle else texte


def moteurs() -> dict:
    r = reglages()
    return {
        "comfyui": MoteurComfyUI(r["comfyui_url"], r["comfyui_checkpoint"]),
        "cloud": MoteurCloud(r["cloud_url"], r["cloud_modele"], r["cloud_cle"], r["cloud_autorise"]),
    }


def etats_moteurs() -> list[dict]:
    return [m.etat().__dict__ for m in moteurs().values()]


# ── Génération d'une image de scène, en file ─────────────────────────────────────

_generations: dict[str, dict] = {}
_verrou = threading.Lock()


def etat_generation(job_id: str) -> dict | None:
    with _verrou:
        g = _generations.get(job_id)
        return dict(g) if g else None


def chemins_actifs() -> list[str]:
    """Traductions dont une image attend ou se génère."""
    with _verrou:
        return [g["chemin_sortie"] for g in _generations.values() if g["statut"] in ("en_attente", "en_cours")]


def _maj(job_id: str, **champs) -> None:
    with _verrou:
        _generations[job_id].update(champs)


def exiger_scene_inchangee(chemin_sortie: str, scene) -> None:
    """Les identifiants de scène sont réemployés par « Refaire » : on compare le contenu, pas le numéro."""
    from app.services.illustration_runner import lire_statut_illustration

    etat = lire_statut_illustration(chemin_sortie)
    if not any(s == scene for c in (etat.chapitres if etat else []) for s in c.scenes):
        raise GenerationEchouee("La scène a été refaite pendant la génération : image non gardée, relance-la.")


def demarrer_generation(chemin_sortie: str, scene_id: str, moteur_id: str, prompt: str, ratio: str,
                        ecrire_image, negatif: str = "", graine: int | None = None) -> str:
    """
    Enfile la génération d'UNE image. `ecrire_image(octets)` la rattache à la scène (valide le type, écrit atomiquement) ;
    elle est fournie par la route pour que ce module ne connaisse ni l'état des scènes ni le disque du document.
    Refuse tout de suite un moteur inconnu ou indisponible : pas de travail en file voué à l'échec.
    """
    from app.services.job_manager import enregistrer_job, est_annule, soumettre_travail, supprimer_job_registre

    moteur = moteurs().get(moteur_id)
    if moteur is None:
        raise ValueError("Moteur d'image inconnu.")
    e = moteur.etat()
    if not e.disponible:
        raise MoteurIndisponible(e.raison)

    job_id = str(uuid.uuid4())
    with _verrou:
        deja = [g for g in _generations.values()
                if g["chemin_sortie"] == chemin_sortie and g["scene"] == scene_id and g["statut"] in ("en_attente", "en_cours")]
        if deja:
            raise ValueError("Une génération est déjà en cours pour cette scène.")
        _generations[job_id] = {"job_id": job_id, "chemin_sortie": chemin_sortie, "scene": scene_id, "moteur": moteur_id,
                                "statut": "en_attente", "erreur": "", "debut": time.time()}
    enregistrer_job(job_id)

    def travail() -> None:
        try:
            if est_annule(job_id):
                _maj(job_id, statut="annule")
                return
            _maj(job_id, statut="en_cours")
            # Reconstruit le moteur : consentement et clé sont relus à l'instant de l'envoi, pas à celui de la demande.
            octets = moteurs()[moteur_id].generer(prompt, ratio, negatif, graine)
            ecrire_image(octets)
            _maj(job_id, statut="termine")
        except (MoteurIndisponible, GenerationEchouee) as err:
            _maj(job_id, statut="erreur", erreur=str(err))
        except Exception as err:  # noqa: BLE001 — message sobre : ni clé, ni texte
            _maj(job_id, statut="erreur", erreur=f"Échec inattendu ({type(err).__name__}).")
        finally:
            supprimer_job_registre(job_id)

    soumettre_travail(job_id, travail)
    return job_id
