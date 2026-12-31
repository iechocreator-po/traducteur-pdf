"""
Nettoyage d'un PDF SCANNÉ à plusieurs colonnes (Laboratoire, 10/10/2026).

Problème : un livre scanné porte souvent une couche texte OCR faite sur la page
entière — colonnes lues en travers, double page lue d'un bloc, pied de page
planté au milieu d'un paragraphe. Les extracteurs « texte » (pymupdf4llm,
marker) la reprennent telle quelle. Ici on l'IGNORE et on refait l'OCR
(Tesseract) région par région :

    page → (double page ? gouttière) → colonnes → segments texte/encadré
         → titres numérotés (bandes d'encre) → OCR par segment → Markdown

Principes (mesurés sur « Cycle I (Inward Odyssey) » : 3 pages d'échantillon, 15
titres sur 20 trouvés d'emblée puis 20/20 ; puis le livre complet, 61 pages, qui a
montré que les titres ne sont pas partout des sections consécutives) :

- les colonnes sont mesurées sur les bandes qui RESSEMBLENT à du texte (≥ 2
  gouttières verticales nettes) — une illustration n'en a pas, et la mesurer
  sur la moitié basse de la page échouait dès qu'une illustration y était ;
- un candidat-titre n'est retenu que si son OCR ressemble à un titre numéroté ;
- un numéro de section isolé et mal lu n'est corrigé que si ses DEUX voisins le
  confirment (« 10, 1, 12 » → 11), et chaque réparation est journalisée ;
- un symbole de jeu (icône) lu comme du bruit devient `⟦icône⟧` plutôt qu'un
  caractère inventé ; un « I » lu `|` redevient « I ».

Volontairement SANS LLM : la correction de l'OCR par un modèle local n'a gagné
qu'environ un point de mots reconnus pour 4 minutes de calcul, avec des
altérations de noms propres (voir CLAUDE.md, section « Scan multi-colonnes »).

Limites connues : seuils réglés sur un livre à 3 colonnes ; une page sans
gouttières détectées retombe en pleine largeur ; le texte posé sur une
illustration (bandeau de titre) n'est pas lu.
"""

import concurrent.futures
import datetime
import functools
import hashlib
import io
import os
import re
import shutil
import statistics as st
import subprocess
import tempfile
import threading
import time
import uuid

from app.services.job_manager import (
    enregistrer_job,
    job_actif,
    est_annule,
    soumettre_travail,
    supprimer_job_registre,
)
from app.services.persistance import ecrire_json_atomique, ecrire_texte_atomique, lire_json_tolerant

DPI_RENDU = 200
ECHELLE_OCR = 3            # agrandissement avant Tesseract (mesuré : ×3 suffit, ×4/×5 sans gain)
CONFIANCE_MIN_LIGNE = 55   # sous ce seuil, la ligne est du bruit (illustration, ombre de reliure)
CONFIANCE_MIN_ZONE = 40    # dans une zone déclarée texte par l'utilisateur (voir ocr_lignes)
CONFIANCE_MIN_TITRE = 70   # idem pour une bande de titre (voir ocr_titre)
VERSION_ALGO = 16           # à incrémenter quand un résultat de page n'est plus valable (invalide le cache)
# Redressement (voir estimer_inclinaison). Mesuré sur les 23 pages du Cycle I : les scans à plat restent sous 1°
# (bruit de mesure ±0,7°), la double page photographiée de biais (section 2, p. 8) est à -4,2° / -5,1°. Sous 1°, on
# ne touche pas l'image : une rotation déplacerait les réglages déjà posés à la main pour un gain nul.
INCLINAISON_MIN = 1.0
INCLINAISON_MAX = 6.0
GAIN_MIN_INCLINAISON = 1.3  # l'angle trouvé doit rendre les lignes nettement plus nettes qu'à 0°
# Cisaillement (voir estimer_cisaillement) : page photographiée en biais, lignes horizontales mais colonnes penchées.
# Mesuré sur le Cycle I section 3 (20 demi-pages, 19/11/2026) : p. 8 et 10 à gauche, gouttières décalées de 20 à
# 30 px entre le haut et le bas (k = -0,028 et -0,022, gain 1,19 et 1,13), lues en 1 et 2 colonnes au lieu de 3 ;
# toutes les autres sous |k| = 0,010 et sous un gain de 1,08.
CISAILLEMENT_MIN = 0.012     # dx/dy
CISAILLEMENT_MAX = 0.03
GAIN_MIN_CISAILLEMENT = 1.1  # le cisaillement trouvé doit rendre les gouttières nettement plus nettes
RATIO_DOUBLE_PAGE = 1.25   # largeur/hauteur au-delà duquel la page est une double page
# Page qui n'est pas du texte courant (page titre, couverture) : peu de bandes horizontales ont la forme
# d'un texte en colonnes. Mesuré sur le Cycle I : page titre 5/41, page avec grande illustration 7/20,
# pages de texte ≥ 44/45. En dessous du seuil, la demi-page est lue en pleine largeur.
PART_BANDES_TEXTE_MIN = 0.25
GOUTTIERE_CENTRALE_MIN, GOUTTIERE_CENTRALE_MAX = 0.42, 0.58     # voir _gouttiere_centrale
# Encadré d'une seule ligne (« Choose a party leader and continue. », « See 0068. ») : 21 à 23 px à 200 dpi sur le
# Cycle I ; le seuil de 30 px les laissait dans le texte courant (17/11/2026).
HAUTEUR_MIN_ENCADRE = 18
# Segment plus bas qu'une ligne de texte : ignoré. À 25 px, une ligne seule entre un intertitre et un encadré (« The
# keyword “Labyrinth X” instructs you to », p. 2) et les encadrés d'une ligne étaient jetés sans être lus.
HAUTEUR_MIN_SEGMENT = 12
DEBORD_ENCADRE = 3      # px lus au-delà d'un encadré détecté (le fond lissé le rogne d'autant)
SEUIL_ENCADRE = 248            # fond d'un encadré blanc (85ᵉ centile de la ligne) ; papier ≈ 231
SEUIL_MIN_ENCADRE = 242        # jamais plus bas : un papier clair taché passerait pour un encadré
CONTRASTE_ENCADRE = 12         # un encadré teinté se lit dès qu'il dépasse le papier de la colonne d'autant
PART_MAX_ENCADRE = 0.95       # au-delà, la colonne n'a pas d'encadré : son papier est blanc (Cycle I : vrais encadrés jusqu'à 81 %, page blanche 100 %)
# Encre clairsemée (numéros d'une table des matières) : invisible au 70ᵉ centile, visible au 85ᵉ.
CENTILE_ENCRE_CLAIRSEMEE = 85
LARGEUR_MIN_CLAIRSEMEE = 40    # px ; en dessous, c'est un trait ou une ombre
ECART_MAX_RATTACHEMENT = 60    # px entre la colonne et la bande clairsemée qui la prolonge
MODES_MOITIE = ("auto", "colonnes", "image", "ignorer")
LARGEUR_MIN_COLONNE_DETECTEE = 120  # px : en dessous, une plage d'encre détectée n'est pas une colonne
LARGEUR_MIN_COLONNE = 30       # px : une colonne réglée à la main plus étroite est ignorée
# Zones dessinées à la main dans l'aperçu. Leur contenu n'est plus lu par les colonnes (il est masqué) ;
# chaque zone est rendue selon son type, à sa place dans l'ordre de lecture :
#   illustration : recopiée telle quelle (reconstruction), rien n'est lu ;
#   titre        : lue et rendue en titre (## …, donc un chapitre) ;
#   texte        : lue à part, en paragraphes (ex. un tableau à cheval sur deux colonnes) ;
#   conserver    : lue, mais JAMAIS traduite (voir MARQUE_CONSERVER) ;
#   ignorer      : ni lue ni recopiée.
TYPES_ZONE = ("illustration", "titre", "texte", "conserver", "ignorer")
COTE_MIN_ZONE = 10             # px
NB_MAX_ZONES = 60
# Un texte à ne pas traduire est écrit entre ces deux lignes dans le Markdown nettoyé : translator les masque
# (le modèle ne voit jamais ce texte) et le lecteur de la Bibliothèque n'affiche pas les commentaires.
MARQUE_CONSERVER = ("<!-- conserver -->", "<!-- /conserver -->")
# Pied de page (titre courant + folio) : traduit comme le reste, mais hors du fil du texte. La reconstruction le
# dessine à la place de l'original ; la lecture l'affiche en repère de page discret, la synthèse vocale le saute.
MARQUE_PIED = "<!-- pied -->"
TRAVAILLEURS_PAR_DEFAUT = 3
MARQUEUR_ICONE = "⟦icône⟧"
# Pictogramme situé : « ⟦icône:page.n⟧ ». La page lue (traiter_page avec `numero`) range la boîte de chaque
# pictogramme dans `icones` ; la reconstruction y recolle l'image découpée dans le scan au lieu d'un losange.
RE_ICONE = re.compile(r"⟦icône(?::(\d+)\.(\d+))?⟧")
# Pictogramme lu comme un mot (mesuré sur le Cycle I, 17/11/2026). Une icône de couleur passe souvent pour un mot
# sûr (« fff » 74 %, « M » 91 %) : le texte imprimé est noir, sa part de pixels colorés reste sous 5 %, celle
# des icônes dépasse 12 %. Une vignette noire de tableau (« hd », « ee », « diated ») est peu sûre ET plus haute
# que les lettres de sa ligne. Un mot très peu sûr collé à un pictogramme en est le reste (« id al », « a ced »).
# Exception : le numéro d'entrée en tête de ligne (« 0 0 2 8 ») est imprimé en gros chiffres brun-rouge, donc
# coloré ET haut ; pris pour des pictogrammes, il cassait les renvois « See 0028 » (mesuré le 17/11/2026).
# Les règles de la vignette et du voisin ne valent que dans une zone lue à part (tableau) : dans le texte courant,
# des mots en italique ou à capitale ornée (« Reveal », « odyssey », « Wet ») sont aussi peu sûrs et aussi hauts
# qu'une icône, et un mot mal lu à côté d'un « I » pris pour un symbole (« here... », « and ») n'en est pas le reste.
SATURATION_MOT_ICONE = 0.08     # part de pixels saturés (S > 90) d'un mot
LETTRES_MAX_ICONE_SURE = 3      # au-delà, un mot coloré et sûr est un vrai mot (titre en couleur)
CONFIANCE_MAX_VIGNETTE = 50
HAUTEUR_VIGNETTE = 1.5          # × hauteur médiane des mots de la ligne
CONFIANCE_MAX_VOISIN_ICONE = 20     # « sei » 6, « a » 16 ; à 40, une ligne entière collée à une icône y passait
PONCTUATION_OK = set(".,;:!?—–-“”\"'’‘()…")
# Symbole de jeu imprimé en NOIR juste après une quantité (« Gain +1 Λ », « Lose -1 ✕ », « +2 Ψ ») : ni coloré ni
# toujours peu sûr, il échappe aux règles ci-dessus. Tesseract lit Λ « A », Ω « Q », Ψ « Y »/« W »/« ¥ », ✕ « X »,
# souvent avec 80-96 % de confiance (Cycle I section 3, p. 7 : 30 symboles perdus sur une page, 19/11/2026). Après
# une quantité, un mot de deux lettres au plus qui n'est pas un mot-outil, un mot plus haut que la ligne, ou un mot
# court peu sûr est ce symbole. « Qand » (Ω collé à « and ») est coupé en deux.
_RE_QUANTITE = re.compile(r"^[+\-−–]\d{1,2}$")
MOTS_APRES_QUANTITE = {"to", "or", "of", "in", "on", "at", "if", "an", "as", "per", "and", "for", "the"}
CONFIANCE_MAX_SYMBOLE = 60
_RE_SYMBOLE_COLLE = re.compile(r"^([AQXWYΛΩΨ¥])(and|or|to)([.,;:]?)$")
_RE_QUANTITE_COLLEE = re.compile(r"^([+\-−–]\d{1,2})\.?([AQXWYΛΩΨ¥])([.,;:]?)$")     # « +1.Q. »
CONNECTEURS = {"the", "of", "a", "an", "and", "to", "in", "for", "on", "at", "by", "with"}

# Numéro d'entrée (« 0001 », gros chiffres en tête de ligne) et intertitre (« HOW TO USE THIS BOOK? », corps plus
# gros que le texte) : rendus en paragraphes gras « **…** » et non en « ## » — un « # » ferait un chapitre de
# traduction et une ancre de pagination (voir reconstruction.repartir_par_page). Mesuré sur le Cycle I p. 2-3
# (17/11/2026) : intertitres 1,5 à 3,1 fois la hauteur médiane des lignes, numéros d'entrée 2,4 fois ; au-dessous
# de 1,5, des lignes courtes ordinaires (« metropolis. » 1,42, « “Traitor!” » 1,44). « 0001 So it begins » n'avait
# qu'un mot de 3 lettres : le filtre des paragraphes le jetait.
HAUTEUR_INTERTITRE = 1.5        # × hauteur médiane des lignes du segment
# Ligne tout en capitales : pas de jambage, sa boîte est plus basse à corps égal (« HOW TO USE THIS BOOK? » : 1,41).
HAUTEUR_INTERTITRE_CAPITALES = 1.3
MOTS_MAX_INTERTITRE = 8
CHIFFRES_LUS = str.maketrans("OoQDIl|!SZB", "00001111528")
_RE_GRAS_SEUL = re.compile(r"^\*\*(.+)\*\*$")
# Ligne courte plus basse que cette part de la page : titre courant même sans numéro lu. Mesuré sur le Cycle I
# (17/11/2026) : titres courants à 0,962 et plus bas ; dernières lignes de texte d'une colonne jusqu'à 0,956
# (« shell. It makes sense… », p. 5) — à 0,955, elles étaient prises pour un titre courant et jamais traduites.
LIGNE_BASSE_PIED = 0.96
_RE_PUCE = re.compile(r"^(?:[-–•·]\s|\d{1,2}[.)]\s)")
_RE_PIED = re.compile(r"^(\d{1,3}\s+\D{3,40}|\D{3,40}\s+\d{1,3})$")
_RE_TITRE = re.compile(r"^\d{1,2} [A-Z]\S*(\s\S+)*$")
# numéro d'entrée en gros caractères que Tesseract espace : « 0 2 8 1 As the… » → « 0281 As the… »
_RE_NUMERO_ECLATE = re.compile(r"^((?:\d ){2,5}\d)(?= [A-Z“\"])")


class ScanColonnesEchec(Exception):
    """Échec attendu (Tesseract absent, page illisible) — message affichable tel quel."""


# ── Primitives d'image ────────────────────────────────────────────────────────

def _numpy():
    import numpy as np
    return np


def _lisser(profil, taille: int):
    from scipy.ndimage import uniform_filter1d
    return uniform_filter1d(profil, taille)


def plages(masque, longueur_min: int) -> list[tuple[int, int]]:
    """Plages [debut, fin) consécutives où `masque` est vrai, d'au moins `longueur_min`."""
    sortie, debut = [], None
    for i, v in enumerate(list(masque) + [False]):
        if v and debut is None:
            debut = i
        elif not v and debut is not None:
            if i - debut >= longueur_min:
                sortie.append((debut, i))
            debut = None
    return sortie


def detecter_gouttiere(gris) -> int:
    """Abscisse de la gouttière d'une double page : colonne la plus vide autour du centre."""
    _numpy()  # vérifie que numpy est installé (erreur claire sinon) ; seul le tableau gris est utilisé ici
    h, w = gris.shape
    sombre = (gris < 120).astype(float)[int(h * 0.5):]
    profil = _lisser(sombre.mean(0), 9)
    bas, haut = int(w * 0.44), int(w * 0.56)
    zone = profil[bas:haut]
    # la zone la plus vide peut être large (marges + reliure) : on vise le MILIEU de la plus
    # longue plage vide plutôt que son premier pixel, pour ne pas couper contre une colonne
    plage = max(plages(zone <= zone.min() + 0.002, 1), key=lambda r: r[1] - r[0])
    return bas + (plage[0] + plage[1]) // 2


def _gouttiere_centrale(trou: tuple[int, int], largeur: int) -> bool:
    """
    Une seule gouttière intérieure ne vote que si elle tombe au MILIEU de la demi-page : c'est une page à deux
    colonnes. Exiger deux gouttières (trois colonnes, le Cycle I) laissait une page simple à deux colonnes en
    pleine largeur, lue en travers (audit extraction, 13/11/2026). Fenêtre étroite (42–58 %) : dans une page à
    trois colonnes, les gouttières tombent vers 33 % et 66 %, et une illustration n'a pas de trou centré net.
    """
    milieu = (trou[0] + trou[1]) / 2
    return GOUTTIERE_CENTRALE_MIN * largeur <= milieu <= GOUTTIERE_CENTRALE_MAX * largeur


def detecter_colonnes(gris, x0: int, x1: int, bande: int = 50,
                      journal: list[str] | None = None) -> list[tuple[int, int]]:
    """
    Bornes x des colonnes d'une demi-page. Ne vote que sur les bandes
    horizontales qui ressemblent à du texte (≥ 2 gouttières verticales nettes) :
    une illustration n'en a pas. Le 70ᵉ centile entre bandes évite qu'un
    encadré ou une marge irrégulière referme une gouttière réelle.
    `journal` reçoit, en clair, ce que la détection a dû deviner (affiché comme « page à vérifier »).
    """
    np = _numpy()
    h = gris.shape[0]
    profils, deux_colonnes, examinees = [], [], 0
    for y in range(0, h - bande, bande // 2):
        d = (gris[y:y + bande, x0:x1] < 120).astype(float)
        if d.mean() > 0.30:
            continue
        examinees += 1
        p = _lisser(d.mean(0), 5)
        trous = [r for r in plages(p < 0.01, 12) if r[0] > 20 and r[1] < len(p) - 20]
        if len(trous) >= 2:
            profils.append(p)
        elif len(trous) == 1 and _gouttiere_centrale(trous[0], len(p)):
            deux_colonnes.append(p)
    # Les bandes à une seule gouttière centrale ne servent que si celles à deux gouttières ne suffisent pas : sur
    # le Cycle I complet (61 pages), les mêler aux autres faisait sauter la colonne du milieu d'une demi-page à
    # trois colonnes illustrée (p. 45). Une page qui votait déjà ne change pas.
    if len(profils) < PART_BANDES_TEXTE_MIN * examinees and len(deux_colonnes) >= PART_BANDES_TEXTE_MIN * examinees:
        profils = deux_colonnes
    if not profils:
        return []
    if len(profils) < PART_BANDES_TEXTE_MIN * examinees:
        # Page titre, couverture : quelques grosses lettres font une « colonne » étroite qui coupait le titre.
        if journal is not None:
            journal.append("peu de texte en colonnes (page titre ?) : lue en pleine largeur")
        return []
    profil = np.percentile(np.array(profils), 70, axis=0)
    fusion: list[tuple[int, int]] = []
    for a, b in plages(profil > 0.02, 40):
        if fusion and a - fusion[-1][1] < 14:
            fusion[-1] = (fusion[-1][0], b)
        else:
            fusion.append((a, b))
    colonnes = [(a, b) for a, b in fusion if b - a > LARGEUR_MIN_COLONNE_DETECTEE]
    colonnes = _rattacher_encre_clairsemee(np.array(profils), colonnes, journal)
    return [(max(x0 + a - 6, 0), x0 + b + 6) for a, b in colonnes]


def _rattacher_encre_clairsemee(profils, colonnes: list[tuple[int, int]],
                                journal: list[str] | None) -> list[tuple[int, int]]:
    """
    Table des matières : les numéros de page, alignés à droite et espacés, n'apparaissent pas au 70ᵉ centile ;
    la colonne s'arrêtait au bout des titres et les numéros n'étaient jamais lus (Cycle I, p. 1). Une bande
    d'encre clairsemée qui ne touche aucune colonne ni le bord de la demi-page prolonge la colonne à sa
    GAUCHE (le numéro suit le titre), si elle en est proche. Les bords sont exclus : l'ombre de reliure et
    le bord d'une illustration y forment des bandes du même genre (mesuré p. 1, 2, 5).
    """
    if not colonnes:
        return colonnes
    largeur = profils.shape[1]
    clair = _numpy().percentile(profils, CENTILE_ENCRE_CLAIRSEMEE, axis=0)
    sortie = list(colonnes)
    for a, b in plages(clair > 0.02, LARGEUR_MIN_CLAIRSEMEE):
        if a <= 5 or b >= largeur - 5:
            continue
        if any(min(b, q) > max(a, p) for p, q in sortie):
            continue
        # Large comme une colonne : c'est une colonne dont le texte s'arrête tôt (le bas est une figure ou du blanc),
        # pas des numéros de page. Rattachée à sa voisine, elle était lue en travers des deux (Cycle I section 3,
        # p. 9 : texte sur le tiers haut de la 3ᵉ colonne, 19/11/2026).
        if b - a > LARGEUR_MIN_COLONNE_DETECTEE:
            sortie = sorted(sortie + [(a, b)])
            continue
        gauche =[i for i, (p, q) in enumerate(sortie) if q <= a and a - q <= ECART_MAX_RATTACHEMENT]
        if not gauche:
            continue
        i = gauche[-1]
        suivante = [p for p, _ in sortie if p >= b]
        if suivante and min(suivante) - b < 10:
            continue        # collée à la colonne suivante : rien ne dit à laquelle elle appartient
        sortie[i] = (sortie[i][0], b)
        if journal is not None:
            journal.append("colonne prolongée par des numéros isolés (table des matières ?)")
    return sortie


def decouper_segments(gris_colonne) -> list[tuple[str, int, int]]:
    """
    ('texte'|'encadre', y0, y1) selon le fond : papier ≈ 231, encadré blanc ≈ 255.
    Le fond est le 85ᵉ centile de chaque ligne, insensible à l'encre.
    Une colonne « blanche » presque partout n'a pas d'encadré : c'est le PAPIER qui est blanc (scan binarisé,
    blanchi). Le seuil seul en faisait un unique encadré rendu en citation, titres jamais cherchés (audit
    extraction, 13/11/2026). Un seuil relatif au papier effaçait de vrais encadrés sur le Cycle I (p. 28, 38) :
    on ne neutralise que le cas où la « boîte » couvre presque toute la colonne (PART_MAX_ENCADRE).
    """
    np = _numpy()
    fond = _lisser(np.percentile(gris_colonne, 85, axis=1), 5)
    # Encadré à peine teinté sur papier sombre : le tableau « The Catch » (Cycle I chap. 4 p. 19, fond ≈ 247-249 sur
    # papier ≈ 231) oscillait autour de 248 ; ses rangées 7–8 à Ω tombaient sous le seuil et étaient lues comme du
    # texte courant (« 910? », « 9 Sowing and Reaping » pris pour un titre, 02/12/2026). Seuil abaissé seulement
    # quand le papier de la colonne est nettement plus sombre (contraste ≥ CONTRASTE_ENCADRE).
    papier = float(np.percentile(fond, 20)) if len(fond) else 255.0
    seuil = max(SEUIL_MIN_ENCADRE, min(SEUIL_ENCADRE, papier + CONTRASTE_ENCADRE))
    boite = fond >= seuil
    if len(boite) and boite.mean() > PART_MAX_ENCADRE:
        boite = np.zeros_like(boite)
    sortie, y = [], 0
    for a, b in plages(boite, HAUTEUR_MIN_ENCADRE):
        if a > y:
            sortie.append(("texte", y, a))
        sortie.append(("encadre", a, b))
        y = b
    if y < len(boite):
        sortie.append(("texte", y, len(boite)))
    return sortie


def bandes_titres(gris_segment) -> list[tuple[int, int]]:
    """
    Bandes de lignes (projection horizontale de l'encre). Un titre = une bande
    nettement plus haute que la médiane : le gros numéro de section.
    """
    encre = _lisser((gris_segment < 130).mean(1), 3) > 0.012
    bandes = plages(encre, 6)
    if len(bandes) < 3:
        return []
    mediane = st.median(b - a for a, b in bandes)
    return [(a, b) for a, b in bandes if 1.2 * mediane <= (b - a) <= 3.2 * mediane]


# ── Tesseract ────────────────────────────────────────────────────────────────

def tesseract_disponible() -> bool:
    return shutil.which("tesseract") is not None


def langues_tesseract() -> list[str]:
    if not tesseract_disponible():
        return []
    sortie = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True).stdout
    return [ligne.strip() for ligne in sortie.splitlines()[1:] if ligne.strip()]


def _tesseract(image, psm: int, langue: str, tsv: bool = False, options: list[str] | None = None) -> str:
    """Appelle Tesseract sur une image PIL agrandie, via un fichier temporaire PROPRE
    à l'appel (plusieurs pages tournent en parallèle)."""
    from PIL import Image
    grande = image.resize((image.width * ECHELLE_OCR, image.height * ECHELLE_OCR), Image.LANCZOS)
    with tempfile.TemporaryDirectory(prefix="scan_") as dossier:
        chemin = os.path.join(dossier, "r.png")
        grande.save(chemin)
        cmd = ["tesseract", chemin, "stdout", "-l", langue, "--psm", str(psm)] + list(options or [])
        if tsv:
            cmd.append("tsv")
        env = {**os.environ, "OMP_THREAD_LIMIT": "1"}   # un fil par appel : le parallélisme est au niveau page
        res = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if res.returncode != 0:
        raise ScanColonnesEchec(f"Tesseract a échoué : {res.stderr.strip()[:200]}")
    return res.stdout


def ocr_lignes(image, langue: str, y_decalage: int = 0, zone: bool = False) -> list[dict]:
    """Lignes OCR d'un segment : mots (avec géométrie et confiance), position absolue.
    `zone=True` : zone que l'utilisateur a déclarée texte. Mesuré sur un tableau aéré (Cycle I p. 1) : le mode
    bloc (psm 6) n'y lisait que l'en-tête ; psm 4 lit chaque rangée. Les lignes de chiffres (« 1-3 1-2 »),
    écartées des colonnes comme du bruit d'illustration, et les lignes un peu moins sûres y sont gardées."""
    np = _numpy()
    sat = np.array(image.convert("RGB").convert("HSV"))[..., 1] > 90
    lignes: dict[tuple, list[dict]] = {}
    for ligne in _tesseract(image, 4 if zone else 6, langue, tsv=True).splitlines()[1:]:
        f = ligne.split("\t")
        if len(f) < 12 or not f[11].strip():
            continue
        gx, t, w, h = int(f[6]), int(f[7]), int(f[8]), int(f[9])
        x0, y0 = gx // ECHELLE_OCR, t // ECHELLE_OCR
        x1, y1 = max(x0 + 1, (gx + w) // ECHELLE_OCR), max(y0 + 1, (t + h) // ECHELLE_OCR)
        lignes.setdefault((f[2], f[3], f[4]), []).append(dict(
            l=gx, t=t, w=w, h=h, c=float(f[10]), txt=f[11],
            sat=float(sat[y0:y1, x0:x1].mean()) if sat[y0:y1, x0:x1].size else 0.0,
            # boîte dans la page (x relatif au recadrage : voir _ancrer)
            boite=[x0, y0 + y_decalage, x1, y1 + y_decalage],
        ))
    res = []
    for mots in lignes.values():
        mots = _relire_numero_entree(image, mots, langue)
        if sum(m["c"] for m in mots) / len(mots) < (CONFIANCE_MIN_ZONE if zone else CONFIANCE_MIN_LIGNE):
            continue
        # sans un vrai mot (≥ 3 lettres), c'est du bruit d'illustration
        if not zone and not any(len(re.sub(r"[^A-Za-z]", "", m["txt"])) >= 3 for m in mots):
            continue
        res.append(dict(
            mots=mots, zone=zone,
            gauche=min(m["l"] for m in mots) / ECHELLE_OCR,
            droite=max(m["l"] + m["w"] for m in mots) / ECHELLE_OCR,
            haut=min(m["t"] for m in mots) / ECHELLE_OCR + y_decalage,
        ))
    res.sort(key=lambda L: L["haut"])
    return res


def _relire_numero_entree(image, mots: list[dict], langue: str) -> list[dict]:
    """
    Gros numéro d'entrée en tête de ligne mal lu (« 0 '@) P, Ff » pour 0027, « 0 0 0 iF » pour 0007 : Cycle I
    section 3 p. 7, 19/11/2026) : ses mots hauts sont relus ensemble, chiffres seuls (liste blanche). Lu sur 3 à 5
    chiffres, il remplace les mots de tête ; sinon rien ne change (numero_entree et reparer_entrees prennent le relais).
    Une tête sans aucun chiffre lu (intertitre, lettrine) n'est pas touchée.
    """
    hauteurs = sorted(m["h"] for m in mots)
    ref = hauteurs[len(hauteurs) // 2]
    tete = 0
    while tete < len(mots) and mots[tete]["h"] > HAUTEUR_VIGNETTE * ref:
        tete += 1
    if not tete or tete == len(mots):
        return mots
    lu = "".join(re.sub(r"[^A-Za-z0-9]", "", m["txt"]) for m in mots[:tete])
    if re.fullmatch(r"\d{4}", lu) or not re.search(r"\d", lu.translate(CHIFFRES_LUS)):
        return mots
    x0 = min(m["l"] for m in mots[:tete]) // ECHELLE_OCR
    y0 = min(m["t"] for m in mots[:tete]) // ECHELLE_OCR
    x1 = max(m["l"] + m["w"] for m in mots[:tete]) // ECHELLE_OCR
    y1 = max(m["t"] + m["h"] for m in mots[:tete]) // ECHELLE_OCR
    p = 3
    boite = (max(0, x0 - p), max(0, y0 - p), min(image.width, x1 + p), min(image.height, y1 + p))
    try:
        relu = _tesseract(image.crop(boite), 7, langue, options=["-c", "tessedit_char_whitelist=0123456789"]).strip()
    except ScanColonnesEchec:
        return mots
    relu = re.sub(r"\s", "", relu)
    if not re.fullmatch(r"\d{3,5}", relu):
        return mots
    premier = mots[0]
    gx, t = min(m["l"] for m in mots[:tete]), min(m["t"] for m in mots[:tete])
    numero = dict(premier, txt=relu, c=95.0, l=gx, t=t,
                  w=max(m["l"] + m["w"] for m in mots[:tete]) - gx, h=max(m["t"] + m["h"] for m in mots[:tete]) - t)
    if all("boite" in m for m in mots[:tete]):
        bs = [m["boite"] for m in mots[:tete]]
        numero["boite"] = [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)]
    return [numero] + mots[tete:]


def ocr_titre(image, langue: str) -> tuple[str, float]:
    """OCR d'une bande de titre (une ligne) → (texte, confiance moyenne des mots). Le numéro
    de section est normalisé. La confiance sert à écarter le bruit d'illustration qui, lu par
    Tesseract, ressemble parfois à « 00 SO ae a tery » : un vrai titre est net."""
    mots = []
    for ligne in _tesseract(image, 7, langue, tsv=True).splitlines()[1:]:
        f = ligne.split("\t")
        if len(f) >= 12 and f[11].strip():
            mots.append((float(f[10]), f[11]))
    if not mots:
        return "", 0.0
    conf = sum(c for c, _ in mots) / len(mots)
    t = " ".join(w for _, w in mots)
    num, _, reste = t.partition(" ")
    num = re.sub(r"[^A-Za-z0-9]", "", num)
    if len(num) <= 2:  # confusions courantes de chiffres dans un numéro de section
        num = num.translate(str.maketrans("OolI|QBSZ", "001119852"))
    return f"{num} {reste}".strip(), conf


# ── Texte ────────────────────────────────────────────────────────────────────

def nettoyer_mot(mot: dict, suivant: str = "") -> str:
    """Symbole de jeu lu comme du bruit → marqueur ; « I » mal lu → « I »."""
    t = mot["txt"]
    coeur = re.sub(r"[^A-Za-z0-9]", "", t)
    if not coeur:
        if all(ch in PONCTUATION_OK for ch in t):
            return t
        debut = re.match(r"^[“\"‘'*]*", t).group(0)
        reste = t[len(debut):]
        mince = mot["w"] / max(mot["h"], 1) < 0.5
        if reste and set(reste) <= set("|{}[]()!/\\") and (mince or suivant[:1].islower()):
            return debut.replace("*", "“") + "I"
        return MARQUEUR_ICONE
    if len(coeur) == 1 and not coeur.isdigit() and coeur not in "aAIXYPOSN" and mot["c"] < 60:
        return MARQUEUR_ICONE
    return t


def _ancrer(lignes: list[dict], dx: int) -> list[dict]:
    """Boîtes des mots en coordonnées de la PAGE : ocr_lignes ne connaît que le haut de son recadrage."""
    for L in lignes:
        for m in L["mots"]:
            if "boite" in m:
                b = m["boite"]
                m["boite"] = [b[0] + dx, b[1], b[2] + dx, b[3]]
    return lignes


def _est_pictogramme(mot: dict, hauteur_mediane: float, zone: bool = False) -> bool:
    """Mot qui est en réalité une icône ou une vignette (voir SATURATION_MOT_ICONE)."""
    coeur = re.sub(r"[^A-Za-z0-9]", "", mot["txt"])
    if coeur.isdigit():         # un chiffre, même en couleur, est un chiffre
        return False
    if mot.get("sat", 0.0) > SATURATION_MOT_ICONE and (len(coeur) <= LETTRES_MAX_ICONE_SURE or mot["c"] < 60):
        return True
    return zone and mot["c"] < CONFIANCE_MAX_VIGNETTE and mot["h"] > HAUTEUR_VIGNETTE * hauteur_mediane


def _couper_symboles_colles(mots: list[dict]) -> list[dict]:
    """« +1 Qand » → « +1 », « Q », « and » : le symbole collé au mot suivant (voir _RE_QUANTITE). La boîte est
    partagée au prorata des caractères."""
    sortie = []
    for i, m in enumerate(mots):
        q = _RE_QUANTITE_COLLEE.match(m["txt"])
        c = _RE_SYMBOLE_COLLE.match(m["txt"]) if sortie and _RE_QUANTITE.match(sortie[-1]["txt"]) else None
        if not (c or q):
            sortie.append(m)
            continue
        # q : quantité puis symbole (« +1.Q. ») ; c : symbole puis mot (« Qand »)
        gauche, droite = (q.group(1), q.group(2) + q.group(3)) if q else (c.group(1), c.group(2) + c.group(3))
        part = len(gauche) / len(m["txt"])
        w1 = max(1, round(m["w"] * part))
        sym = dict(m, txt=gauche, w=w1)
        reste = dict(m, txt=droite, l=m["l"] + w1, w=m["w"] - w1)
        if "boite" in m:
            x0, y0, x1, y1 = m["boite"]
            xc = x0 + max(1, round((x1 - x0) * part))
            sym["boite"], reste["boite"] = [x0, y0, xc, y1], [xc, y0, x1, y1]
        sortie += [sym, reste]
    return sortie


def _symbole_apres_quantite(mot: dict, precedent: dict | None, h_med: float) -> bool:
    """Mot qui suit « +1 » / « -2 » et qui est un symbole de jeu lu comme des lettres (voir _RE_QUANTITE)."""
    if precedent is None or not _RE_QUANTITE.match(precedent["txt"]):
        return False
    coeur = re.sub(r"[^A-Za-z0-9]", "", mot["txt"])
    if coeur.isdigit():
        return False
    if not coeur:                       # « ‘ », « ® » : ponctuation seule après une quantité
        return True
    if coeur.lower() in MOTS_APRES_QUANTITE:
        return False
    return (len(coeur) <= 2 or mot["h"] > HAUTEUR_VIGNETTE * h_med
            or (len(coeur) <= 4 and mot["c"] < CONFIANCE_MAX_SYMBOLE))


def texte_ligne(ligne: dict, icones: dict | None = None) -> str:
    """
    Texte d'une ligne OCR. Les pictogrammes consécutifs ne font qu'un. `icones` ({"page": n, "boites": [...]}) :
    chaque pictogramme y range sa boîte (union des mots fusionnés) et devient « ⟦icône:page.k⟧ » ; sans lui,
    « ⟦icône⟧ » (rendu en losange).
    """
    mots = _couper_symboles_colles(ligne["mots"])
    hauteurs = sorted(m["h"] for m in mots)
    h_med = hauteurs[len(hauteurs) // 2] if hauteurs else 0
    jetons = [nettoyer_mot(m, mots[i + 1]["txt"] if i + 1 < len(mots) else "") for i, m in enumerate(mots)]
    jetons = [MARQUEUR_ICONE if _symbole_apres_quantite(m, mots[i - 1] if i else None, h_med) else j
              for i, (m, j) in enumerate(zip(mots, jetons))]
    # numéro d'entrée en tête de ligne : les mots hauts du début, s'il y a un chiffre parmi eux, restent du texte
    tete = 0
    while tete < len(mots) and mots[tete]["h"] > HAUTEUR_VIGNETTE * h_med:
        tete += 1
    numero = tete if any(re.search(r"\d", m["txt"]) for m in mots[:tete]) else 0
    jetons = [MARQUEUR_ICONE if i >= numero and _est_pictogramme(m, h_med, ligne.get("zone", False)) else j
              for i, (m, j) in enumerate(zip(mots, jetons))]
    change = ligne.get("zone", False)
    while change:       # un mot très peu sûr collé à un pictogramme en est le reste
        change = False
        for i, m in enumerate(mots):
            if i >= numero and jetons[i] != MARQUEUR_ICONE and m["c"] < CONFIANCE_MAX_VOISIN_ICONE and any(
                    0 <= j < len(jetons) and jetons[j] == MARQUEUR_ICONE for j in (i - 1, i + 1)):
                jetons[i], change = MARQUEUR_ICONE, True
    sortie: list[str] = []
    i = 0
    while i < len(jetons):
        if jetons[i] != MARQUEUR_ICONE:
            sortie.append(jetons[i])
            i += 1
            continue
        j = i
        while j < len(jetons) and jetons[j] == MARQUEUR_ICONE:
            j += 1
        boites = [mots[k]["boite"] for k in range(i, j) if "boite" in mots[k]]
        if icones is not None and icones.get("page") and len(boites) == j - i:
            icones["boites"].append([min(b[0] for b in boites), min(b[1] for b in boites),
                                     max(b[2] for b in boites), max(b[3] for b in boites)])
            sortie.append(f"⟦icône:{icones['page']}.{len(icones['boites'])}⟧")
        else:
            sortie.append(MARQUEUR_ICONE)
        i = j
    return " ".join(sortie).strip()


def est_pied_de_page(texte: str, y_abs: float, hauteur_page: int) -> bool:
    """En-tête/pied courant (« 92 Titre du livre ») : court, numéroté, en bord de page."""
    if not (y_abs > 0.93 * hauteur_page or y_abs < 0.04 * hauteur_page):
        return False
    # 8 mots : « 6 Truth of the Labyrinth Main Story » (7) passait pour du texte et revenait traduit (Cycle I p. 3)
    en_bas = y_abs > 0.93 * hauteur_page
    if len(texte.split()) > (8 if en_bas else 6):     # en haut, 6 : « 3 apples were eaten by the crew » est du texte
        return False
    # Sous la limite basse du texte recréé (reconstruction.MARGE_BAS), une ligne courte est un titre courant même
    # quand l'OCR a perdu son numéro (« Truth of the Labyrinth Main Story », folio de droite des p. 3, 4, 7).
    return bool(_RE_PIED.match(texte)) or y_abs > LIGNE_BASSE_PIED * hauteur_page


def lignes_vers_blocs(lignes: list[dict], largeur_col: float, hauteur_page: int,
                      filtrer: bool = True, icones: dict | None = None,
                      corps_defaut: float | None = None, pieds: list | None = None,
                      textes_pieds: list | None = None) -> list[tuple[str, str]]:
    """Lignes → paragraphes. Nouveau paragraphe sur retrait ou sur ligne courte finissant
    une phrase ; les mots coupés en fin de ligne sont recollés.
    filtrer=False (zone dessinée à la main) : rien n'est jeté, ni paragraphe court ni ligne prise pour un pied de
    page : l'utilisateur a dit que c'était du texte."""
    blocs: list[tuple[str, str]] = []
    cur, prec = "", None
    gauche0 = min((L["gauche"] for L in lignes), default=0)
    medianes = [st.median(m["h"] for m in L["mots"]) for L in lignes if L["mots"]]
    corps = st.median(medianes) if len(medianes) >= 3 else corps_defaut
    garder = set()      # index des paragraphes qui suivent un numéro d'entrée : jamais filtrés
    # Le gros numéro occupe deux lignes : la suivante est décalée de sa largeur, ce n'est pas un retrait de paragraphe.
    lignes_sous_numero = 0

    def vider():
        nonlocal cur
        if cur:
            blocs.append(("para", _RE_NUMERO_ECLATE.sub(lambda m: m.group(1).replace(" ", ""), cur, count=1)))
            cur = ""

    for L in lignes:
        mots = L["mots"]
        if not mots:
            continue
        num, tete = numero_entree(mots, corps)
        if num:
            vider()
            blocs.append(("entree", num))
            garder.add(len(blocs))
            lignes_sous_numero = 2
            L = dict(L, mots=mots[tete:])
            if not L["mots"]:
                prec = None
                continue
        txt = texte_ligne(L, icones)
        if txt and filtrer and est_pied_de_page(txt, L["haut"], hauteur_page):
            # hors du fil du texte ; redessiné à sa place par la reconstruction (folio « 4 What is this book? »),
            # traduit (`textes_pieds`, même rang que sa boîte dans `pieds`)
            boites = [m["boite"] for m in L["mots"] if "boite" in m]
            if pieds is not None and boites:
                pieds.append([min(b[0] for b in boites), min(b[1] for b in boites),
                              max(b[2] for b in boites), max(b[3] for b in boites)])
                if textes_pieds is not None:
                    textes_pieds.append(txt)
            continue
        if not txt:
            continue
        if not num and est_intertitre(L, corps, txt):
            vider()
            if blocs and blocs[-1][0] == "intertitre" and prec is not None and prec.get("_intertitre"):
                blocs[-1] = ("intertitre", blocs[-1][1] + " " + txt)     # intertitre sur deux lignes
            else:
                blocs.append(("intertitre", txt))
            prec = dict(L, _intertitre=True)
            continue
        retrait = L["gauche"] - gauche0 > 0.05 * largeur_col and not lignes_sous_numero
        # Élément de liste (« - 4+ tokens: … », « · 2 tokens », « 1. Un groupe… ») : toujours un nouveau paragraphe.
        puce = bool(_RE_PUCE.match(txt))
        lignes_sous_numero = max(0, lignes_sous_numero - 1)
        courte = prec and (prec["droite"] - gauche0) < 0.80 * largeur_col and re.search(r"[.!?”\"]$", cur)
        if cur and (retrait or courte or puce) and not num:
            vider()
        if cur.endswith("-") and txt[:1].islower():
            cur = cur[:-1] + txt
        else:
            cur = (cur + " " + txt).strip()
        prec = L
    vider()
    return [(k, t) for i, (k, t) in enumerate(blocs)
            if not filtrer or k != "para" or i in garder
            # un renvoi à 4 chiffres compte comme un mot : « See 0068. », seul dans son encadré, n'est pas du bruit
            or len(re.findall(r"[A-Za-z]{3,}", t)) + len(re.findall(r"\b\d{4}\b", t)) >= 2]


def numero_entree(mots: list[dict], corps: float | None) -> tuple[str | None, int]:
    """
    Numéro d'entrée en tête de ligne → (« 0001 », nombre de mots qu'il occupe), sinon (None, 0).
    Les mots de tête nettement plus hauts que le texte forment le numéro, même mal lus : « 0 0 0) 6 » → 0006,
    « 0 0 I 3 » → 0013 ; un mot illisible (« Ff », « ') ») devient « ? », réparé par la séquence (reparer_entrees).
    """
    hauteurs = sorted(m["h"] for m in mots)
    ref = corps or hauteurs[len(hauteurs) // 2]
    tete = 0
    while tete < len(mots) and mots[tete]["h"] > HAUTEUR_VIGNETTE * ref:
        tete += 1
    if not tete or tete == len(mots) and len(mots) == 1 and not re.fullmatch(r"\d{4}", mots[0]["txt"]):
        return None, 0
    chiffres, n = "", 0
    for m in mots[:tete]:
        coeur = re.sub(r"[^A-Za-z0-9]", "", m["txt"])
        lu = coeur.translate(CHIFFRES_LUS)
        if lu.isdigit():
            chiffres += lu
        elif len(coeur) <= 2:           # chiffre illisible (« Ff », « ') »)
            chiffres += "?"
        else:                           # un vrai mot (« “Traitor!” », ou « “Phaedra,” » haut par ses guillemets)
            break
        n += 1
    tete = n
    lus = sum(c.isdigit() for c in chiffres)
    if lus < 2 or (lus == 2 and len(chiffres) != 4) or len(chiffres) > 5:   # « ??35 » : 4 positions, 2 lues
        return None, 0
    return chiffres.rjust(4, "0") if "?" not in chiffres else chiffres, tete


def est_intertitre(ligne: dict, corps: float | None, texte: str) -> bool:
    """Ligne courte en corps nettement plus gros que le texte, qui commence par une majuscule (voir HAUTEUR_INTERTITRE)."""
    if corps is None or len(ligne["mots"]) > MOTS_MAX_INTERTITRE:
        return False
    h = st.median(m["h"] for m in ligne["mots"])
    premiere = next((c for c in texte if c.isalpha()), "")
    lettres = [c for c in texte if c.isalpha()]
    seuil = HAUTEUR_INTERTITRE_CAPITALES if len(lettres) >= 4 and all(c.isupper() for c in lettres) else HAUTEUR_INTERTITRE
    return h >= seuil * corps and premiere.isupper()


def reparer_entrees(blocs: list[tuple[str, str]], journal: list[str]) -> list[tuple[str, str]]:
    """Numéro d'entrée mal lu (« 000? », « 0?08 ») : rétabli par son voisin (précédent + 1 ou suivant − 1) quand le
    motif lu le permet ; sinon laissé tel quel et journalisé (jamais un numéro inventé)."""
    idx = [i for i, (k, _) in enumerate(blocs) if k == "entree"]
    sortie = list(blocs)

    def valeur(p):
        t = sortie[idx[p]][1] if 0 <= p < len(idx) else ""
        return int(t) if re.fullmatch(r"\d{4}", t) else None

    def ecarts(lu: str, v: str) -> int:
        return sum(a != b and a != "?" for a, b in zip(lu, v)) if len(lu) == 4 else 4

    change, tours = True, 0
    while change and tours < 10:    # jusqu'à stabilité (borné) : un numéro réparé sert de voisin aux autres (« 00?2 », « ?073 »)
        change, tours = False, tours + 1
        for p, i in enumerate(idx):
            lu = sortie[i][1]
            avant, apres = valeur(p - 1), valeur(p + 1)
            accord = avant is not None and apres is not None and apres == avant + 2
            if re.fullmatch(r"\d{4}", lu) and not (accord and int(lu) != avant + 1 and ecarts(lu, f"{avant + 1:04d}") <= 1):
                continue            # lisible et à sa place (ou rien pour le contredire)
            candidats = [c for c in (avant + 1 if avant is not None else None, apres - 1 if apres is not None else None)
                         if c is not None and 0 <= c <= 9999]
            motif = re.compile("^" + lu.rjust(4, "?").replace("?", r"\d") + "$")
            bon = next((f"{c:04d}" for c in candidats if motif.match(f"{c:04d}")), None)
            # Les deux voisins s'accordent : un numéro mal lu à un ou deux chiffres près (« 0940 », « 0?01 »), ou à
            # un chiffre de trop (« 00030 »), est le numéro attendu.
            if not bon and accord and (ecarts(lu, f"{avant + 1:04d}") <= 2 or f"{avant + 1:04d}" in lu
                                       or f"{(avant + 1) % 100:02d}" in lu[-3:]):
                bon = f"{avant + 1:04d}"
            if bon and bon != lu:
                journal.append(f"numéro d'entrée « {lu} » lu → {bon} (voisins)")
                sortie[i] = ("entree", bon)
                change = True
    for i in idx:
        if not re.fullmatch(r"\d{4}", sortie[i][1]):
            journal.append(f"numéro d'entrée « {sortie[i][1]} » illisible, laissé tel quel")
    return sortie


def reparer_titres(blocs: list[tuple[str, str]], journal: list[str]) -> list[tuple[str, str]]:
    """
    Titres sur deux lignes (« 7 Blood of the » / « Mother … ») et numéro isolé mal lu.

    Un numéro n'est corrigé que s'il est CONFIRMÉ des deux côtés : le précédent est N, le
    suivant est N+2, donc celui-ci ne peut être que N+1 (« 10, 1, 12 » → 11). Sans ces deux
    voisins consécutifs, on ne touche à rien : le document complet de test porte d'autres
    titres numérotés par plages (« 3-4 », lus « 34 ») où une règle « la séquence attendue »
    ABÎMAIT des numéros corrects (mesuré : « 95 → 1 », « 12 → 2 »…). Toute réparation est
    journalisée.
    """
    # 1. titres coupés sur deux lignes
    fus: list[list] = []   # [type, texte, titre_incomplet]
    for k, t in blocs:
        if k == "para" and fus and fus[-1][0] == "titre" and fus[-1][2]:
            mot, _, reste = t.partition(" ")
            fus[-1][1] += " " + mot
            fus[-1][2] = False
            journal.append(f"titre complété par le mot suivant : {fus[-1][1]!r}")
            if reste:
                fus.append(["para", reste, False])
            continue
        fus.append([k, t, k == "titre" and t.split()[-1].lower() in CONNECTEURS])

    # 2. numéro isolé confirmé par ses voisins
    idx = [i for i, (k, _, _) in enumerate(fus) if k == "titre" and fus[i][1].split()[0].isdigit()]
    for pos in range(1, len(idx) - 1):
        i = idx[pos]
        prec = int(fus[idx[pos - 1]][1].split()[0])
        suiv = int(fus[idx[pos + 1]][1].split()[0])
        num, _, reste = fus[i][1].partition(" ")
        if int(num) != prec + 1 and suiv == prec + 2:
            journal.append(f"numéro {num} → {prec + 1} ({reste}) : confirmé par {prec} et {suiv}")
            fus[i][1] = f"{prec + 1} {reste}"
    return [(k, t) for k, t, _ in fus]


def blocs_vers_markdown(blocs: list[tuple[str, str]]) -> str:
    md = []
    for k, t in blocs:
        if k == "titre":
            md.append(f"\n## {t}\n")
        elif k == "encadre":
            md.append("> " + t + "\n")
        elif k == "conserve":
            md.append(f"{MARQUE_CONSERVER[0]}\n{t}\n{MARQUE_CONSERVER[1]}\n")
        elif k in ("entree", "intertitre"):
            md.append(f"**{t}**\n")
        elif k == "tirage":
            md.append(t + "\n")
        elif k == "pied":
            md.append(f"{MARQUE_PIED}\n{t}\n")
        else:
            md.append(t + "\n")
    return "\n".join(md)


# ── Une page ─────────────────────────────────────────────────────────────────

def _decouper_titres(gris_segment, image_segment, langue: str, origine: tuple[int, int] = (0, 0),
                     retirees: list | None = None):
    """[(type, y0, y1, texte)] — un candidat n'est retenu que si son OCR ressemble à un
    titre numéroté ; les rejets restent dans le corps du texte. `origine` : (x, y) du segment dans la page,
    pour reconnaître les titres que l'utilisateur a retirés (`retirees`, voir detections_retirees)."""
    sortie, y = [], 0
    for a, b in _bandes_retenues(gris_segment, origine[0], origine[0] + image_segment.width, origine[1], retirees):
        a2, b2 = max(a - 3, 0), min(b + 3, len(gris_segment))
        t, conf = ocr_titre(image_segment.crop((0, a2, image_segment.width, b2)), langue)
        if not _RE_TITRE.match(t) or len(t) > 60 or conf < CONFIANCE_MIN_TITRE:
            continue
        if a2 > y:
            sortie.append(("texte", y, a2, ""))
        sortie.append(("titre", a2, b2, t))
        y = b2
    if y < len(gris_segment):
        sortie.append(("texte", y, len(gris_segment), ""))
    return sortie or [("texte", 0, len(gris_segment), "")]


def meme_zone(r, q) -> bool:
    """Deux rectangles désignent la même zone s'ils se recouvrent à plus de moitié (intersection / union) : une
    détection retirée est reconnue même si un réglage voisin l'a décalée de quelques pixels."""
    ix = max(0, min(r[2], q[2]) - max(r[0], q[0]))
    iy = max(0, min(r[3], q[3]) - max(r[1], q[1]))
    inter = ix * iy
    union = (r[2] - r[0]) * (r[3] - r[1]) + (q[2] - q[0]) * (q[3] - q[1]) - inter
    return union > 0 and inter / union >= 0.5


def _retiree(rect, retirees: list | None) -> bool:
    return bool(retirees) and any(meme_zone(rect, q) for q in retirees)


def _segments_lus(gris, a: int, b: int, retirees: list | None):
    """decouper_segments d'une colonne, où un encadré que l'utilisateur a retiré redevient du texte courant."""
    for genre, y0, y1 in decouper_segments(gris[:, a:b]):
        if genre == "encadre" and _retiree([a, y0, b, y1], retirees):
            genre = "texte"
        yield genre, y0, y1


PART_MIN_FILET = 0.6        # part de la largeur d'une ligne de pixels sombres (< 215) : un filet de tableau
EPAISSEUR_MAX_FILET = 3     # px ; plus épais, c'est une ligne de texte gras (0,5 à 0,6 sur 6 px, Cycle I sect. 5 p. 6)


def _trait_fin(part, a: int, b: int) -> bool:
    """Les lignes [a, b) forment un trait fin : au plus EPAISSEUR_MAX_FILET px, papier clair juste au-dessus et
    au-dessous (une ligne de texte dense passe la part d'encre, mais sur toute la hauteur de ses lettres)."""
    if b - a > EPAISSEUR_MAX_FILET:
        return False
    avant = part[a - 2] if a >= 2 else 0.0
    apres = part[b + 1] if b + 1 < len(part) else 0.0
    return avant < 0.3 and apres < 0.3


def _lire_encadre(image_lue, x0: int, x1: int, haut: int, bas: int, langue: str) -> list[dict]:
    """Lignes OCR d'un encadré. Un petit encadré d'une ligne écarté par la confiance (rangée de tableau : « 3-4 » lu
    « go » à 0 %, case à cocher à 49 %) est relu avec les seuils d'une zone."""
    lignes = _ancrer(ocr_lignes(image_lue.crop((x0, haut, x1, bas)), langue, y_decalage=haut), x0)
    if not lignes and bas - haut <= HAUTEUR_MAX_RANGEE:
        lignes = _ancrer(ocr_lignes(image_lue.crop((x0, haut, x1, bas)), langue, y_decalage=haut, zone=True), x0)
    return lignes


def _rangees_aux_filets(gris, image_lue, a: int, b: int, y0: int, y1: int, h: int, langue: str) -> list | None:
    """
    Encadré coupé à ses filets (voir _couper_aux_filets) et lu rangée par rangée → [(haut, lignes)], SEULEMENT si
    chaque rangée lue est une rangée de tirage. Sinon None : l'encadré est lu d'un bloc. Une liste à filets qui n'est
    pas un tableau de tirage (« Scroll 13914152012118 », Cycle I sect. 5 p. 4) perdait ses rangées, une à une
    écartées comme du bruit (un seul vrai mot chacune).
    """
    morceaux = _couper_aux_filets(gris[y0:y1, a:b])
    if len(morceaux) < 2:
        return None
    sortie = []
    for p, q in morceaux:
        haut, bas = max(0, y0 + p - DEBORD_ENCADRE), min(h, y0 + q + DEBORD_ENCADRE)
        lignes = _lire_encadre(image_lue, a + 4, b - 4, haut, bas, langue)
        if not lignes or any(_rangee(L, image_lue, langue) is None for L in lignes):
            return None
        sortie.append((y0 + p, lignes))
    return sortie


def _couper_aux_filets(gris_encadre) -> list[tuple[int, int]]:
    """
    Encadré coupé aux filets horizontaux qui le traversent, quand chaque morceau a la hauteur d'une rangée (voir
    HAUTEUR_MAX_RANGEE) : un tableau sur un seul fond teinté (« The Catch », Cycle I chap. 4 p. 19) devient une
    rangée par encadré, comme les tableaux d'une boîte par rangée. Lu d'un bloc, Tesseract mêlait deux rangées
    (« 6 A. Light in the Dark ie 8 Beachhead »). Sans filet, ou avec un morceau plus haut qu'une rangée (encadré de
    texte), l'encadré reste entier.
    """
    h = len(gris_encadre)
    part = (gris_encadre < 215).mean(axis=1)
    bornes = [(a, b) for a, b in plages(part >= PART_MIN_FILET, 1) if _trait_fin(part, a, b)]
    if not bornes:
        return [(0, h)]
    morceaux, y = [], 0
    for a, b in bornes:
        if a > y:
            morceaux.append((y, a))
        y = b
    if y < h:
        morceaux.append((y, h))
    morceaux = [(p, q) for p, q in morceaux if q - p >= HAUTEUR_MIN_SEGMENT]
    if len(morceaux) < 2 or any(q - p > HAUTEUR_MAX_RANGEE for p, q in morceaux):
        return [(0, h)]
    return morceaux


# ── En-tête de rubrique ──────────────────────────────────────────────────────
# « α  The Catch ⊡ | Heritage » (Cycle I chap. 4, 02/12/2026) : grosse clé du tableau de tirage, filet horizontal
# au-dessus du titre, pictogramme, barre verticale, catégorie en italique. Lue comme une ligne de texte, la clé α
# devenait « CX », le pictogramme « GE_ » ou disparaissait dans le mot voisin (« CatchGE_ »), la barre « I ». La
# géométrie (filet + barre) la reconnaît ; chaque partie est lue à part : clé (comme une clé de tirage), titre,
# pictogramme (recopié en image), catégorie.
PART_MIN_FILET_RUBRIQUE = 0.5   # longueur du filet / largeur de la colonne
RETRAIT_MIN_RUBRIQUE = 0.08     # le filet commence après la clé : jamais au bord gauche de la colonne
HAUTEUR_MIN_BARRE = 20          # px de barre verticale sous le filet
HAUTEUR_MAX_BARRE = 60
LONGUEUR_MIN_RESTE_FILET = 25   # px : course d'encre horizontale plus longue qu'aucune lettre (reste de filet)
# clés lues autrement qu'en tableau (la clé d'en-tête est plus grosse) ; complètent CLES_LETTRES
CLES_RUBRIQUE = {"CX": "α", "Cx": "α", "cx": "α", "ct": "α", "(X": "α", "OQ": "Ω", "QO": "Ω"}


def detecter_rubriques(gris, a: int, b: int) -> list[dict]:
    """En-têtes de rubrique d'une colonne : [{y0, y1, filet (x0, x1), barre}] en coordonnées de la page."""
    largeur = b - a
    col = gris[:, a:b]
    sombre = col < 170
    # filet légèrement penché : réunion de 3 lignes de pixels, petits trous comblés
    union = sombre[:-2] | sombre[1:-1] | sombre[2:]
    sortie, y = [], 0
    while y < len(union):
        rangee = union[y]
        if rangee.mean() < PART_MIN_FILET_RUBRIQUE * 0.9:
            y += 1
            continue
        runs = plages(_lisser(rangee.astype(float), 7) > 0.5, int(PART_MIN_FILET_RUBRIQUE * largeur))
        run = max(runs, key=lambda r: r[1] - r[0], default=None)
        if run is None or run[0] < RETRAIT_MIN_RUBRIQUE * largeur or run[1] < largeur * 0.88:
            y += 1
            continue
        x0, x1 = run
        # un trait fin : papier clair juste au-dessus et au-dessous (des lignes de texte identiques empilées passent
        # la longueur, pas la finesse)
        if (y >= 3 and sombre[y - 3, x0:x1].mean() >= 0.3) or (y + 5 < len(sombre) and sombre[y + 5, x0:x1].mean() >= 0.3):
            y += 1
            continue
        # barre verticale fine qui descend du filet, dans la moitié droite du filet
        bas_barre, barre = None, None
        for x in range(x0 + (x1 - x0) // 3, x1 - 4):
            colonne = col[y + 2:y + 2 + HAUTEUR_MAX_BARRE, x] < 200
            n = 0
            while n < len(colonne) and colonne[n]:
                n += 1
            if n < HAUTEUR_MIN_BARRE or (bas_barre is not None and n <= bas_barre - y - 2):
                continue
            cotes = [col[y + 2:y + 2 + n, xc] < 200 for xc in (x - 3, x + 3) if 0 <= xc < largeur]
            if any(c.mean() >= 0.5 for c in cotes):     # trop large pour une barre : une lettre, un aplat
                continue
            bas_barre, barre = y + 2 + n, a + x
        if barre is None:
            y += 1
            continue
        sortie.append(dict(y0=max(0, y - 4), y1=min(len(gris), bas_barre + 4), filet=(a + x0, a + x1), barre=barre))
        y = bas_barre + 4
    return sortie


def _hors_bandes(segments, bandes: list[tuple[int, int]]):
    """Segments (genre, y0, y1) privés des bandes [y0, y1) : un segment qui en contient une est coupé en deux, pour
    que le texte d'après la bande vienne APRÈS elle dans l'ordre de lecture (clé = haut du morceau)."""
    for genre, y0, y1 in segments:
        morceaux = [(y0, y1)]
        for p, q in bandes:
            morceaux = [m for s, e in morceaux for m in ((s, min(e, p)), (max(s, q), e)) if m[1] > m[0]]
        for s, e in morceaux:
            yield genre, s, e


def _mots_tsv(image, psm: int, langue: str) -> list[dict]:
    """Mots d'un recadrage (une ligne), en pixels du recadrage : {txt, c, x0, x1, y0, y1}."""
    mots = []
    for ligne in _tesseract(image, psm, langue, tsv=True).splitlines()[1:]:
        f = ligne.split("\t")
        if len(f) >= 12 and f[11].strip():
            x, y = int(f[6]) // ECHELLE_OCR, int(f[7]) // ECHELLE_OCR
            w, h = int(f[8]) // ECHELLE_OCR, int(f[9]) // ECHELLE_OCR
            mots.append(dict(txt=f[11], c=float(f[10]), x0=x, x1=x + max(1, w), y0=y, y1=y + max(1, h)))
    return mots


def _cle_rubrique(image, langue: str) -> str | None:
    """Clé d'une rubrique (« α », « 2–3 », « Ω ») ; None si illisible (jamais une clé inventée). Lue en ligne (psm 7)
    puis en mot (psm 8) : la ligne lit « 2-3 » que le mot lit « 25 », le mot lit « CX » (α) que la ligne ne lit pas."""
    cles = {**CLES_LETTRES, **CLES_RUBRIQUE}
    try:
        for psm in (7, 8):
            t = re.sub(r"\s", "", " ".join(m["txt"] for m in _mots_tsv(image, psm, langue))).strip(".,;:'’‘_")
            if t in cles:
                return cles[t]
            t = re.sub(r"[—–]", "-", t)
            if _RE_CLE_TIRAGE.match(t):
                return t.replace("-", "–")
        relu = _tesseract(image, 7, langue, options=["-c", "tessedit_char_whitelist=0123456789-"]).strip()
        relu = re.sub(r"\s", "", relu)
        return relu.replace("-", "–") if _RE_CLE_TIRAGE.match(relu) else None
    except ScanColonnesEchec:
        return None


def _boite_encre(encre, x0: int, x1: int) -> tuple[int, int, int, int] | None:
    """Boîte de l'encre (masque booléen) de encre[:, x0:x1], en coordonnées du masque ; None s'il n'y en a pas."""
    np = _numpy()
    zone = encre[:, max(0, x0):max(0, x1)]
    xs, ys = np.nonzero(zone.any(axis=0))[0], np.nonzero(zone.any(axis=1))[0]
    if not len(xs):
        return None
    return x0 + int(xs[0]), int(ys[0]), x0 + int(xs[-1]) + 1, int(ys[-1]) + 1


def _caracteres(image, langue: str) -> list[dict]:
    """Caractères d'une ligne avec leur boîte (« makebox » de Tesseract), en pixels du recadrage : {c, x0, x1, h}."""
    try:
        sortie = _tesseract(image, 7, langue, options=["makebox"])
    except ScanColonnesEchec:
        return []
    car = []
    for ligne in sortie.splitlines():
        f = ligne.split(" ")
        if len(f) >= 5 and len(f[0]) == 1:
            car.append(dict(c=f[0], x0=int(f[1]) // ECHELLE_OCR, x1=int(f[3]) // ECHELLE_OCR,
                            h=(int(f[4]) - int(f[2])) // ECHELLE_OCR))
    return car


def lire_rubrique(image_lue, gris, rub: dict, a: int, b: int, langue: str, icones: dict | None) -> str | None:
    """
    Texte d'un en-tête de rubrique : « α The Catch ⟦icône:p.k⟧ | Heritage ». None si le titre est illisible (la bande
    est alors lue comme du texte ordinaire).
    Clé + titre sont lus d'une seule ligne : le filet ne dit pas où commence le titre (il passe parfois au-dessus de
    la clé). La clé, ce sont les caractères de tête nettement plus hauts que ceux du titre (boîtes de caractères de
    Tesseract ; celles des mots étaient trop bruitées), relus à part comme une clé de tirage. Le pictogramme suit le
    titre : l'OCR le colle au mot (« CatchGE_ », « MinosGE~ »), le lit à part (« GE_ ») ou l'avale (« Catch » lu sur
    la largeur du mot ET du pictogramme) ; c'est donc l'encre qui suit la dernière lettre du titre, jusqu'à la barre.
    """
    y0, y1, barre = rub["y0"], rub["y1"], rub["barre"]
    # entre les deux filets : lus avec le texte, ils faisaient perdre des mots entiers à Tesseract (« Minotaurites »)
    ya, yb = y0 + 6, y1 - 6
    bande = image_lue.crop((a, ya, barre - 3, yb))
    encre = gris[ya:yb] < 150
    # reste d'un filet penché (longue course d'encre horizontale) : effacé, sinon il relie titre et pictogramme
    for r in range(len(encre)):
        if any(q - p >= LONGUEUR_MIN_RESTE_FILET for p, q in plages(encre[r, a:barre], 1)):
            encre[r] = False
    try:
        mots = _mots_tsv(bande, 7, langue)
        cat = " ".join(m["txt"] for m in _mots_tsv(image_lue.crop((barre + 3, ya, b, yb)), 7, langue))
    except ScanColonnesEchec:
        return None
    cat = re.sub(r"^[^A-Za-z]+|[^A-Za-z]+$", "", cat)
    car = _caracteres(bande, langue)
    if not car:
        return None
    h_med = st.median(c["h"] for c in car)
    n_cle = 0       # la clé : caractères de tête hauts (tiret compris entre deux chiffres : « 2–3 »)
    while n_cle < len(car) and (car[n_cle]["h"] > 1.3 * h_med
                                or (car[n_cle]["c"] in "-–—" and n_cle and n_cle + 1 < len(car)
                                    and car[n_cle + 1]["h"] > 1.3 * h_med)):
        n_cle += 1
    fin_cle = car[n_cle - 1]["x1"] if n_cle else None
    # le titre : les mots qui commencent après la clé
    corps = [m for m in mots if fin_cle is None or m["x0"] >= fin_cle - 1]
    # mots de queue sans lettre minuscule (« GE_ », « GE~ », « | ») : le pictogramme ou la barre, pas le titre
    while corps and not re.search(r"[a-z]", corps[-1]["txt"]):
        corps.pop()
    if not corps or not any(re.search(r"[a-z]{2}", m["txt"]) for m in corps):
        return None
    dernier = corps[-1]
    colle = re.match(r"^(.*[a-z’'])[A-Z]{1,3}[^A-Za-z0-9]{0,2}$", dernier["txt"])
    propre = colle.group(1) if colle else re.sub(r"[^A-Za-z’'\-]+$", "", dernier["txt"])
    titre = re.sub(r"^[‘’'\"“”]+", "", " ".join([m["txt"] for m in corps[:-1]] + [propre]).strip())

    def image_de(boite) -> str:
        """Partie recopiée en image (pictogramme, ou clé illisible) : un pictogramme situé."""
        if icones is None or not icones.get("page"):
            return MARQUEUR_ICONE
        x0, yh, x1, yl = boite
        icones["boites"].append([x0 - 1, ya + yh - 1, x1 + 1, ya + yl + 1])
        return f"⟦icône:{icones['page']}.{len(icones['boites'])}⟧"

    # clé : relue sur son encre ; illisible, elle est recopiée telle quelle plutôt que devinée
    cle = ""
    boite_cle = _boite_encre(encre, a, a + fin_cle + 1) if fin_cle else None
    if boite_cle:
        kx0, ky0, kx1, ky1 = boite_cle
        cle = _cle_rubrique(image_lue.crop((kx0 - 3, ya + ky0 - 3, kx1 + 3, ya + ky1 + 3)), langue) \
            or image_de(boite_cle)
    # pictogramme : l'encre qui suit la dernière lettre du titre (sa dernière occurrence dans les caractères lus)
    chaine = "".join(c["c"] for c in car)
    cible = propre.replace(" ", "")
    i = chaine.rfind(cible) if cible else -1
    colonnes = encre.any(axis=0)
    if i >= 0:
        # Boîte de la dernière lettre, bornée par la suivante (le « l » de « Bull » chevauche le pictogramme) et par
        # une largeur de lettre plausible (le « h » de « Catch » était lu sur 34 px, pictogramme compris).
        j = i + len(cible) - 1
        largeur = st.median(c["x1"] - c["x0"] for c in car)
        fin = min(car[j]["x1"], car[j]["x0"] + int(1.3 * largeur) + 1)
        if j + 1 < len(car):
            fin = min(fin, max(car[j]["x0"] + 1, car[j + 1]["x0"]))
        x = a + fin
        # le blanc entre la lettre et le pictogramme, s'il est tout près : c'est là que commence le pictogramme
        blancs = [c for c in range(x - 4, x + 5) if a <= c < barre - 3 and not colonnes[c]]
        if blancs:
            x = min(blancs, key=lambda c: abs(c - x)) + 1
    else:       # caractères lus autrement que les mots : fin estimée par la largeur moyenne d'une lettre
        surs = [m for m in corps if m["c"] >= 80 and len(m["txt"]) >= 2]
        largeur_lettre = (sum(m["x1"] - m["x0"] for m in surs) / sum(len(m["txt"]) for m in surs)) if surs \
            else (dernier["x1"] - dernier["x0"]) / max(1, len(dernier["txt"]))
        x = a + min(dernier["x1"], dernier["x0"] + int(round(len(propre) * largeur_lettre)))
        while x < barre - 3 and colonnes[x]:       # fin de la lettre entamée
            x += 1
    picto = ""
    boite = _boite_encre(encre, x, barre - 3)
    if boite and boite[2] - boite[0] >= 0.6 * h_med:     # plus étroit : une poussière, un point
        picto = image_de(boite)
    texte = " ".join(m for m in (cle, titre, picto) if m)
    return f"{texte} | {cat}" if cat else texte


def _bandes_retenues(gris_segment, a: int, b: int, y0: int, retirees: list | None) -> list[tuple[int, int]]:
    """bandes_titres d'un segment (coordonnées du segment), moins les titres que l'utilisateur a retirés."""
    return [(p, q) for p, q in bandes_titres(gris_segment) if not _retiree([a, y0 + p - 3, b, y0 + q + 3], retirees)]


def detections_texte(mise: dict, gris, retirees: list | None = None) -> list[dict]:
    """Titres candidats (orange) et encadrés (bleus) de la détection, en coordonnées de la page : ce que l'aperçu
    entoure, et ce que l'éditeur rend modifiable. `gris` : la page où les zones dessinées sont déjà blanchies.
    Un encadré est présenté comme une zone « texte » (lu à part, en paragraphes)."""
    sortie = []
    for moitie in mise["moities"]:
        for a, b in moitie["colonnes"]:
            for genre, y0, y1 in _segments_lus(gris, a, b, retirees):
                if genre == "encadre":
                    sortie.append({"type": "texte", "rect": [a, y0, b, y1]})
                    continue
                for p, q in _bandes_retenues(gris[y0:y1, a:b], a, b, y0, retirees):
                    sortie.append({"type": "titre", "rect": [a, max(y0 + p - 3, 0), b, y0 + q + 3]})
    return sortie


def analyser_mise_en_page(image, double_page: bool | None = None, reglage: dict | None = None) -> dict:
    """Géométrie seule (aucun OCR) : gouttière, colonnes par demi-page. Sert à l'aperçu
    et à la page elle-même. `double_page` : True/False impose le réglage ; None = auto
    (largeur/hauteur ≥ RATIO_DOUBLE_PAGE). L'auto est une heuristique : une page SIMPLE en
    paysage (ex. A4 à l'italienne) serait prise pour une double page — d'où le réglage
    explicite, mesuré en construisant le test.
    `reglage` : réglage manuel de CETTE page (voir normaliser_reglage), prioritaire sur la détection.
    Mode d'une demi-page : 'auto' (détection), 'colonnes' (bornes posées à la main), 'image' (recopiée
    telle quelle, rien n'est lu), 'ignorer' (ni lue ni recopiée)."""
    np = _numpy()
    gris = np.array(image.convert("L"))
    h, w = gris.shape
    reglage = reglage or {}
    double = (w / h >= RATIO_DOUBLE_PAGE) if double_page is None else double_page
    if double:
        gx_manuelle = reglage.get("gouttiere")
        gx = gx_manuelle if isinstance(gx_manuelle, int) and 0.2 * w <= gx_manuelle <= 0.8 * w \
            else detecter_gouttiere(gris)
        moities = [(0, gx), (gx, w)]
    else:
        gx, moities = None, [(0, w)]
    manuels = reglage.get("moities")
    if not isinstance(manuels, list) or len(manuels) != len(moities):
        manuels = [{}] * len(moities)       # réglage fait pour l'autre découpage (simple/double) : ignoré
    res = []
    for (x0, x1), manuel in zip(moities, manuels):
        mode = manuel.get("mode") if manuel.get("mode") in MODES_MOITIE else "auto"
        alertes: list[str] = []
        cols: list[tuple[int, int]] = []
        if mode == "colonnes":
            cols = [(max(a, x0), min(b, x1)) for a, b in manuel.get("colonnes") or []]
            cols = [(a, b) for a, b in cols if b - a >= LARGEUR_MIN_COLONNE]
            if not cols:
                mode = "auto"
        if mode == "auto":
            cols = detecter_colonnes(gris, x0, x1, journal=alertes)
        pleine_largeur = mode == "auto" and not cols
        if pleine_largeur:
            m = int((x1 - x0) * 0.05)
            cols = [(x0 + m, x1 - m)]
            if not alertes:
                alertes.append("aucune colonne détectée : lue en pleine largeur")
        res.append(dict(x0=x0, x1=x1, colonnes=cols, pleine_largeur=pleine_largeur, mode=mode, alertes=alertes))
    zones = []      # rognées à la page (un recadrage PIL hors de l'image ajouterait du noir)
    for z in reglage.get("zones") or []:
        x0, y0, x1, y1 = z["rect"]
        x0, x1, y0, y1 = max(x0, 0), min(x1, w), max(y0, 0), min(y1, h)
        if x1 - x0 >= COTE_MIN_ZONE and y1 - y0 >= COTE_MIN_ZONE:
            zones.append({"type": z["type"], "rect": [x0, y0, x1, y1]})
    return dict(gris=gris, double_page=double, gouttiere=gx, moities=res, h=h, w=w, zones=zones)


def traiter_page(image, langue: str = "eng", double_page: bool | None = None, reglage: dict | None = None,
                 numero: int | None = None) -> dict:
    """
    Une page → {'blocs': [(type, texte)], 'avertissements': [...]}.
    Types : 'titre', 'encadre', 'para'. Une demi-page en mode 'image' ou 'ignorer' n'a pas de colonne :
    rien n'y est lu. Avec `numero`, les pictogrammes sont situés (« ⟦icône:numero.k⟧ ») et leurs boîtes
    rendues dans 'icones' (k = rang dans cette liste, à partir de 1).
    """
    mise = analyser_mise_en_page(image, double_page, reglage)
    zones = mise["zones"]
    gris, image_lue = (_masquer_zones(mise["gris"], image, zones) if zones else (mise["gris"], image))
    gris, image_lue = _masquer_illustrations(gris, image_lue, image, mise, reglage)
    h = mise["h"]
    retirees = (reglage or {}).get("detections_retirees")
    blocs, avert = [], []      # blocs : (clé d'ordre de lecture, type, texte)
    icones = {"page": numero, "boites": []} if numero else None
    lus = []                   # (clé, genre, lignes, largeur) : convertis en blocs une fois la page entière lue
    for mi, moitie in enumerate(mise["moities"]):
        avert += moitie["alertes"]
        for ci, (a, b) in enumerate(moitie["colonnes"]):
            bandes = []     # en-têtes de rubrique lus : retirés du texte de la colonne (voir detecter_rubriques)
            for rub in detecter_rubriques(gris, a, b):
                texte = lire_rubrique(image_lue, gris, rub, a, b, langue, icones)
                if texte:
                    blocs.append(((mi, ci, rub["y0"]), "intertitre", texte))
                    bandes.append((rub["y0"], rub["y1"]))
            for genre, y0, y1 in _hors_bandes(_segments_lus(gris, a, b, retirees), bandes):
                if y1 - y0 < HAUTEUR_MIN_SEGMENT:
                    continue
                sous = (_decouper_titres(gris[y0:y1, a:b], image_lue.crop((a, y0, b, y1)), langue, (a, y0), retirees)
                        if genre == "texte" else [("encadre", 0, y1 - y0, "")])
                for sk, s0, s1, ttxt in sous:
                    if s1 - s0 < 8:
                        continue
                    cle = (mi, ci, y0 + s0)
                    if sk == "titre":
                        blocs.append((cle, "titre", ttxt))
                        continue
                    marge = 4 if sk == "encadre" else 0   # évite les coins arrondis du cadre
                    if s1 - s0 < 8:
                        continue
                    if sk == "encadre":
                        rangees = _rangees_aux_filets(gris, image_lue, a, b, y0 + s0, y0 + s1, h, langue)
                        if rangees:
                            lus += [((mi, ci, yr), "encadre", lignes, b - a) for yr, lignes in rangees]
                            continue
                    # verticalement, un encadré est lu un peu AU-DELÀ de ses bords détectés (voir DEBORD_ENCADRE)
                    haut = max(0, y0 + s0 - DEBORD_ENCADRE) if sk == "encadre" else y0 + s0
                    bas = min(h, y0 + s1 + DEBORD_ENCADRE) if sk == "encadre" else y0 + s1
                    lignes = (_lire_encadre(image_lue, a + marge, b - marge, haut, bas, langue) if sk == "encadre"
                              else _ancrer(ocr_lignes(image_lue.crop((a, haut, b, bas)), langue, y_decalage=haut), a))
                    if lignes:
                        lus.append((cle, sk, lignes, b - a))
    lus = _regrouper_tirages(lus, image_lue, langue)
    # Corps du texte de la PAGE : sert aux segments trop courts pour mesurer le leur. Masquer les illustrations a
    # isolé « HOW TO USE THIS BOOK? » dans un segment d'une ligne, qui ne savait plus qu'il était plus gros.
    medianes = [st.median(m["h"] for m in L["mots"]) for _, _, lignes, _ in lus for L in lignes if L["mots"]]
    corps_page = st.median(medianes) if len(medianes) >= 3 else None
    pieds: list = []
    textes_pieds: list = []
    for cle, sk, lignes, largeur in lus:
        if sk == "tirage":
            blocs.append((cle, "tirage", _texte_tirage(lignes, icones)))
            continue
        for k, t in lignes_vers_blocs(lignes, largeur, h, icones=icones, corps_defaut=corps_page, pieds=pieds,
                                      textes_pieds=textes_pieds):
            # lignes_vers_blocs renvoie des 'para' (et numéros, intertitres) ; dans un encadré, 'para' → 'encadre'
            blocs.append((cle, "encadre" if sk == "encadre" and k == "para" else k, t))
    for z in zones:
        blocs += [(_cle_zone(mise, z["rect"]), k, t) for k, t in _lire_zone(image, z, langue, h, avert, icones)]
    blocs.sort(key=lambda b: b[0])      # tri stable : sans zone, l'ordre est celui de la boucle
    # pieds en fin de page, dans l'ordre de leurs boîtes : la reconstruction apparie le k-ième pied traduit de la
    # page à la k-ième boîte (voir reconstruction.pieds_traduits)
    blocs += [(None, "pied", t) for t in textes_pieds]
    return {"blocs": [(k, t) for _, k, t in blocs], "avertissements": avert,
            "icones": icones["boites"] if icones else [], "pieds": pieds}


# ── Tableau de tirage ────────────────────────────────────────────────────────
# « α Comes a Savior / 1–2 Mazed Forest ☐ / … / Ω Till Death » (Cycle I section 3 p. 5, 19/11/2026) : une rangée
# par petit encadré, une clé (tirage de dé, α, Ω) séparée du libellé par un grand blanc, une case à cocher à droite.
# Lu comme du texte, chaque rangée devenait un encadré séparé, α « a », Ω « Q », les cases des lettres (« 8 », « S »,
# « ea »), et « 3-4 » (lu « go ») faisait écarter sa rangée. Regroupées, les rangées forment UN bloc « tirage » :
# Markdown « | clé | libellé | ☐ | », dont la traduction ne touche que le libellé (translator._RE_PROTEGE).
HAUTEUR_MAX_RANGEE = 60          # px : un encadré plus haut n'est pas une rangée d'une ligne
RANGEES_MIN_TIRAGE = 3
ECART_CELLULE = 2.5              # × hauteur médiane des mots : blanc entre deux cellules
CASE_A_COCHER = "☐"
_RE_CLE_TIRAGE = re.compile(r"^\d{1,2}(?:[-–]\d{1,2})?$")
CLES_LETTRES = {"a": "α", "α": "α", "@": "α", "Q": "Ω", "O": "Ω", "Ω": "Ω", "0": "Ω"}


def _cellules(L: dict) -> list[list[dict]]:
    """Mots d'une ligne groupés en cellules (blanc de plus de ECART_CELLULE hauteurs de lettre entre deux mots)."""
    mots = sorted(L["mots"], key=lambda m: m["l"])
    # hauteur d'une lettre du libellé : celle de ses vrais mots (3 lettres et plus), sinon le quartile bas, la clé et
    # la case étant plus hautes que le texte. Le quartile seul tombait sur la clé quand elle est lue en deux
    # morceaux (« j= 8 Beachhead ») : le blanc avant le libellé ne comptait plus.
    mots_libelle = [m["h"] for m in mots if len(re.sub(r"[^A-Za-z]", "", m["txt"])) >= 3]
    h = (min(mots_libelle) if mots_libelle else sorted(m["h"] for m in mots)[len(mots) // 4]) or 1
    cellules = [[mots[0]]]
    for a, b in zip(mots, mots[1:]):
        if b["l"] - (a["l"] + a["w"]) > ECART_CELLULE * h:
            cellules.append([])
        cellules[-1].append(b)
    return cellules


def _cle_lue(mot: dict, image, langue: str) -> str | None:
    """Clé d'une rangée : « 1-2 » → « 1–2 », « a » → α, « Q » → Ω ; illisible (« go »), relue en chiffres seuls."""
    t = mot["txt"].strip(".,;:")
    if _RE_CLE_TIRAGE.match(t):
        return t.replace("-", "–")
    if t in CLES_LETTRES:
        return CLES_LETTRES[t]
    if len(t) > 3 or "boite" not in mot:
        return None
    x0, y0, x1, y1 = mot["boite"]
    try:
        relu = _tesseract(image.crop((max(0, x0 - 3), max(0, y0 - 3), x1 + 3, y1 + 3)), 7, langue,
                          options=["-c", "tessedit_char_whitelist=0123456789-"]).strip()
    except ScanColonnesEchec:
        return None
    return relu.replace("-", "–") if _RE_CLE_TIRAGE.match(relu) else None


def _rangee(L: dict, image, langue: str) -> dict | None:
    """Ligne → {cle, mots du libellé, case} si c'est une rangée de tirage, sinon None.
    Une poussière lue comme un mot (« _ » entre « 9-10 » et son libellé) est ignorée ; une clé lue en deux morceaux
    (« j= 8 » pour « 7–8 ») est relue d'un bloc (voir _cle_lue)."""
    mots = [m for m in L["mots"] if re.sub(r"[^A-Za-z0-9α-ωΑ-Ω@☐]", "", m["txt"])]
    if not mots:
        return None
    cellules = _cellules(dict(L, mots=mots))
    if not 2 <= len(cellules) <= 3 or len(cellules[0]) > 2:
        return None
    tete = cellules[0]
    if len(tete) == 2:
        if not all("boite" in m for m in tete):
            return None
        bs = [m["boite"] for m in tete]
        tete = [dict(tete[0], txt="".join(m["txt"] for m in tete),
                     boite=[min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)])]
    cle = _cle_lue(tete[0], image, langue)
    if cle is None:
        return None
    libelle, case = cellules[1], False
    if len(cellules) == 3:
        if len(cellules[2]) > 2 or any(len(m["txt"]) > 2 for m in cellules[2][1:]):
            return None     # une case lue en deux bouts (« E ] ») reste une case ; trois mots, non
        case = True     # seule à droite, après un grand blanc : la case (lue « 8 », « S », « ea », « @ »)
    elif len(libelle) > 1:
        dernier = libelle[-1]
        if dernier["h"] > 1.6 * min(m["h"] for m in libelle[:-1]) and len(dernier["txt"]) <= 2:
            libelle, case = libelle[:-1], True
    return dict(cle=cle, mots=libelle, case=case)


def _regrouper_tirages(lus: list, image, langue: str) -> list:
    """Suites d'au moins RANGEES_MIN_TIRAGE rangées de tirage, dans la même colonne → une entrée « tirage »
    (lignes = rangées). Le reste est rendu tel quel. Un encadré peut porter une rangée (une boîte par rangée) ou
    plusieurs (tableau d'un seul fond teinté, rangées séparées par des filets : « The Catch », Cycle I chap. 4) ;
    il n'en fait partie que si TOUTES ses lignes sont des rangées."""
    sortie, i = [], 0
    while i < len(lus):
        j, rangees = i, []
        while j < len(lus):
            cle, sk, lignes, _ = lus[j]
            if sk != "encadre" or (rangees and cle[:2] != lus[i][0][:2]):
                break
            rs = [_rangee(L, image, langue) for L in lignes]
            if not rs or any(r is None for r in rs):
                break
            rangees += rs
            j += 1
        if len(rangees) >= RANGEES_MIN_TIRAGE:
            sortie.append((lus[i][0], "tirage", rangees, lus[i][3]))
            i = j
        else:
            sortie.append(lus[i])
            i += 1
    return sortie


def _texte_tirage(rangees: list[dict], icones: dict | None) -> str:
    lignes = []
    for r in rangees:
        libelle = texte_ligne(dict(mots=r["mots"], zone=False), icones)
        lignes.append(f"| {r['cle']} | {libelle} |" + (f" {CASE_A_COCHER} |" if r["case"] else ""))
    return "\n".join(lignes)


def _masquer_zones(gris, image, zones: list[dict]):
    """Copies de la page où chaque zone dessinée à la main est passée à la couleur du PAPIER : les colonnes ne la
    lisent plus (c'est la zone elle-même qui est lue, ou recopiée, ou ignorée). Pas en blanc : une zone blanche
    couvrant plus du quart d'une colonne était prise pour un encadré, dont le bord coupait la ligne voisine
    (« 4+ tokens: Your Titan dies. », à côté du jeton Désespoir, Cycle I p. 2 — 17/11/2026)."""
    from PIL import ImageDraw
    np = _numpy()
    papier = int(np.percentile(gris, 85))
    gris = gris.copy()
    image = image.copy()
    d = ImageDraw.Draw(image)
    for z in zones:
        x0, y0, x1, y1 = z["rect"]
        gris[y0:y1, x0:x1] = papier
        d.rectangle([x0, y0, x1 - 1, y1 - 1], fill=(papier,) * 3 if image.mode == "RGB" else papier)
    return gris, image


def _masquer_illustrations(gris, image_lue, image, mise: dict, reglage: dict | None):
    """
    Les illustrations détectées (celles que la reconstruction recopie) sont passées à la couleur du PAPIER avant
    l'OCR : leur texte imprimé est déjà dans l'image recopiée. Lu, il revenait traduit et hors de propos (« WHAT IS
    THIS BOOK: » posé sur le navire de la p. 2 → « QU'EST-CE QUE CETTE IMAGE: »), et le bruit d'une figure
    abaissait la confiance des lignes voisines jusqu'à les faire écarter (« The keyword “Labyrinth X” instructs… »,
    17/11/2026). Couleur du papier et non blanc : un blanc pur serait pris pour un encadré (decouper_segments).
    """
    from app.services.reconstruction import illustrations_page   # import local : reconstruction importe ce module
    np = _numpy()
    zones_main = {tuple(z["rect"]) for z in mise["zones"]}
    rects = [r for r in illustrations_page(image, mise, reglage) if tuple(r) not in zones_main]
    if not rects:
        return gris, image_lue
    papier = int(np.percentile(gris, 85))
    gris = gris.copy()
    image_lue = image_lue.copy()
    from PIL import ImageDraw
    d = ImageDraw.Draw(image_lue)
    for x0, y0, x1, y1 in rects:
        gris[y0:y1, x0:x1] = papier
        d.rectangle([x0, y0, x1 - 1, y1 - 1], fill=(papier,) * 3 if image_lue.mode == "RGB" else papier)
    return gris, image_lue


def _cle_zone(mise: dict, rect) -> tuple[int, int, int]:
    """Place d'une zone dans l'ordre de lecture : sa demi-page (centre), la première colonne qu'elle recouvre (ou
    la première à sa droite), son haut. Une zone à cheval sur deux colonnes (un tableau) est lue avec la première,
    à sa hauteur."""
    x0, y0, x1, _ = rect
    cx = (x0 + x1) / 2
    mi = next((i for i, m in enumerate(mise["moities"]) if m["x0"] <= cx < m["x1"]), len(mise["moities"]) - 1)
    cols = mise["moities"][mi]["colonnes"]
    ci = next((i for i, (a, b) in enumerate(cols) if b > x0 and a < x1), None)
    if ci is None:
        ci = next((i for i, (a, _) in enumerate(cols) if a >= cx), len(cols))
    return (mi, ci, y0)


def _lire_zone(image, zone: dict, langue: str, hauteur_page: int, avert: list[str],
               icones: dict | None = None) -> list[tuple[str, str]]:
    """Blocs d'une zone dessinée à la main (voir TYPES_ZONE). Une zone à lire où l'OCR ne trouve rien est signalée."""
    if zone["type"] in ("illustration", "ignorer"):
        return []
    x0, y0, x1, y1 = zone["rect"]
    lignes = _ancrer(ocr_lignes(image.crop((x0, y0, x1, y1)), langue, y_decalage=y0, zone=True), x0)
    # Vérification à blanc (sans `icones`) : chaque pictogramme n'est rangé qu'une fois, par le rendu retenu.
    if not any(texte_ligne(L) for L in lignes):
        avert.append(f"zone « {zone['type']} » ({x0}, {y0}) : aucun texte lu")
        return []
    if zone["type"] in ("titre", "conserver"):
        texte = " ".join(t for t in (texte_ligne(L, icones) for L in lignes) if t).strip()
        return [("titre" if zone["type"] == "titre" else "conserve", texte)]
    if _ressemble_a_un_tableau(lignes):     # une rangée par paragraphe : fusionnées, les cellules se mélangent
        return [("para", t) for t in (texte_ligne(L, icones) for L in lignes) if t]
    # Repli : une zone où l'OCR a lu du texte n'est jamais rendue vide (elle est masquée pour les colonnes).
    return (lignes_vers_blocs(lignes, x1 - x0, hauteur_page, filtrer=False, icones=icones)
            or [("para", " ".join(t for t in (texte_ligne(L, icones) for L in lignes) if t).strip())])


def _ressemble_a_un_tableau(lignes: list[dict]) -> bool:
    """Au moins la moitié des lignes ont un grand blanc entre deux mots (plus de 2,5 hauteurs de lettre) : des
    cellules, pas de la prose."""
    def rangee(L) -> bool:
        mots = sorted(L["mots"], key=lambda m: m["l"])
        h = sorted(m["h"] for m in mots)[len(mots) // 2] or 1
        return any(b["l"] - (a["l"] + a["w"]) > 2.5 * h for a, b in zip(mots, mots[1:]))
    return len(lignes) >= 2 and sum(rangee(L) for L in lignes) * 2 >= len(lignes)


def geometrie_page(image, double_page: bool | None = None, reglage: dict | None = None) -> dict:
    """Ce que montre l'aperçu, en données : sert au dessin du PNG ET à l'éditeur de régions du navigateur
    (lignes déplaçables). Coordonnées en pixels du rendu à DPI_RENDU."""
    from app.services.reconstruction import illustrations_page   # import local : reconstruction importe ce module
    mise = analyser_mise_en_page(image, double_page, reglage)
    gris = _masquer_zones(mise["gris"], image, mise["zones"])[0] if mise["zones"] else mise["gris"]
    return {
        "mise": mise,
        "illustrations": illustrations_page(image, mise, reglage),
        "detections": detections_texte(mise, gris, (reglage or {}).get("detections_retirees")),
    }


def geometrie_publique(geo: dict, reglage: dict | None) -> dict:
    """La géométrie sans le tableau de pixels, sérialisable en JSON. `illustrations` : celles de la DÉTECTION
    (et l'encre d'une demi-page « image ») ; les zones dessinées à la main sont dans `zones`."""
    mise = geo["mise"]
    zones = mise["zones"]
    manuelles = [z["rect"] for z in zones if z["type"] == "illustration"]
    return {
        "largeur": mise["w"], "hauteur": mise["h"], "double_page": mise["double_page"],
        "gouttiere": mise["gouttiere"],
        "moities": [{k: m[k] for k in ("x0", "x1", "mode", "pleine_largeur", "alertes")}
                    | {"colonnes": [list(c) for c in m["colonnes"]]} for m in mise["moities"]],
        "illustrations": [list(r) for r in geo["illustrations"] if list(r) not in manuelles],
        "detections": geo.get("detections", []),
        "zones": zones,
        "reglage": reglage,
    }


COULEURS_ZONES = {"illustration": (170, 0, 200), "titre": (240, 140, 0), "texte": (0, 120, 200),
                  "conserver": (0, 150, 140), "ignorer": (110, 110, 110)}


def apercu_page(image, double_page: bool | None = None, reglage: dict | None = None, edition: bool = False) -> bytes:
    """PNG de la page avec les régions détectées (gouttière rouge, colonnes vertes,
    encadrés bleus, titres orange, illustrations violettes) — c'est le moyen de repérer un
    mauvais découpage AVANT de lancer un long traitement. Géométrie seule, aucun OCR.
    Le violet vient de la reconstruction (reconstruction.illustrations_page) : ces zones ne
    sont pas traduites mais recopiées telles quelles dans le PDF et le HTML recréés.
    Une demi-page ignorée est voilée de gris ; les zones dessinées à la main sont pleines, de la couleur de leur type.
    `edition` : l'éditeur du Laboratoire dessine lui-même illustrations, titres et encadrés détectés et zones
    (déplaçables) : ils sont omis."""
    from PIL import Image, ImageDraw

    geo = geometrie_page(image, double_page, reglage)
    mise = geo["mise"]
    zones = mise["zones"]
    manuelles = [z["rect"] for z in zones if z["type"] == "illustration"]
    illustrations = [] if edition else [r for r in geo["illustrations"] if list(r) not in manuelles]
    img = image.convert("RGB").copy()
    for moitie in mise["moities"]:
        if moitie["mode"] == "ignorer":
            zone = img.crop((moitie["x0"], 0, moitie["x1"], mise["h"]))
            img.paste(Image.blend(zone, Image.new("RGB", zone.size, (128, 128, 128)), 0.6), (moitie["x0"], 0))
    if not edition:
        for z in zones:
            x0, y0, x1, y1 = z["rect"]
            zone = img.crop((x0, y0, x1, y1))
            img.paste(Image.blend(zone, Image.new("RGB", zone.size, COULEURS_ZONES[z["type"]]), 0.25), (x0, y0))
    d = ImageDraw.Draw(img)
    if not edition:
        for z in zones:
            d.rectangle(z["rect"], outline=COULEURS_ZONES[z["type"]], width=5)
    if mise["gouttiere"] is not None:
        d.line([(mise["gouttiere"], 0), (mise["gouttiere"], mise["h"])], fill=(220, 0, 0), width=3)
    for moitie in mise["moities"]:
        for a, b in moitie["colonnes"]:
            d.rectangle([a, 0, b, mise["h"] - 1], outline=(0, 160, 0), width=2)
    for det in ([] if edition else geo["detections"]):
        x0, y0, x1, y1 = det["rect"]
        if det["type"] == "texte":
            d.rectangle([x0 + 2, y0, x1 - 2, y1], outline=(0, 90, 220), width=3)
        else:
            d.rectangle(det["rect"], outline=(240, 140, 0), width=2)
    for x0, y0, x1, y1 in illustrations:
        d.rectangle([x0 + 4, y0 + 4, x1 - 4, y1 - 4], outline=(170, 0, 200), width=5)
    tampon = io.BytesIO()
    img.save(tampon, format="PNG")
    return tampon.getvalue()


# ── Document : rendu PDF, travail par pages, reprise ─────────────────────────

def _ouvrir_pdf(chemin_pdf: str):
    import pymupdf
    try:
        return pymupdf.open(chemin_pdf)
    except Exception as e:
        raise ScanColonnesEchec(f"PDF illisible : {e}")


def rendre_page(doc, numero: int):
    """Page (1-indexée) → image PIL RGB à DPI_RENDU, redressée (voir redresser). Le scan porte une image par page à
    ~200 ppi : le rendu à 200 dpi la reprend sans rééchantillonnage. Scan, aperçu, géométrie et fond de la mise en
    page passent tous par ici : ils voient la même image redressée."""
    return rendre_page_mesuree(doc, numero)[0]


def rendre_page_mesuree(doc, numero: int):
    """(image, angles) : comme rendre_page, avec l'angle de redressement de chaque demi-page (0.0 = non tournée)."""
    from PIL import Image
    pix = doc[numero - 1].get_pixmap(dpi=DPI_RENDU, colorspace="rgb", alpha=False)
    return redresser_et_mesurer(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))


def _masque_lettres(gris):
    """Encre des seules composantes de la taille d'une lettre : une illustration ne pèse pas sur l'angle."""
    import cv2
    np = _numpy()
    binaire = cv2.adaptiveThreshold(gris, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 25, 15)
    _, etiquettes, stats, _ = cv2.connectedComponentsWithStats(binaire, connectivity=8)
    h, w, aire = stats[:, cv2.CC_STAT_HEIGHT], stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_AREA]
    lettre = (h >= 4) & (h <= 30) & (w <= 40) & (aire >= 6)
    lettre[0] = False       # le fond
    return lettre[etiquettes].astype(np.uint8) * 255


def estimer_inclinaison(gris) -> float:
    """
    Angle (degrés, sens de PIL.rotate) qui remet les lignes de texte à l'horizontale, ou 0.0 si la page est droite
    ou l'angle incertain. Méthode du profil : tournées du bon angle, les lignes donnent un profil horizontal le plus
    contrasté (variance maximale). Recherche grossière au quart de degré puis fine au vingtième.
    Sans redressement, une page photographiée de biais n'a aucune colonne verticale : elle était lue en pleine
    largeur, chaque ligne OCR traversant deux ou trois colonnes (Cycle I, section 2, p. 8 — 18/11/2026).
    """
    from PIL import Image
    np = _numpy()
    masque = _masque_lettres(np.ascontiguousarray(gris))
    if masque.mean() < 0.5:     # presque pas de lettres : rien de fiable à mesurer
        return 0.0
    image = Image.fromarray(masque)

    def nettete(angle: float) -> float:
        return float(np.var(np.asarray(image.rotate(angle, resample=Image.BILINEAR), dtype=float).sum(axis=1)))

    grossier = np.arange(-INCLINAISON_MAX, INCLINAISON_MAX + 0.01, 0.25)
    meilleur = float(grossier[int(np.argmax([nettete(a) for a in grossier]))])
    fin = np.arange(meilleur - 0.25, meilleur + 0.26, 0.05)
    scores = [nettete(a) for a in fin]
    angle = round(float(fin[int(np.argmax(scores))]), 2)
    if abs(angle) < INCLINAISON_MIN or max(scores) < GAIN_MIN_INCLINAISON * (nettete(0.0) or 1.0):
        return 0.0
    return angle


def _cisailler(image, k: float, fond=0):
    """Décale chaque ligne de k × (y − milieu) px vers la gauche : une gouttière x = a + k·y devient verticale."""
    from PIL import Image
    w, h = image.size
    return image.transform((w, h), Image.AFFINE, (1, k, -k * h / 2, 0, 1, 0), resample=Image.BICUBIC, fillcolor=fond)


def estimer_cisaillement(gris) -> float:
    """
    Cisaillement (dx/dy) qui remet les colonnes à la verticale, ou 0.0. Même méthode que estimer_inclinaison sur le
    profil VERTICAL des lettres : les gouttières sont les plus nettes quand elles sont droites. Une rotation ne
    suffit pas : la page photographiée en biais garde ses lignes horizontales (Cycle I section 3, p. 10).
    """
    from PIL import Image
    np = _numpy()
    masque = _masque_lettres(np.ascontiguousarray(gris))
    if masque.mean() < 0.5:
        return 0.0
    image = Image.fromarray(masque)

    def nettete(k: float) -> float:
        return float(np.var(np.asarray(_cisailler(image, k), dtype=float).sum(axis=0)))

    grossier = np.arange(-CISAILLEMENT_MAX, CISAILLEMENT_MAX + 1e-9, 0.002)
    meilleur = float(grossier[int(np.argmax([nettete(k) for k in grossier]))])
    fin = np.arange(meilleur - 0.002, meilleur + 0.0021, 0.0005)
    scores = [nettete(k) for k in fin]
    k = round(float(fin[int(np.argmax(scores))]), 4)
    if abs(k) < CISAILLEMENT_MIN or max(scores) < GAIN_MIN_CISAILLEMENT * (nettete(0.0) or 1.0):
        return 0.0
    return k


def redresser(image, dpi: int = DPI_RENDU):
    """Image redressée seule (voir redresser_et_mesurer)."""
    return redresser_et_mesurer(image, dpi)[0]


def redresser_et_mesurer(image, dpi: int = DPI_RENDU, mesures: dict | None = None):
    """
    Chaque demi-page (une double page photographiée a deux inclinaisons) tournée de son propre angle, les coins
    découverts remplis couleur papier. Renvoie (image, angles) : un angle par demi-page, 0.0 si elle n'est pas
    tournée. Une page droite est rendue telle quelle (même objet).
    Les seuils de la mesure (taille d'une lettre, gouttière) sont réglés pour DPI_RENDU : une image rendue à un
    autre dpi (extraction OCR classique, 300 dpi) est mesurée sur une copie ramenée à DPI_RENDU, puis tournée en
    pleine résolution. `mesures`, s'il est donné, reçoit les demi-pages, leurs angles et leurs cisaillements
    (pour replacer des coordonnées sur l'image redressée).
    """
    from PIL import Image
    np = _numpy()
    w, h = image.size
    echelle = DPI_RENDU / dpi
    mesure = image if dpi == DPI_RENDU else image.resize((max(1, round(w * echelle)), max(1, round(h * echelle))),
                                                         Image.BILINEAR)
    gris = np.array(mesure.convert("L"))
    hm, wm = gris.shape
    if wm / hm >= RATIO_DOUBLE_PAGE:
        gx = detecter_gouttiere(gris)
        moities_mesure = [(0, gx), (gx, wm)]
        gx_plein = round(gx / echelle)
        moities = [(0, gx_plein), (gx_plein, w)]
    else:
        moities_mesure = [(0, wm)]
        moities = [(0, w)]
    angles = [estimer_inclinaison(gris[:, x0:x1]) for x0, x1 in moities_mesure]
    gris_plein = np.array(image.convert("L")) if mesure is not image else gris
    sortie = image
    if any(angles):
        sortie = image.copy()
        for (x0, x1), angle in zip(moities, angles):
            if angle:
                papier = int(np.percentile(gris_plein[:, x0:x1], 85))
                moitie = image.crop((x0, 0, x1, h)).rotate(angle, resample=Image.BICUBIC, fillcolor=(papier,) * 3)
                sortie.paste(moitie, (x0, 0))
        gris = np.array((sortie if dpi == DPI_RENDU else sortie.resize((wm, hm), Image.BILINEAR)).convert("L"))
    # Puis le cisaillement, mesuré sur la demi-page déjà tournée (k est sans unité : valable à tout dpi).
    cisaillements = [estimer_cisaillement(gris[:, x0:x1]) for x0, x1 in moities_mesure]
    if any(cisaillements):
        sortie = sortie.copy() if sortie is image else sortie
        for (x0, x1), k in zip(moities, cisaillements):
            if k:
                papier = int(np.percentile(gris_plein[:, x0:x1], 85))
                sortie.paste(_cisailler(sortie.crop((x0, 0, x1, h)), k, (papier,) * 3), (x0, 0))
    if mesures is not None:
        mesures.update(moities=moities, angles=angles, cisaillements=cisaillements)
    return sortie, angles


def nombre_de_pages(chemin_pdf: str) -> int:
    doc = _ouvrir_pdf(chemin_pdf)
    try:
        return doc.page_count
    finally:
        doc.close()


def _image_de_page(chemin_pdf: str, page: int):
    doc = _ouvrir_pdf(chemin_pdf)
    try:
        if not 1 <= page <= doc.page_count:
            raise ScanColonnesEchec(f"Page {page} hors du document ({doc.page_count} pages).")
        return rendre_page(doc, page)
    finally:
        doc.close()


def apercu_pdf(chemin_pdf: str, page: int, double_page: bool | None = None, edition: bool = False) -> bytes:
    return apercu_page(_image_de_page(chemin_pdf, page), double_page, reglage_page(chemin_pdf, page), edition)


def geometrie_pdf(chemin_pdf: str, page: int, double_page: bool | None = None) -> dict:
    reglage = reglage_page(chemin_pdf, page)
    return geometrie_publique(geometrie_page(_image_de_page(chemin_pdf, page), double_page, reglage), reglage)


def chemins_sortie(chemin_pdf: str) -> dict:
    base, _ = os.path.splitext(chemin_pdf)
    return {
        "markdown": f"{base}_scan_colonnes.md",
        "pages": f"{base}_scan_colonnes_pages",
        "etat": f"{base}_scan_colonnes.state.json",
        # Réglages faits à la main dans l'aperçu : un travail de l'utilisateur, jamais effacé par `reinitialiser`.
        "reglages": f"{base}_scan_colonnes_regions.json",
    }


# ── Réglages manuels par page (aperçu des régions) ───────────────────────────

_VERROU_REGLAGES = threading.Lock()


def _entier(v) -> int | None:
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 100_000 else None


def normaliser_reglage(brut) -> dict | None:
    """
    Réglage d'une page tel qu'il est enregistré, ou None s'il n'y a rien à retenir (tout en automatique) :
      {"gouttiere": int | absent,
       "moities": [{"mode": "auto"|"colonnes"|"image"|"ignorer", "colonnes": [[x0, x1], ...]}, ...],
       "illustrations_retirees": [[x0, y0, x1, y1], ...],
       "detections_retirees": [[x0, y0, x1, y1], ...],   # titres et encadrés détectés : lus comme texte courant
       "zones": [{"type": TYPES_ZONE, "rect": [x0, y0, x1, y1]}, ...]}   # dessinées à la main, dans l'ordre
    Les bornes sont validées contre la page au moment de l'appliquer, pas ici (une zone hors page est rognée).
    """
    if not isinstance(brut, dict):
        return None
    sortie: dict = {}
    if (gx := _entier(brut.get("gouttiere"))) is not None:
        sortie["gouttiere"] = gx
    moities = []
    for m in (brut.get("moities") or [])[:2] if isinstance(brut.get("moities"), list) else []:
        m = m if isinstance(m, dict) else {}
        mode = m.get("mode") if m.get("mode") in MODES_MOITIE else "auto"
        entree: dict = {"mode": mode}
        if mode == "colonnes":
            cols = []
            for c in (m.get("colonnes") or [])[:6]:
                if isinstance(c, (list, tuple)) and len(c) == 2:
                    a, b = _entier(c[0]), _entier(c[1])
                    if a is not None and b is not None and b - a >= LARGEUR_MIN_COLONNE:
                        cols.append([a, b])
            if not cols:
                entree = {"mode": "auto"}
            else:
                entree["colonnes"] = sorted(cols)
        moities.append(entree)
    if any(m["mode"] != "auto" for m in moities):
        sortie["moities"] = moities
    for cle in ("illustrations_retirees", "detections_retirees"):
        retirees = []
        for r in (brut.get(cle) or [])[:50] if isinstance(brut.get(cle), list) else []:
            if isinstance(r, (list, tuple)) and len(r) == 4 and all(_entier(v) is not None for v in r):
                retirees.append([int(v) for v in r])
        if retirees:
            sortie[cle] = retirees
    zones = []
    for z in (brut.get("zones") or [])[:NB_MAX_ZONES] if isinstance(brut.get("zones"), list) else []:
        if not isinstance(z, dict) or z.get("type") not in TYPES_ZONE:
            continue
        r = z.get("rect")
        if not (isinstance(r, (list, tuple)) and len(r) == 4 and all(_entier(v) is not None for v in r)):
            continue
        x0, y0, x1, y1 = (int(v) for v in r)
        x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        if x1 - x0 >= COTE_MIN_ZONE and y1 - y0 >= COTE_MIN_ZONE:
            zones.append({"type": z["type"], "rect": [x0, y0, x1, y1]})
    if zones:
        sortie["zones"] = zones
    return sortie or None


def lire_reglages(chemin_pdf: str) -> dict:
    donnees = lire_json_tolerant(chemins_sortie(chemin_pdf)["reglages"])
    pages = donnees.get("pages") if isinstance(donnees, dict) else None
    return pages if isinstance(pages, dict) else {}


def reglage_page(chemin_pdf: str, numero: int) -> dict | None:
    return normaliser_reglage(lire_reglages(chemin_pdf).get(str(numero)))


def enregistrer_reglage_page(chemin_pdf: str, numero: int, brut) -> dict | None:
    """Enregistre (ou efface, si `brut` ne retient rien) le réglage manuel d'une page. Refusé pendant un
    nettoyage : les pages pas encore traitées liraient un réglage que l'utilisateur n'a pas fini de poser."""
    etat = lire_etat(chemin_pdf)
    if etat and etat.get("statut") in ("en_attente", "en_cours"):
        raise ScanColonnesEchec("Un nettoyage est en cours pour ce PDF : arrêtez-le avant de modifier les régions.")
    reglage = normaliser_reglage(brut)
    with _VERROU_REGLAGES:
        pages = lire_reglages(chemin_pdf)
        if reglage is None:
            pages.pop(str(numero), None)
        else:
            pages[str(numero)] = reglage
        ecrire_json_atomique(chemins_sortie(chemin_pdf)["reglages"], {"version": 1, "pages": pages})
    return reglage


def reinitialiser(chemin_pdf: str) -> list[str]:
    """
    Efface les résultats du nettoyage de CE PDF (pages en cache, Markdown produit, état) pour repartir de
    zéro : sans cela, relancer reprend les pages déjà traitées. Le PDF d'origine n'est jamais touché ; seuls
    les trois chemins dérivés de `chemins_sortie` sont supprimés. Refuse si un nettoyage est en cours, ou si
    une traduction du registre a ce Markdown pour source : la reprendre, y ajouter des chapitres ou refaire
    sa mise en page deviendrait impossible. Retourne la liste des éléments réellement supprimés.
    """
    from app.services.bibliotheque import lister_documents

    etat = lire_etat(chemin_pdf)
    if etat and etat.get("statut") in ("en_attente", "en_cours"):
        raise ScanColonnesEchec("Un nettoyage est en cours pour ce PDF : arrêtez-le d'abord.")
    sorties = chemins_sortie(chemin_pdf)
    if any(d.get("chemin_source") == sorties["markdown"] for d in lister_documents()):
        raise ScanColonnesEchec("Une traduction de « Vos traductions » vient de ce fichier nettoyé : l'effacer "
                                "empêcherait de la reprendre. Retirez-la d'abord de la liste.")
    supprimes = []
    for cle in ("markdown", "etat"):
        if os.path.isfile(sorties[cle]):
            os.remove(sorties[cle])
            supprimes.append(sorties[cle])
    if os.path.isdir(sorties["pages"]):
        shutil.rmtree(sorties["pages"])
        supprimes.append(sorties["pages"])
    return supprimes


def _chemin_page(dossier: str, numero: int) -> str:
    return os.path.join(dossier, f"page-{numero:04d}.json")


@functools.lru_cache(maxsize=32)
def _hacher(chemin: str, taille: int, modifie_ns: int) -> str:
    """`taille` et `modifie_ns` ne servent qu'à la clé du cache : un fichier changé est haché de nouveau."""
    condense = hashlib.sha256()
    with open(chemin, "rb") as f:
        while morceau := f.read(1 << 20):
            condense.update(morceau)
    return condense.hexdigest()


def _empreinte_pdf(chemin_pdf: str) -> str | None:
    try:
        infos = os.stat(chemin_pdf)
        return _hacher(chemin_pdf, infos.st_size, infos.st_mtime_ns)
    except OSError:
        return None


def _page_du_meme_pdf(page: dict, chemin_page: str, chemin_pdf: str, source: str | None) -> bool:
    """Une page faite avant que l'empreinte soit notée n'est reprise que si le PDF n'a pas changé depuis."""
    if "source" in page:
        return page["source"] == source
    try:
        return os.path.getmtime(chemin_pdf) <= os.path.getmtime(chemin_page)
    except OSError:
        return True


def lire_etat(chemin_pdf: str) -> dict | None:
    """
    État du nettoyage de ce PDF. Un état « actif » dont le job n'existe plus dans ce process vient d'un arrêt du
    backend : il devient `annule`, donc reprenable, sinon Arrêter et Recommencer restent bloqués pour toujours.
    C'est fait à la lecture et non dans `recuperation.recuperer_tout` : un PDF nettoyé mais pas encore traduit
    n'est pas au registre, le balayage du démarrage ne le trouverait pas.
    """
    chemin_etat = chemins_sortie(chemin_pdf)["etat"]
    etat = lire_json_tolerant(chemin_etat)
    if not isinstance(etat, dict):
        return None
    if etat.get("statut") in ("en_attente", "en_cours") and not job_actif(etat.get("job_id")):
        etat["statut"] = "annule"
        ecrire_json_atomique(chemin_etat, etat)
    return etat


def _sauvegarder_etat(etat: dict) -> None:
    ecrire_json_atomique(etat["chemin_etat"], etat)


def reglages_du_markdown(etat: dict | None) -> dict | None:
    """
    Plage et `double_page` du scan qui a ÉCRIT le Markdown nettoyé, à ne pas confondre avec ceux du dernier scan
    LANCÉ : l'état est écrasé dès le lancement, le Markdown seulement à la fin, et jamais si le scan est arrêté.
    Un état écrit avant ce champ n'est fiable que s'il est `termine`. None : inconnu.
    """
    if not isinstance(etat, dict):
        return None
    if isinstance(etat.get("markdown_ecrit"), dict):
        return etat["markdown_ecrit"]
    if etat.get("statut") == "termine":
        return {"page_debut": etat.get("page_debut"), "page_fin": etat.get("page_fin"),
                "double_page": etat.get("double_page")}
    return None


def assembler_markdown(dossier_pages: str, pages: list[int]) -> tuple[str, list[str]]:
    """
    Concatène les pages DANS L'ORDRE, puis répare titres et numérotation sur
    l'ensemble (la séquence traverse les pages). Retourne (markdown, journal).
    """
    blocs: list[tuple[str, str]] = []
    for n in pages:
        donnees = lire_json_tolerant(_chemin_page(dossier_pages, n))
        if isinstance(donnees, dict):
            blocs += [tuple(b) for b in donnees.get("blocs", [])]
    journal: list[str] = []
    blocs = reparer_titres(blocs, journal)
    blocs = reparer_entrees(blocs, journal)
    return blocs_vers_markdown(blocs), journal


def _traiter_et_ecrire_page(chemin_pdf: str, numero: int, dossier: str, langue: str,
                            double_page: bool | None = None) -> dict:
    """Une page = une unité de reprise : son résultat est écrit atomiquement, et une page
    déjà présente n'est jamais refaite — SAUF si elle a été faite avec d'autres réglages
    (langue, double page, régions posées à la main) : réutiliser ce résultat serait le servir pour la
    mauvaise demande."""
    chemin = _chemin_page(dossier, numero)
    manuel = reglage_page(chemin_pdf, numero)
    reglages = {"langue": langue, "double_page": double_page, "algo": VERSION_ALGO, "regions": manuel}
    existant = lire_json_tolerant(chemin)
    source = _empreinte_pdf(chemin_pdf)
    if (isinstance(existant, dict) and "blocs" in existant and existant.get("reglages") == reglages
            and _page_du_meme_pdf(existant, chemin, chemin_pdf, source)):
        if "redressement" not in existant:
            # page faite avant que l'angle soit noté : on le mesure (rendu seul, sans OCR) plutôt que de taire
            # un redressement ou de refaire l'OCR de toute la page
            doc = _ouvrir_pdf(chemin_pdf)
            try:
                existant["redressement"] = rendre_page_mesuree(doc, numero)[1]
            finally:
                doc.close()
            ecrire_json_atomique(chemin, existant)
        if "source" not in existant:
            existant["source"] = source
            ecrire_json_atomique(chemin, existant)
        return existant
    doc = _ouvrir_pdf(chemin_pdf)   # un handle par fil : PyMuPDF n'est pas thread-safe
    try:
        image, angles = rendre_page_mesuree(doc, numero)
        resultat = traiter_page(image, langue, double_page, manuel, numero=numero)
    finally:
        doc.close()
    resultat["page"] = numero
    resultat["redressement"] = angles   # un angle par demi-page, 0.0 = non tournée (affiché à la fin du scan)
    resultat["reglages"] = reglages
    resultat["source"] = source
    ecrire_json_atomique(chemin, resultat)
    return resultat


def _executer(etat: dict) -> None:
    """Exécuté par le worker de la file. Annulation vérifiée entre les pages."""
    etat["statut"] = "en_cours"
    _sauvegarder_etat(etat)
    debut = time.time()
    pages = list(range(etat["page_debut"], etat["page_fin"] + 1))
    os.makedirs(etat["dossier_pages"], exist_ok=True)
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=etat["travailleurs"]) as pool:
            en_vol: dict = {}
            file_pages = iter(pages)
            annule = False

            def lancer_suivante() -> bool:
                n = next(file_pages, None)
                if n is None:
                    return False
                en_vol[pool.submit(_traiter_et_ecrire_page, etat["chemin_pdf"], n,
                                   etat["dossier_pages"], etat["langue_ocr"], etat.get("double_page"))] = n
                return True

            for _ in range(etat["travailleurs"]):
                lancer_suivante()
            while en_vol:
                faits, _ = concurrent.futures.wait(en_vol, return_when=concurrent.futures.FIRST_COMPLETED)
                for f in faits:
                    n = en_vol.pop(f)
                    try:
                        angles = f.result().get("redressement") or []
                        if any(angles):
                            etat.setdefault("pages_redressees", []).append({"page": n, "angles": angles})
                    except Exception as e:
                        etat["pages_en_erreur"].append({"page": n, "erreur": str(e)[:200]})
                    etat["pages_faites"] += 1
                    etat["temps_ecoule_secondes"] = time.time() - debut
                    _sauvegarder_etat(etat)
                    if not annule and est_annule(etat["job_id"]):
                        annule = True
                    if not annule:
                        lancer_suivante()
            if annule:
                etat["statut"] = "annule"
                _sauvegarder_etat(etat)
                return

        markdown, journal = assembler_markdown(etat["dossier_pages"], pages)
        # Contenu identique : on ne réécrit pas, la date du fichier dit si une traduction est périmée (reconstruction).
        existant = None
        if os.path.isfile(etat["chemin_sortie"]):
            with open(etat["chemin_sortie"], encoding="utf-8") as f:
                existant = f.read()
        if existant != markdown:
            ecrire_texte_atomique(etat["chemin_sortie"], markdown)
        etat["markdown_ecrit"] = {"page_debut": etat["page_debut"], "page_fin": etat["page_fin"],
                                  "double_page": etat.get("double_page")}
        etat["reparations"] = journal
        etat["titres"] = len(re.findall(r"^## ", markdown, re.M))
        # une page en erreur ne rend pas le résultat « terminé » : même règle que la traduction
        etat["statut"] = "erreur" if etat["pages_en_erreur"] else "termine"
        etat["termine_a"] = datetime.datetime.now().isoformat()
        _sauvegarder_etat(etat)
    except Exception as e:
        etat["statut"] = "erreur"
        etat["erreur"] = str(e)
        _sauvegarder_etat(etat)
    finally:
        supprimer_job_registre(etat["job_id"])


def demarrer_scan(chemin_pdf: str, page_debut: int | None = None, page_fin: int | None = None,
                  langue_ocr: str = "eng", travailleurs: int = TRAVAILLEURS_PAR_DEFAUT,
                  double_page: bool | None = None) -> dict:
    """Enfile le nettoyage d'un PDF scanné (file unique : jamais en même temps qu'une
    traduction). Reprend les pages déjà faites d'un passage précédent."""
    if not tesseract_disponible():
        raise ScanColonnesEchec("Tesseract n'est pas installé (brew install tesseract).")
    if langue_ocr not in langues_tesseract():
        raise ScanColonnesEchec(
            f"Langue OCR « {langue_ocr} » absente de Tesseract "
            f"(installées : {', '.join(langues_tesseract())}). brew install tesseract-lang.")
    total = nombre_de_pages(chemin_pdf)
    debut = max(1, page_debut or 1)
    fin = min(total, page_fin or total)
    if debut > fin:
        raise ScanColonnesEchec(f"Plage de pages vide ({debut}–{fin}) pour un document de {total} pages.")
    sorties = chemins_sortie(chemin_pdf)
    # Un seul nettoyage actif par PDF : un double clic lançait deux jobs qui écrivaient le même état et le même
    # dossier (des heures d'OCR en double, « Arrêter » n'annulant que le dernier). Vérification et
    # enregistrement sous le même verrou : deux requêtes concurrentes ne passent pas toutes les deux.
    with _VERROU_LANCEMENT:
        actuel = lire_json_tolerant(sorties["etat"])
        if (isinstance(actuel, dict) and actuel.get("statut") in ("en_attente", "en_cours")
                and actuel.get("job_id") and job_actif(actuel["job_id"])):
            raise ScanColonnesEchec("Un nettoyage de ce PDF est déjà en cours.")
        return _enfiler_scan(chemin_pdf, sorties, debut, fin, langue_ocr, travailleurs, double_page)


_VERROU_LANCEMENT = threading.Lock()


def _enfiler_scan(chemin_pdf: str, sorties: dict, debut: int, fin: int, langue_ocr: str, travailleurs: int,
                  double_page: bool | None) -> dict:
    etat = {
        "job_id": str(uuid.uuid4()),
        "chemin_pdf": chemin_pdf,
        "chemin_sortie": sorties["markdown"],
        "dossier_pages": sorties["pages"],
        "chemin_etat": sorties["etat"],
        "langue_ocr": langue_ocr,
        "double_page": double_page,
        "travailleurs": max(1, min(travailleurs, 8)),
        "page_debut": debut,
        "page_fin": fin,
        "pages_total": fin - debut + 1,
        "pages_faites": 0,
        "pages_en_erreur": [],
        "pages_redressees": [],     # [{page, angles}] : pages photographiées de biais, redressées avant l'OCR
        "statut": "en_attente",
        "temps_ecoule_secondes": 0.0,
        "demarre_a": time.time(),
    }
    precedent = reglages_du_markdown(lire_json_tolerant(sorties["etat"]))
    if precedent:       # ce scan peut s'arrêter avant d'écrire : le Markdown en place reste celui du précédent
        etat["markdown_ecrit"] = precedent
    enregistrer_job(etat["job_id"])     # avant l'état : un sondage ne doit jamais voir un état actif sans job
    _sauvegarder_etat(etat)
    soumettre_travail(etat["job_id"], lambda: _executer(etat))
    return etat
