"""
Glossaire rattaché à un document (épopée E18) : termes à garder tels quels ou à traduire toujours pareil.

Il suit le DOCUMENT SOURCE (pas une traduction ni un modèle) : `<base>.glossaire.json` à côté de la source, doublé
dans le store SQLite. Lecture : le fichier fait foi (lisible et corrigeable à la main), le store sert de filet s'il
manque ou s'il est illisible (même règle que le registre de la Bibliothèque).

Le moteur ne reçoit que les entrées ACCEPTÉES, converties au format du glossaire général (« terme » ou
« terme => traduction », voir services/glossaire.py) : une proposition de l'IA n'est jamais appliquée sans validation.
"""

from __future__ import annotations

import copy
import csv
import io
import json
import os
import re
import threading

from app.services import glossaire, store
from app.services.persistance import ecrire_json_atomique, lire_json_tolerant

SUFFIXE = ".glossaire.json"
TYPES = ("nom_propre", "sigle", "terme_jeu")
ORIGINES = ("moi", "ia")
STATUTS = ("accepte", "a_valider")
LONGUEUR_MAX = 100
TERMES_MAX = 2000
DOSSIER_MODELES = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", "glossaires_modeles"))

# Un glossaire nommé (« Mes glossaires ») se désigne par cet identifiant partout où un document donne son chemin :
# mêmes fonctions de saisie, d'import et d'export. Le partage entre utilisateurs est à venir.
PREFIXE_MODELE = "modele:"
# Le glossaire général se désigne ainsi et s'édite avec les mêmes fonctions. Il reste stocké en liste de chaînes
# (services/glossaire.py) : pas de type, d'origine ni de statut, tout ce qui y est s'applique.
GENERAL = "general"

# Un seul verrou : les modifications sont rares et minuscules (lecture, changement, écriture).
_lock = threading.RLock()


class TermeInvalide(ValueError):
    """Terme ou fichier inacceptable (422)."""


class TermeEnDouble(ValueError):
    """Le terme est déjà dans le glossaire (409)."""


class TermeInconnu(KeyError):
    """Terme absent du glossaire (404)."""


def chemin_glossaire(chemin_source: str) -> str:
    """`<base>.glossaire.json` ; un `_converti_xx.md` partage le glossaire de son PDF. « modele:<nom> » désigne un
    glossaire nommé."""
    if chemin_source.startswith(PREFIXE_MODELE):
        return _chemin_modele(chemin_source[len(PREFIXE_MODELE):])
    from app.services.translation_runner import _base_depuis_source

    return _base_depuis_source(chemin_source) + SUFFIXE


def cle(source: str) -> str:
    """Identité d'un terme : casse et espaces multiples ne comptent pas."""
    return " ".join(source.split()).casefold()


# ── Normalisation ────────────────────────────────────────────────────────────

def _champ(valeur, nom: str) -> str:
    texte = " ".join(str(valeur or "").split())
    if len(texte) > LONGUEUR_MAX:
        raise TermeInvalide(f"{nom} trop long ({LONGUEUR_MAX} caractères au plus).")
    if glossaire.SEPARATEUR in texte:
        raise TermeInvalide(f"{nom} : « {glossaire.SEPARATEUR} » est réservé, séparez le terme et sa traduction.")
    return texte


def type_devine(source: str) -> str:
    return "sigle" if re.fullmatch(r"[A-ZÀ-Þ0-9]{2,6}", source) else "nom_propre"


def normaliser_terme(brut: dict, origine: str = "moi", statut: str = "accepte") -> dict:
    """Entrée propre à partir d'un dict (saisie, import ou proposition). `cible` None = garder tel quel."""
    source = _champ(brut.get("source"), "Terme")
    if not source:
        raise TermeInvalide("Saisissez le terme tel qu'il apparaît dans le document.")
    cible = _champ(brut.get("cible"), "Traduction") or None
    if cible is not None and cible.casefold() == source.casefold():
        cible = None
    type_ = brut.get("type") if brut.get("type") in TYPES else type_devine(source)
    return {
        "source": source, "cible": cible, "type": type_,
        "origine": brut.get("origine") if brut.get("origine") in ORIGINES else origine,
        "statut": brut.get("statut") if brut.get("statut") in STATUTS else statut,
    }


# ── Lecture / écriture ───────────────────────────────────────────────────────

def _vide() -> dict:
    return {"version": 1, "langue_source": None, "langue_cible": None, "termes": [], "ecartes": []}


def _assainir(donnees) -> dict:
    """Un fichier retouché à la main peut contenir n'importe quoi : les entrées inutilisables sont ignorées."""
    propre = _vide()
    if not isinstance(donnees, dict):
        return propre
    for champ in ("langue_source", "langue_cible"):
        if isinstance(donnees.get(champ), str):
            propre[champ] = donnees[champ]
    vus = set()
    for brut in donnees.get("termes") if isinstance(donnees.get("termes"), list) else []:
        if not isinstance(brut, dict):
            continue
        try:
            # Statut absent ou inconnu → à valider : rien ne s'applique sans accord explicite.
            t = normaliser_terme(brut, statut="a_valider")
        except TermeInvalide:
            continue
        if cle(t["source"]) not in vus:
            vus.add(cle(t["source"]))
            propre["termes"].append(t)
    if isinstance(donnees.get("ecartes"), list):
        propre["ecartes"] = [e for e in donnees["ecartes"] if isinstance(e, str)]
    return propre


def charger(chemin_source: str) -> dict:
    if chemin_source == GENERAL:
        # Sans passer par _assainir : une entrée ancienne hors limites serait perdue à l'enregistrement suivant.
        return {**_vide(), "termes": [{**t, "type": type_devine(t["source"]), "origine": "moi", "statut": "accepte"}
                                      for t in herites()]}
    chemin = chemin_glossaire(chemin_source)
    with _lock:
        donnees = lire_json_tolerant(chemin, defaut=None)
        if donnees is None:
            try:
                brut = store.lire_glossaire_document(chemin)
                donnees = json.loads(brut) if brut else None
            except Exception as e:  # noqa: BLE001 — le store ne doit jamais casser un job
                print(f"[glossaire] store illisible : {e}", flush=True)
        return _assainir(donnees)


def _enregistrer(chemin_source: str, donnees: dict) -> None:
    if chemin_source == GENERAL:
        glossaire.sauvegarder_termes([_en_chaine(t) for t in donnees["termes"]])
        return
    chemin = chemin_glossaire(chemin_source)
    ecrire_json_atomique(chemin, donnees)
    try:
        store.ecrire_glossaire_document(chemin, json.dumps(donnees, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001 — le JSON a déjà réussi
        print(f"[glossaire] écriture store ignorée : {e}", flush=True)


def _noter_langues(donnees: dict, langue_source: str | None, langue_cible: str | None) -> None:
    """Les langues sont fixées à la première entrée : les traductions imposées valent pour CETTE langue cible."""
    if not donnees["termes"]:
        donnees["langue_source"] = langue_source or donnees["langue_source"]
        donnees["langue_cible"] = langue_cible or donnees["langue_cible"]
    else:
        donnees["langue_source"] = donnees["langue_source"] or langue_source
        donnees["langue_cible"] = donnees["langue_cible"] or langue_cible


def _trouver(donnees: dict, source: str) -> dict:
    for t in donnees["termes"]:
        if cle(t["source"]) == cle(source):
            return t
    raise TermeInconnu(source)


# ── Modifications ────────────────────────────────────────────────────────────

def ajouter(chemin_source: str, source: str, cible: str | None = None,
            langue_source: str | None = None, langue_cible: str | None = None) -> dict:
    """Ajoute un terme saisi par l'utilisateur. Un doublon est refusé, jamais fusionné en silence."""
    terme = normaliser_terme({"source": source, "cible": cible})
    with _lock:
        donnees = charger(chemin_source)
        try:
            existant = _trouver(donnees, terme["source"])
        except TermeInconnu:
            pass
        else:
            raise TermeEnDouble(f"« {existant['source']} » est déjà dans la liste : modifiez sa ligne.")
        if len(donnees["termes"]) >= TERMES_MAX:
            raise TermeInvalide(f"Glossaire plein ({TERMES_MAX} termes).")
        _noter_langues(donnees, langue_source, langue_cible)
        donnees["termes"].append(terme)
        donnees["ecartes"] = [e for e in donnees["ecartes"] if cle(e) != cle(terme["source"])]
        _enregistrer(chemin_source, donnees)
    return terme


def modifier(chemin_source: str, source: str, changements: dict) -> dict:
    """Change la traduction (vide = garder tel quel), le type ou le statut d'une entrée."""
    with _lock:
        donnees = charger(chemin_source)
        terme = _trouver(donnees, source)
        neuf = dict(terme)
        neuf.update({k: v for k, v in changements.items() if k in ("cible", "type", "statut")})
        terme.update(normaliser_terme(neuf))
        _enregistrer(chemin_source, donnees)
    return terme


def supprimer(chemin_source: str, source: str) -> None:
    """Retire une entrée. Une proposition de l'IA écartée n'est pas reproposée."""
    with _lock:
        donnees = charger(chemin_source)
        terme = _trouver(donnees, source)
        donnees["termes"].remove(terme)
        if terme["origine"] == "ia":
            donnees["ecartes"].append(terme["source"])
        _enregistrer(chemin_source, donnees)


def traiter_propositions(chemin_source: str, accepter: bool) -> int:
    """Accepte ou écarte toutes les propositions en attente. Retourne leur nombre."""
    with _lock:
        donnees = charger(chemin_source)
        attente = [t for t in donnees["termes"] if t["statut"] == "a_valider"]
        for t in attente:
            if accepter:
                t["statut"] = "accepte"
            else:
                donnees["termes"].remove(t)
                donnees["ecartes"].append(t["source"])
        if attente:
            _enregistrer(chemin_source, donnees)
    return len(attente)


def ajouter_propositions(chemin_source: str, propositions: list[dict],
                         langue_source: str, langue_cible: str) -> int:
    """Ajoute les propositions de l'IA « à valider » ; les termes connus ou déjà écartés sont ignorés."""
    ajoutees = 0
    with _lock:
        donnees = charger(chemin_source)
        connus = {cle(t["source"]) for t in donnees["termes"]} | {cle(e) for e in donnees["ecartes"]}
        for brut in propositions:
            try:
                terme = normaliser_terme({**brut, "origine": "ia", "statut": "a_valider"})
            except TermeInvalide:
                continue
            if cle(terme["source"]) in connus or len(donnees["termes"]) >= TERMES_MAX:
                continue
            _noter_langues(donnees, langue_source, langue_cible)
            donnees["termes"].append(terme)
            connus.add(cle(terme["source"]))
            ajoutees += 1
        if ajoutees:
            _enregistrer(chemin_source, donnees)
    return ajoutees


# ── Ce que reçoit le moteur ──────────────────────────────────────────────────

def _en_chaine(terme: dict) -> str:
    cible = terme["cible"]
    return f"{terme['source']} {glossaire.SEPARATEUR} {cible}" if cible else terme["source"]


def termes_pour(texte: str, chemin_source: str, langue_cible: str) -> list[str]:
    """
    Entrées à imposer pour ce morceau : celles du glossaire du document présentes dans le texte, puis celles du
    glossaire général que le document ne redéfinit pas.

    Un terme du document est reconnu en mots entiers (« Ace » ne s'impose pas dans « place »). Si la traduction vise
    une autre langue que celle du glossaire, seuls les termes gardés tels quels restent valables.
    """
    donnees = charger(chemin_source)
    du_document = []
    autre_langue = donnees["langue_cible"] not in (None, langue_cible)
    for t in donnees["termes"]:
        if t["statut"] != "accepte" or (t["cible"] and autre_langue):
            continue
        if glossaire._motif(t["source"]).search(texte):
            du_document.append(_en_chaine(t))
    redefinis = {cle(t["source"]) for t in donnees["termes"] if t["statut"] == "accepte"}
    generaux = [g for g in glossaire.termes_presents(texte) if cle(glossaire.decomposer(g)[0]) not in redefinis]
    return du_document + generaux


def herites() -> list[dict]:
    """Le glossaire général, en lecture : base de tous les documents."""
    sortie = []
    for entree in glossaire.charger_termes():
        source, cible = glossaire.decomposer(entree)
        sortie.append({"source": source, "cible": cible})
    return sortie


# ── Import / export / réutilisation ──────────────────────────────────────────

_FORMULES = ("=", "+", "-", "@")


def _cellule(valeur: str) -> str:
    """Un tableur exécute une cellule qui commence par « = » : on la neutralise (retiré à la relecture)."""
    return "'" + valeur if valeur.startswith(_FORMULES) else valeur


def _lire_cellule(valeur: str) -> str:
    valeur = valeur.strip()
    return valeur[1:] if valeur.startswith("'") and valeur[1:].startswith(_FORMULES) else valeur


def exporter(chemin_source: str, format_: str) -> str:
    """Les termes ACCEPTÉS seulement : une proposition non relue ne voyage pas."""
    donnees = charger(chemin_source)
    termes = [t for t in donnees["termes"] if t["statut"] == "accepte"]
    if format_ == "json":
        return json.dumps({**donnees, "termes": termes, "ecartes": []}, ensure_ascii=False, indent=2)
    if format_ != "csv":
        raise TermeInvalide(f"Format inconnu : {format_}.")
    tampon = io.StringIO()
    ecrivain = csv.writer(tampon, delimiter=";", lineterminator="\r\n")
    ecrivain.writerow(["terme", "traduction", "type"])
    for t in termes:
        ecrivain.writerow([_cellule(t["source"]), _cellule(t["cible"] or ""), t["type"]])
    return "﻿" + tampon.getvalue()      # BOM : Excel lit alors les accents


def lire_contenu(contenu: str, format_: str) -> list[dict]:
    """Entrées brutes d'une liste collée (« terme => traduction »), d'un JSON exporté ou d'un CSV."""
    contenu = contenu.lstrip("﻿")
    if format_ == "liste":
        sortie = []
        for ligne in contenu.splitlines():
            if ligne.strip():
                source, _, cible = ligne.partition(glossaire.SEPARATEUR)
                sortie.append({"source": source, "cible": cible})
        return sortie
    if format_ == "json":
        try:
            donnees = json.loads(contenu)
        except json.JSONDecodeError as e:
            raise TermeInvalide(f"Fichier JSON illisible : {e}") from e
        termes = donnees.get("termes") if isinstance(donnees, dict) else None
        if not isinstance(termes, list):
            raise TermeInvalide("Ce fichier JSON ne contient pas de liste « termes ».")
        sortie = []
        for t in termes:
            if isinstance(t, str):                      # format du glossaire général
                source, cible = glossaire.decomposer(t)
                sortie.append({"source": source, "cible": cible})
            elif isinstance(t, dict):
                sortie.append(t)
        return sortie
    if format_ == "csv":
        premiere = contenu.split("\n", 1)[0]
        separateur = max((";", "\t", ","), key=premiere.count)
        lignes = [ligne for ligne in csv.reader(io.StringIO(contenu), delimiter=separateur) if ligne]
        if lignes and lignes[0][0].strip().casefold() in ("terme", "source"):
            lignes = lignes[1:]
        return [{"source": _lire_cellule(ligne[0]),
                 "cible": _lire_cellule(ligne[1]) if len(ligne) > 1 else "",
                 "type": ligne[2].strip() if len(ligne) > 2 else None} for ligne in lignes]
    raise TermeInvalide(f"Format inconnu : {format_}.")


def importer(chemin_source: str, entrees: list[dict], mode: str = "ajouter",
             langue_source: str | None = None, langue_cible: str | None = None) -> dict:
    """
    `ajouter` (défaut) : les nouveaux seulement, rien n'est écrasé. `remplacer` : la liste du document est remplacée.
    Retourne le compte des ajoutés, des doublons ignorés et des lignes inutilisables.
    """
    if mode not in ("ajouter", "remplacer"):
        raise TermeInvalide(f"Mode inconnu : {mode}.")
    propres, rejetes = [], 0
    for brut in entrees:
        try:
            propres.append(normaliser_terme(brut))
        except TermeInvalide:
            rejetes += 1
    if mode == "remplacer" and not propres:
        raise TermeInvalide("Rien à importer : le glossaire actuel est conservé.")
    ajoutes = doublons = 0
    with _lock:
        donnees = charger(chemin_source)
        if mode == "remplacer":
            donnees = {**_vide(), "ecartes": donnees["ecartes"]}
        connus = {cle(t["source"]) for t in donnees["termes"]}
        for t in propres:
            if cle(t["source"]) in connus or len(donnees["termes"]) >= TERMES_MAX:
                doublons += 1
                continue
            _noter_langues(donnees, langue_source, langue_cible)
            donnees["termes"].append(t)
            connus.add(cle(t["source"]))
            ajoutes += 1
        if ajoutes or mode == "remplacer":
            _enregistrer(chemin_source, donnees)
    return {"ajoutes": ajoutes, "doublons": doublons, "rejetes": rejetes}


def _nom_modele(nom: str) -> str:
    propre = re.sub(r"[^\w \-.()']+", " ", nom or "").strip(" .")
    propre = " ".join(propre.split())[:60]
    if not propre:
        raise TermeInvalide("Donnez un nom au modèle.")
    return propre


def reutilisables(chemin_source: str) -> list[dict]:
    """Ce qu'on peut reprendre : glossaire général, modèles enregistrés, autres documents de la Bibliothèque."""
    from app.services import bibliotheque

    sources = []
    generaux = glossaire.charger_termes()
    if generaux:
        sources.append({"id": "general", "nom": "Glossaire général", "genre": "general", "nb_termes": len(generaux)})
    if os.path.isdir(DOSSIER_MODELES):
        for fichier in sorted(os.listdir(DOSSIER_MODELES)):
            if fichier.endswith(".json"):
                donnees = _assainir(lire_json_tolerant(os.path.join(DOSSIER_MODELES, fichier), defaut=None))
                if donnees["termes"]:
                    sources.append({"id": f"modele:{fichier[:-5]}", "nom": fichier[:-5], "genre": "modele",
                                    "nb_termes": len(donnees["termes"])})
    vus = {chemin_glossaire(chemin_source)}
    sources = [s for s in sources if s["id"] != chemin_source]     # un glossaire nommé ne se reprend pas lui-même
    for doc in bibliotheque.lister_documents():
        autre = doc.get("chemin_source")
        if not autre or chemin_glossaire(autre) in vus:
            continue
        vus.add(chemin_glossaire(autre))
        nb = sum(1 for t in charger(autre)["termes"] if t["statut"] == "accepte")
        if nb:
            sources.append({"id": f"document:{autre}", "nom": os.path.basename(autre), "genre": "document",
                            "nb_termes": nb})
    return sources


def adapter_a_la_langue(identifiant: str, entrees: list[dict], chemin_source: str,
                        langue_cible: str | None, mode: str) -> tuple[list[dict], int, str | None]:
    """
    Reprise d'un glossaire fait pour une autre langue : ses traductions sont vidées et les termes passent « à valider »
    (une cible vide acceptée voudrait dire « garder tel quel »). Retourne (entrées, traductions vidées parmi les
    termes réellement nouveaux, langue cible à noter sur la destination).
    """
    genre, _, reste = identifiant.partition(":")
    if genre == "modele":
        origine = _assainir(lire_json_tolerant(os.path.join(DOSSIER_MODELES, f"{reste}.json"), defaut=None))
    elif genre == "document":
        origine = charger(reste)
    else:      # le glossaire général ne porte pas de langue
        return entrees, 0, langue_cible
    actuel = charger(chemin_source)
    garde_la_sienne = actuel["termes"] and (mode != "remplacer" or not langue_cible)
    destination = ((actuel["langue_cible"] if garde_la_sienne else None) or langue_cible or actuel["langue_cible"]
                   or origine["langue_cible"])
    if not origine["langue_cible"] or origine["langue_cible"] == destination:
        return entrees, 0, destination
    connus = set() if mode == "remplacer" else {cle(t["source"]) for t in actuel["termes"]}
    videes = sum(1 for t in entrees if t.get("cible") and cle(t["source"]) not in connus)
    adaptees = [{**t, "cible": None, "statut": "a_valider"} if t.get("cible") else t for t in entrees]
    return adaptees, videes, destination


def entrees_de(identifiant: str, chemin_source: str) -> list[dict]:
    """Entrées d'une source listée par `reutilisables` (jamais un chemin arbitraire venu du client)."""
    if identifiant not in {s["id"] for s in reutilisables(chemin_source)}:
        raise TermeInvalide("Source de glossaire inconnue.")
    genre, _, reste = identifiant.partition(":")
    if genre == "general":
        return herites()
    if genre == "modele":
        termes = _assainir(lire_json_tolerant(os.path.join(DOSSIER_MODELES, f"{reste}.json"), defaut=None))["termes"]
    else:
        termes = charger(reste)["termes"]
    return [copy.copy(t) for t in termes if t["statut"] == "accepte"]


# ── Glossaires nommés (« Mes glossaires ») ───────────────────────────────────

def _chemin_modele(nom: str) -> str:
    if _nom_modele(nom) != nom:      # rien qui sorte du dossier des glossaires
        raise TermeInvalide(f"Nom de glossaire inacceptable : {nom}")
    return os.path.join(DOSSIER_MODELES, f"{nom}.json")


def modele_existe(identifiant: str) -> bool:
    return os.path.isfile(chemin_glossaire(identifiant))


def _resume(chemin_source: str) -> dict:
    termes = charger(chemin_source)["termes"]
    attente = sum(1 for t in termes if t["statut"] == "a_valider")
    return {"nb_termes": len(termes) - attente, "a_valider": attente}


def lister() -> dict:
    """Le rail de l'onglet Glossaire : général, glossaires nommés, et compte par document de la Bibliothèque."""
    from app.services import bibliotheque

    fichiers = os.listdir(DOSSIER_MODELES) if os.path.isdir(DOSSIER_MODELES) else []
    noms = sorted((f[:-5] for f in fichiers if f.endswith(".json") and _nom_modele(f[:-5]) == f[:-5]), key=str.casefold)
    modeles = [{"id": PREFIXE_MODELE + n, "nom": n, **_resume(PREFIXE_MODELE + n)} for n in noms]
    documents = {d["chemin_source"]: _resume(d["chemin_source"])
                 for d in bibliotheque.lister_documents() if d.get("chemin_source")}
    return {"nb_general": len(glossaire.charger_termes()), "modeles": modeles, "documents": documents}


def _nom_libre(nom: str) -> str:
    """« Jeu (copie) », puis « Jeu (copie 2) »…, dans la limite de longueur d'un nom."""
    n = 1
    while True:
        suffixe = " (copie)" if n == 1 else f" (copie {n})"
        candidat = _nom_modele(nom[:60 - len(suffixe)] + suffixe)
        if not modele_existe(PREFIXE_MODELE + candidat):
            return candidat
        n += 1


def creer(nom: str | None, depuis: str | None = None) -> dict:
    """
    Nouveau glossaire nommé, vide ou copié de `depuis` (« general », « modele:<nom> » ou « document:<chemin> », déjà
    validé par l'appelant). La copie reprend les termes acceptés. Sans nom, une copie prend « <origine> (copie) ».
    """
    genre, _, reste = (depuis or "").partition(":")
    termes: list[dict] = []
    langues = (None, None)
    origine = ""
    if genre == "general":
        termes, origine = herites(), "Général"
    elif genre in ("modele", "document"):
        source = depuis if genre == "modele" else reste
        if genre == "modele" and not modele_existe(source):
            raise TermeInconnu(source)
        donnees = charger(source)
        termes = [t for t in donnees["termes"] if t["statut"] == "accepte"]
        langues = (donnees["langue_source"], donnees["langue_cible"])
        origine = reste if genre == "modele" else os.path.splitext(os.path.basename(reste))[0]
    elif depuis:
        raise TermeInvalide("Source de glossaire inconnue.")
    with _lock:
        if nom and nom.strip():
            nom = _nom_modele(nom)
            if modele_existe(PREFIXE_MODELE + nom):
                raise TermeEnDouble(f"Un glossaire « {nom} » existe déjà.")
        elif origine:
            nom = _nom_libre(origine)
        else:
            raise TermeInvalide("Donnez un nom au glossaire.")
        donnees = {**_vide(), "langue_source": langues[0], "langue_cible": langues[1],
                   "termes": [normaliser_terme(t) for t in termes]}
        _enregistrer(PREFIXE_MODELE + nom, donnees)
    return {"id": PREFIXE_MODELE + nom, "nom": nom, "nb_termes": len(termes)}


def supprimer_modele(identifiant: str) -> None:
    with _lock:
        if not modele_existe(identifiant):
            raise TermeInconnu(identifiant)
        chemin = chemin_glossaire(identifiant)
        os.remove(chemin)
        store.supprimer_glossaire_document(chemin)     # sinon le double du store le ferait revivre


def renommer_modele(identifiant: str, nom: str) -> dict:
    nom = _nom_modele(nom)
    neuf = PREFIXE_MODELE + nom
    with _lock:
        if not modele_existe(identifiant):
            raise TermeInconnu(identifiant)
        if neuf != identifiant:
            # samefile : changer seulement la casse, sur un disque qui l'ignore, n'est pas un doublon.
            if modele_existe(neuf) and not os.path.samefile(chemin_glossaire(neuf), chemin_glossaire(identifiant)):
                raise TermeEnDouble(f"Un glossaire « {nom} » existe déjà.")
            donnees = charger(identifiant)
            supprimer_modele(identifiant)
            _enregistrer(neuf, donnees)
    return {"id": neuf, "nom": nom}
