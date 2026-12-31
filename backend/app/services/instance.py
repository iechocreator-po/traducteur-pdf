"""
Une seule instance du backend s'occupe des données partagées (reprise des jobs, ménage, planificateur).

uvicorn exécute le démarrage AVANT d'ouvrir le port : lancer un backend alors qu'un autre tourne mettait en pause les
traitements du premier, puis échouait sur « port déjà pris ». Le verrou est rendu par le système à la fin du
processus, même après un arrêt brutal.
"""

import os

from app.services import store

_verrous: dict[str, int] = {}


def premiere_instance() -> bool:
    """Vrai si ce processus détient le verrou des données (ou si la plateforme ne sait pas verrouiller)."""
    try:
        import fcntl
    except ImportError:
        return True
    chemin = os.path.abspath(f"{store.CHEMIN_BASE}.lock")
    if chemin in _verrous:
        return True
    descripteur = os.open(chemin, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(descripteur, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(descripteur)
        return False
    _verrous[chemin] = descripteur
    return True
