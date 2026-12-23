"""
Calque d'un SCAN (page-image, avec ou sans couche OCR) : le texte est effacé DANS L'IMAGE, le fond reconstitué
(inpainting OpenCV, local), puis la traduction est reposée au même endroit dans un style proche.

La page est relue avec Tesseract à sa résolution de rendu (la couche OCR déjà présente, morcelée et aux tailles
fausses, ne sert qu'à retrouver les mots que cette lecture a manqués). Le style (corps, couleur, graisse, alignement) est mesuré sur
l'image. La page de sortie est une image nettoyée surmontée de vrai texte.

Limites assumées : l'inpainting reconstitue bien un papier, un aplat ou un fond sombre sous des lettres fines ; sur
une illustration détaillée il laisse un léger flou (pas un modèle génératif). Police : Times New Roman, pas la
police d'origine. Un paragraphe non traduit, ou rendu à l'identique (noms propres), garde ses pixels d'origine.
"""

from __future__ import annotations

import csv
import html
import io
import os
import re
import statistics as st
import subprocess
import tempfile
from dataclasses import dataclass, field

import fitz
import numpy as np

from app.services import calque, calque_zones, redressement
from app.services.scan_colonnes import RATIO_DOUBLE_PAGE

DPI = 200
PT = 72 / DPI                   # pixel du rendu → point PDF
ECHELLE_OCR = 2
DOSSIER_POLICES = "/System/Library/Fonts/Supplemental"
FICHIERS_POLICE = (("Times New Roman.ttf", "normal", "normal"), ("Times New Roman Bold.ttf", "bold", "normal"),
                   ("Times New Roman Italic.ttf", "normal", "italic"),
                   ("Times New Roman Bold Italic.ttf", "bold", "italic"))
ECHELLE_TEXTE_MIN = 0.55
CONFIANCE_MIN_MOT = 30          # sous ce seuil, un « mot » est du bruit (points de conduite, illustration)
CONFIANCE_MIN_PARAGRAPHE = 55   # idem pour un paragraphe entier : il garde alors ses pixels d'origine
RE_ICONE = re.compile(r"⟦icône:(\d+)\.(\d+)⟧")
_PUCES = {"•", "·", "-", "–", "—", "▪", "*", "«", "»", "°", "+"}


@dataclass
class Mot:
    texte: str
    boite: tuple[int, int, int, int]
    confiance: float
    icone: int = 0              # > 0 : pictogramme, découpé dans la page et reposé dans le texte


@dataclass
class UniteScan:
    page: int
    texte: str
    lignes: list[list[Mot]]
    traduit: str | None = None
    taille: float = 10.0
    couleur: tuple[int, int, int] = (0, 0, 0)
    gras: bool = False
    amorce_grasse: bool = False  # « Espace rivière : … » : seul le début, jusqu'aux deux-points, est gras
    alignement: str = "left"
    graisse: float = field(default=0.0, repr=False)

    @property
    def mots(self) -> list[Mot]:
        return [m for ligne in self.lignes for m in ligne]

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return _union([m.boite for m in self.mots])


def _union(boites) -> tuple[int, int, int, int]:
    return (min(b[0] for b in boites), min(b[1] for b in boites), max(b[2] for b in boites), max(b[3] for b in boites))


def rendre(page: fitz.Page) -> np.ndarray:
    pix = page.get_pixmap(dpi=DPI, colorspace=fitz.csRGB, alpha=False)
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).copy()


def _image(page: fitz.Page, redresser: bool, mesures: dict | None = None) -> tuple[np.ndarray, bool]:
    """(image de travail, redressée ?). Lecture, pose et aperçu passent par ici : ils voient la même image."""
    if redresser:
        image, _angles, croche = redressement.redresser_page(page, mesures)
        return image, croche
    return rendre(page), False


# ── Lecture ───────────────────────────────────────────────────────────────────

def _ocr(image: np.ndarray, langue: str, psm: int = 3) -> dict[tuple, list[Mot]]:
    """Mots de la page entière, groupés par (bloc, paragraphe, ligne) de Tesseract."""
    from PIL import Image

    grande = Image.fromarray(image).resize((image.shape[1] * ECHELLE_OCR, image.shape[0] * ECHELLE_OCR), Image.LANCZOS)
    with tempfile.TemporaryDirectory(prefix="calque_") as dossier:
        chemin = os.path.join(dossier, "p.png")
        grande.save(chemin)
        res = subprocess.run(["tesseract", chemin, "stdout", "-l", langue, "--psm", str(psm), "tsv"],
                             capture_output=True, text=True, check=True)
    lignes: dict[tuple, list[Mot]] = {}
    for f in csv.reader(io.StringIO(res.stdout), delimiter="\t", quoting=csv.QUOTE_NONE):
        if len(f) < 12 or f[0] != "5" or not f[11].strip():
            continue
        x, y, w, h = (int(v) // ECHELLE_OCR for v in f[6:10])
        if w < 1 or h < 1:
            continue
        lignes.setdefault((f[2], f[3], f[4]), []).append(Mot(f[11], (x, y, x + w, y + h), float(f[10])))
    return lignes


def _reparer(groupes: dict[tuple, list[Mot]], texte: str, boite: tuple) -> bool:
    """Tesseract n'a lu que la fin ou le début d'un mot (« rinth » de « Labyrinth ») : le mot entier de la couche OCR
    prend sa place, sinon le morceau non lu reste dans l'image, sous la traduction."""
    x0, y0, x1, y1 = boite
    nu = re.sub(r"[^A-Za-z]", "", texte).casefold()
    for mots in groupes.values():
        for i, m in enumerate(mots):
            lu = re.sub(r"[^A-Za-z]", "", m.texte).casefold()
            if (3 <= len(lu) <= len(nu) - 2 and (nu.startswith(lu) or nu.endswith(lu))
                    and y0 < (m.boite[1] + m.boite[3]) / 2 < y1 and m.boite[0] < x1 and x0 < m.boite[2]):
                # Le morceau que la couche ajoute est-il déjà un autre mot (« An » + « old » collés) ? Rien à réparer.
                if any(a is not m and a.boite[0] < x1 and x0 < a.boite[2] and y0 < (a.boite[1] + a.boite[3]) / 2 < y1
                       for a in mots):
                    return False
                mots[i] = Mot(texte, (min(x0, m.boite[0]), m.boite[1], max(x1, m.boite[2]), m.boite[3]), m.confiance)
                return True
    return False


def _meme_mot(a: str, b: str) -> bool:
    """Le même mot vu par les deux lectures, entier ou par un bout (« scuffle » / « uffle », « it » / « meansit »)."""
    court, long_ = sorted((a, b), key=len)
    return court == long_ or (len(court) >= 2 and (long_.startswith(court) or long_.endswith(court)))


def _completer(groupes: dict[tuple, list[Mot]], page: fitz.Page, replacer=None) -> None:
    """Mots que Tesseract a manqués au milieu d'une ligne (leurs pixels resteraient sous la traduction) : repris de la
    couche OCR du scan quand ils comblent un trou d'une ligne lue. Ils prennent la hauteur de cette ligne : la boîte de
    la couche, plus haute ou décalée, fausserait le corps mesuré et couperait le paragraphe."""
    for mot in page.get_text("words"):
        r = fitz.Rect(mot[:4]) * page.rotation_matrix
        x0, y0, x1, y1 = (int(round(v / PT)) for v in r)
        if replacer:        # page redressée : le mot suit son centre, sa boîte garde sa taille
            cx, cy = replacer((x0 + x1) / 2, (y0 + y1) / 2)
            dx, dy = int(round(cx - (x0 + x1) / 2)), int(round(cy - (y0 + y1) / 2))
            x0, y0, x1, y1 = x0 + dx, y0 + dy, x1 + dx, y1 + dy
        texte = mot[4]
        if len(re.sub(r"[^A-Za-z]", "", texte)) < 2 or x1 <= x0:
            continue
        centre = (y0 + y1) / 2
        if _reparer(groupes, texte, (x0, y0, x1, y1)):
            continue
        for cle, mots in groupes.items():
            haut = int(st.median(m.boite[1] for m in mots))
            bas = int(st.median(m.boite[3] for m in mots))
            h = bas - haut
            if not (haut <= centre <= bas) or h <= 0:
                continue
            a, _, b, _ = _union([m.boite for m in mots])
            if max(a - x1, x0 - b) > 2 * h:
                continue
            # La même place est-elle déjà occupée, par cette ligne ou par une autre à la même hauteur ?
            occupe = sum(max(0, min(x1, m.boite[2]) - max(x0, m.boite[0]))
                         for autres in groupes.values() for m in autres if m.boite[1] < bas and haut < m.boite[3])
            # La couche décale parfois ses boîtes : un même mot juste à côté est déjà lu.
            nu = re.sub(r"\W", "", texte).casefold()
            double = any(_meme_mot(nu, re.sub(r"\W", "", m.texte).casefold())
                         and max(m.boite[0] - x1, x0 - m.boite[2]) < 2 * h for m in mots)
            if occupe <= 0.2 * (x1 - x0) and not double:
                mots.append(Mot(texte, (x0, haut, x1, bas), CONFIANCE_MIN_PARAGRAPHE))
            break


def _est_pictogramme(mot: Mot, hauteur: float, image: np.ndarray) -> bool:
    x0, y0, x1, y1 = mot.boite
    w, h = x1 - x0, y1 - y0
    if not (0.6 <= w / h <= 1.7 and h >= 0.9 * hauteur and h <= 3 * hauteur):
        return False
    lettres = re.sub(r"[^A-Za-z0-9]", "", mot.texte)
    if not lettres:
        return True
    zone = image[y0:y1, x0:x1].astype(int)
    saturee = zone.size and float(((zone.max(2) - zone.min(2)) > 80).mean()) > 0.3
    return len(lettres) <= 2 and mot.confiance < 60 and bool(saturee)


def _segments(mots: list[Mot], image: np.ndarray) -> list[list[Mot]]:
    """Une ligne OCR → morceaux séparés par un grand blanc (colonnes de tableau, numéro de page d'un sommaire)."""
    mots = sorted(mots, key=lambda m: m.boite[0])
    hauteur = st.median(m.boite[3] - m.boite[1] for m in mots)
    utiles: list[Mot] = []
    # Numéro d'entrée (« 0001 ») : bien plus haut que sa ligne, parfois lu en morceaux ou mal. Découpé dans l'image.
    courant = st.median([m.boite[3] - m.boite[1] for m in mots[1:]] or [hauteur])
    n = 0
    while n < len(mots) - 1 and mots[n].boite[3] - mots[n].boite[1] > 1.6 * courant and \
            re.fullmatch(r"[0-9OoQ@()]{1,5}", mots[n].texte):
        n += 1
    if n and sum(len(m.texte) for m in mots[:n]) >= 3:
        x0, y0, x1, y1 = _union([m.boite for m in mots[:n]])
        # Le dernier chiffre est souvent lu à part, ou pas du tout : le découpage va jusqu'au premier vrai mot.
        suite = next((i for i in range(n, len(mots)) if len(re.sub(r"[^A-Za-z]", "", mots[i].texte)) >= 2), None)
        if suite is not None and mots[suite].boite[0] - 5 > x1:
            x1 = min(mots[suite].boite[0] - 5, x0 + int(3.2 * (y1 - y0)))
        utiles.append(Mot("", (x0, y0, x1, y1), 100.0, icone=-1))
        mots = mots[suite if suite is not None else n:]
        hauteur = courant
    for m in mots:
        lettres = re.sub(r"[^A-Za-z0-9]", "", m.texte)
        if m.texte in _PUCES:                       # la puce reste dans l'image
            continue
        if _est_pictogramme(m, hauteur, image):
            m.icone = -1
        elif (not lettres and (m.confiance < 60 or m.boite[2] - m.boite[0] > 2 * hauteur)) or (m.confiance < CONFIANCE_MIN_MOT and len(lettres) < 4):
            continue                                # points de conduite, bruit d'illustration
        utiles.append(m)
    segments: list[list[Mot]] = []
    for m in utiles:
        if segments and m.boite[0] - segments[-1][-1].boite[2] <= max(2.2 * hauteur, 22):
            segments[-1].append(m)
        else:
            segments.append([m])
    return segments


def _texte_ligne(mots: list[Mot]) -> str:
    return " ".join(f"⟦icône:{m.icone // 1000}.{m.icone % 1000}⟧" if m.icone else m.texte for m in mots)


def _texte_paragraphe(lignes: list[list[Mot]]) -> str:
    """Les lignes jointes, césures réparées."""
    return re.sub(r"(\w)- (\w)", r"\1\2", " ".join(_texte_ligne(lg) for lg in lignes))


def _recoller(lignes: list[tuple[tuple, list[Mot]]], image: np.ndarray) -> list[tuple[tuple, list[Mot]]]:
    """Tesseract range parfois un mot d'une ligne dans une « ligne » à part : posé seul, il chevaucherait le reste.
    Deux morceaux à la même hauteur et proches ne font qu'un (le paragraphe est celui du plus long)."""
    sortie: list[tuple[tuple, list[Mot]]] = []
    for cle, mots in lignes:
        # Un morceau peut en raccorder deux déjà rangés (le mot manquant au milieu d'une ligne) : on absorbe tous.
        while True:
            a = _union([m.boite for m in mots])
            voisin = next((i for i, (_, autres) in enumerate(sortie) if _voisins(a, _union([m.boite for m in autres]), image)),
                          None)
            if voisin is None:
                break
            cle2, autres = sortie.pop(voisin)
            cle = cle if len(mots) > len(autres) else cle2
            mots = sorted(autres + mots, key=lambda m: m.boite[0])
        sortie.append((cle, mots))
    return sorted(sortie, key=lambda c: tuple(int(v) for v in c[0]))


def _voisins(a: tuple, b: tuple, image: np.ndarray) -> bool:
    h = min(a[3] - a[1], b[3] - b[1])
    if min(a[3], b[3]) - max(a[1], b[1]) <= 0.6 * h:
        return False
    ecart = max(a[0] - b[2], b[0] - a[2])
    if ecart <= max(1.2 * h, 12):
        return True
    if ecart > 6 * h:
        return False
    # Un mot non lu remplit le blanc sur une bonne hauteur ; des points de conduite ou une gouttière, non.
    trou = (min(a[2], b[2]) + 1, max(a[1], b[1]), max(a[0], b[0]) - 1, min(a[3], b[3]))
    if trou[2] - trou[0] < 4:
        return False
    # Contraste franc avec le fond (un seuil d'Otsu trouverait de « l'encre » dans le grain d'un blanc).
    zone = image[trou[1]:trou[3], trou[0]:trou[2]].astype(int).sum(2)
    fond = np.median(image[max(0, trou[1] - 6):trou[3] + 6, trou[0]:trou[2]].astype(int).sum(2))
    encre = np.abs(zone - fond) > 180
    return float((encre.sum(0) >= 0.3 * encre.shape[0]).mean()) > 0.35 and float(encre.mean()) < 0.6


def _paragraphes(groupes: dict[tuple, list[Mot]], image: np.ndarray) -> list[list[list[Mot]]]:
    paragraphes: list[list[list[Mot]]] = []
    par_tess: tuple | None = None
    courant: list[list[Mot]] | None = None
    lignes = [(cle, s) for cle, mots in groupes.items() for s in _segments(mots, image)]
    tous = [m for mots in groupes.values() for m in mots]
    for cle, ligne in _recoller(lignes, image):
        ici_x0 = min(m.boite[0] for m in ligne)
        joint = False
        if courant and par_tess == cle[:2]:
            prec = _union([m.boite for m in courant[-1]])
            ici = _union([m.boite for m in ligne])
            h_prec, h = prec[3] - prec[1], ici[3] - ici[1]
            proche = -0.5 * h <= ici[1] - prec[3] < 0.6 * min(h, h_prec) and ici[0] < prec[2] and prec[0] < ici[2]
            meme_corps = 0.65 <= h / h_prec <= 1.55
            largeur = max(_union([m.boite for m in lg])[2] - _union([m.boite for m in lg])[0] for lg in courant)
            fin = _texte_ligne(courant[-1]).endswith((".", "!", "?", ":")) and prec[2] - prec[0] < 0.8 * largeur
            puce = any(m.texte in _PUCES and 0 <= ici_x0 - m.boite[2] < h and ici[1] - 2 <= m.boite[1] <= ici[3]
                       for m in tous)
            joint = proche and meme_corps and not fin and not puce
        if joint:
            courant.append(ligne)
        else:
            courant = [ligne]
            paragraphes.append(courant)
        par_tess = cle[:2]
    return paragraphes


def _encre(image: np.ndarray, boite) -> np.ndarray:
    """Masque des pixels de lettres d'une boîte : la classe minoritaire d'un seuil d'Otsu (texte clair ou foncé)."""
    import cv2

    x0, y0, x1, y1 = boite
    gris = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_RGB2GRAY)
    if gris.size == 0:
        return np.zeros((0, 0), np.uint8)
    _, masque = cv2.threshold(gris, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    bord = np.concatenate([masque[0], masque[-1], masque[:, 0], masque[:, -1]])
    if (bord > 0).mean() > 0.5:     # le bord est du fond : s'il est « blanc » dans le masque, l'encre est l'inverse
        masque = 255 - masque
    return masque


def _mesurer_style(u: UniteScan, image: np.ndarray) -> None:
    import cv2

    pixels, graisses = [], []
    for m in u.mots:
        if m.icone:
            continue
        x0, y0, x1, y1 = m.boite
        masque = _encre(image, m.boite)
        if not masque.any():
            continue
        pixels.append(image[y0:y1, x0:x1][masque > 0])
        contour = masque - cv2.erode(masque, np.ones((3, 3), np.uint8))
        graisses.append(float((masque > 0).sum()) / max(1, int((contour > 0).sum())) / max(1, y1 - y0))
    if pixels:
        tous = np.concatenate(pixels).astype(int)
        lum = tous.sum(1)
        x0, y0, x1, y1 = u.rect
        fond = np.median(image[y0:y1, x0:x1].reshape(-1, 3).astype(int).sum(1))     # le papier domine le cadre
        # Sans l'anticrénelage : la part la plus éloignée du fond (la plus sombre sur papier, la plus claire sinon).
        coeur = tous[lum <= np.percentile(lum, 40)] if np.median(lum) < fond else tous[lum >= np.percentile(lum, 60)]
        u.couleur = tuple(int(v) for v in np.median(coeur, axis=0))
        u.graisse = st.median(graisses)
    boites = [_union([m.boite for m in lg]) for lg in u.lignes]
    if len(boites) > 1:
        pas = st.median(b2[1] - b1[1] for b1, b2 in zip(boites, boites[1:]))
        u.taille = max(3.0, pas * PT / 1.17)
    else:
        texte = _texte_ligne(u.lignes[0])
        ratio = 0.92 if re.search(r"[gjpqy]", texte) and re.search(r"[A-Zbdfhklt]", texte) else 0.72
        u.taille = max(3.0, (boites[0][3] - boites[0][1]) * PT / ratio)


def _absorber(unites: list[UniteScan]) -> list[UniteScan]:
    """Deux blocs ne peuvent pas occuper la même place : un petit bloc couché sur un plus grand est un morceau d'une
    de ses lignes, que l'OCR a rangé à part. Ses mots y retournent, à leur place dans la lecture."""
    def aire(r):
        return max(0, r[2] - r[0]) * max(0, r[3] - r[1])

    restants = sorted(unites, key=lambda u: -len(u.mots))
    gardes: list[UniteScan] = []
    for u in restants:
        r = u.rect
        hote = next((g for g in gardes if len(u.lignes) == 1 and aire(
            (max(r[0], g.rect[0]), max(r[1], g.rect[1]), min(r[2], g.rect[2]), min(r[3], g.rect[3]))) > 0.5 * aire(r)),
            None)
        if hote is None:
            gardes.append(u)
            continue
        centre = (r[1] + r[3]) / 2
        ligne = min(hote.lignes, key=lambda lg: abs(centre - (_union([m.boite for m in lg])[1]
                                                               + _union([m.boite for m in lg])[3]) / 2))
        ligne.extend(u.mots)
        ligne.sort(key=lambda m: m.boite[0])
        hote.texte = _texte_paragraphe(hote.lignes)
    return sorted(gardes, key=unites.index)


def _appliquer_zones(groupes: dict[tuple, list[Mot]], image: np.ndarray, zones: list[dict],
                     langue: str) -> list[list[list[Mot]]]:
    """Retire de la lecture de page tout ce qui tombe dans une zone ; rend les paragraphes des zones « bloc »,
    relues seules (une petite image se lit mieux qu'une page entière)."""
    haut, large = image.shape[:2]

    def dedans(m: Mot, z: dict) -> bool:
        return calque_zones.contient(z, (m.boite[0] + m.boite[2]) / 2 / large, (m.boite[1] + m.boite[3]) / 2 / haut)

    pris: dict[int, list[Mot]] = {}
    for cle in list(groupes):
        reste = []
        for m in groupes[cle]:
            i = next((i for i, z in enumerate(zones) if dedans(m, z)), None)
            if i is None:
                reste.append(m)
            else:
                pris.setdefault(i, []).append(m)
        if reste:
            groupes[cle] = reste
        else:
            del groupes[cle]

    blocs = []
    for i, z in enumerate(zones):
        if z["type"] != "bloc":
            continue
        x0, y0, x1, y1 = _pixels(z["rect"], large, haut)
        lignes = []
        for mots in _ocr(image[y0:y1, x0:x1], langue, psm=6).values():
            for m in mots:
                m.boite = (m.boite[0] + x0, m.boite[1] + y0, m.boite[2] + x0, m.boite[3] + y0)
            if ligne := [m for segment in _segments(mots, image) for m in segment]:
                lignes.append(ligne)
        if not lignes and i in pris:
            lignes = [sorted(pris[i], key=lambda m: m.boite[0])]
        if lignes:
            blocs.append(lignes)
    return blocs


def lire_page(page: fitz.Page, indice_page: int, langue: str = "eng",
              zones: list[dict] | None = None, redresser: bool = False,
              obstacles: list[tuple] | None = None) -> list[UniteScan]:
    """Les paragraphes traduisibles d'une page scannée, avec leur style mesuré. `obstacles` reçoit le cadre de ce
    qui est lu mais laissé tel quel (valeur, prix, numéro) : voir `_boite`."""
    mesures: dict = {}
    image, croche = _image(page, redresser, mesures)
    groupes = _ocr(image, langue)
    _completer(groupes, page, redressement.replacer(mesures) if croche else None)
    blocs = _appliquer_zones(groupes, image, zones, langue) if zones else []
    paragraphes = _paragraphes(groupes, image) + blocs
    n_icone = 0
    for p in paragraphes:
        for ligne in p:
            for m in ligne:
                if m.icone:
                    n_icone += 1
                    m.icone = indice_page * 1000 + n_icone
    unites: list[UniteScan] = []
    for p in paragraphes:
        texte = _texte_paragraphe(p)
        lus = [m.confiance for lg in p for m in lg if not m.icone]
        # Un bloc dessiné à la main est du texte : sa confiance n'est pas jugée.
        peu_sur = p not in blocs and (not lus or st.mean(lus) < CONFIANCE_MIN_PARAGRAPHE)
        if not calque._a_traduire(RE_ICONE.sub(" ", texte)) or peu_sur:
            if obstacles is not None and not peu_sur:
                obstacles.append(_union([m.boite for lg in p for m in lg]))
            continue
        unites.append(UniteScan(page=indice_page, texte=texte, lignes=p))
    unites = _absorber(unites)
    for u in unites:
        _mesurer_style(u, image)
    _harmoniser(unites, image.shape[1], image.shape[0])
    return unites


def _harmoniser(unites: list[UniteScan], largeur: int, hauteur: int) -> None:
    """Un même corps pour le texte courant de la page, puis graisse et alignement de chaque paragraphe."""
    longs = [u for u in unites if len(u.lignes) > 2]
    if not longs:
        longs = unites
    if not longs:
        return
    corps = st.median(u.taille for u in longs)
    graisse = st.median(u.graisse for u in longs if u.graisse) if any(u.graisse for u in longs) else 0.0
    moities = [(0, largeur / 2), (largeur / 2, largeur)] if largeur / hauteur >= RATIO_DOUBLE_PAGE else [(0, largeur)]
    for u in unites:
        # La hauteur d'une ligne seule surestime souvent le corps : une phrase de texte courant le reprend.
        n = len(u.texte.split())
        phrase = len(u.lignes) == 1 and n > 5 and u.taille < (2 if n > 7 else 1.5) * corps
        if abs(u.taille - corps) <= 0.18 * corps or phrase:
            u.taille = corps
        if graisse and u.taille <= 1.3 * corps:
            u.gras = u.graisse > 1.22 * graisse
            tete = u.lignes[0]
            if not u.gras and any(m.texte.endswith(":") for m in tete[:5]):
                u.amorce_grasse = bool(re.match(r"^[^:]{2,40}:", u.texte))
        boites = [_union([m.boite for m in lg]) for lg in u.lignes]
        x0, _, x1, _ = u.rect
        tolerance = 0.015 * (x1 - x0) + 3
        if len(boites) > 1:
            centres = [(b[0] + b[2]) / 2 for b in boites]
            if max(centres) - min(centres) < tolerance and max(b[0] for b in boites) - x0 > tolerance:
                u.alignement = "center"
            elif len(boites) > 2 and all(x1 - b[2] <= 2 * tolerance for b in boites[:-1]):
                u.alignement = "justify"
        else:
            for a, b in moities:
                if abs((x0 + x1) / 2 - (a + b) / 2) < 0.025 * (b - a) and x1 - x0 < 0.7 * (b - a):
                    u.alignement = "center"


# ── Effacement et pose ───────────────────────────────────────────────────────

def _pixels(rect, largeur: int, hauteur: int) -> tuple[int, int, int, int]:
    """Zone en fractions de page → pixels de l'image de travail."""
    return tuple(int(round(v * d)) for v, d in zip(rect, (largeur, hauteur, largeur, hauteur)))


def effacer(image: np.ndarray, unites: list[UniteScan], conserver: list[tuple] = ()) -> np.ndarray:
    """L'image sans les lettres des unités données : le fond est reconstitué à partir des pixels voisins."""
    import cv2

    h, w = image.shape[:2]
    masque = np.zeros((h, w), np.uint8)
    for u in unites:
        # Par LIGNE, pas par mot : ce que l'OCR n'a pas lu entre deux mots (guillemet, point) part avec le reste.
        for ligne in u.lignes:
            x0, y0, x1, y1 = _union([m.boite for m in ligne])
            x0, y0, x1, y1 = max(0, x0 - 3), max(0, y0 - 3), min(w, x1 + 3), min(h, y1 + 4)
            zone = cv2.dilate(_encre(image, (x0, y0, x1, y1)), np.ones((3, 3), np.uint8), iterations=2)
            masque[y0:y1, x0:x1] |= zone
        for m in u.mots:
            if m.icone:
                x0, y0, x1, y1 = m.boite
                masque[max(0, y0 - 2):y1 + 2, max(0, x0 - 2):x1 + 2] = 255
    for x0, y0, x1, y1 in conserver:      # zones « conserver » : rien n'y est effacé, même au milieu d'une ligne
        masque[y0:y1, x0:x1] = 0
    return cv2.inpaint(image, masque, 4, cv2.INPAINT_TELEA)


def _boite(u: UniteScan, autres: list[tuple], largeur: int, hauteur: int) -> tuple[float, float, float, float]:
    """Le cadre d'origine, agrandi dans le vide qui l'entoure : le français est plus long que l'anglais."""
    x0, y0, x1, y1 = u.rect
    double = largeur / hauteur >= RATIO_DOUBLE_PAGE
    bord = largeur / 2 if double and (x0 + x1) / 2 < largeur / 2 else largeur
    if len(u.lignes) == 1:
        limite = min(bord - 12, x1 + 0.6 * (x1 - x0))
        for a0, b0, _, b1 in autres:
            if a0 >= x1 - 1 and min(b1, y1) - max(b0, y0) > 0.4 * (y1 - y0):
                limite = min(limite, a0 - 6)
        if u.alignement == "center":
            marge = max(0, min(limite - x1, 0.3 * (x1 - x0)))
            x0, x1 = x0 - marge, x1 + marge
        else:
            x1 = max(x1, limite)
    bas = min(hauteur - 4, y1 + max(0.5 * (y1 - y0), 0.35 * u.taille / PT))
    for a0, b0, a1, _ in autres:
        if b0 >= y1 - 2 and a0 < x1 and x0 < a1:
            bas = min(bas, b0 - 1)
    return x0, y0 - 0.12 * u.taille / PT, x1, max(y1 + 2, bas)


def _petites_capitales(texte: str, taille: float) -> str:
    mots = [f"{html.escape(m[:1])}<span style='font-size:{taille * 0.78:.2f}pt'>{html.escape(m[1:])}</span>"
            for m in texte.upper().split()]
    return " ".join(mots)


def _html(u: UniteScan, corps: float) -> str:
    texte = u.traduit or ""
    if u.taille > 1.5 * corps and texte.isupper() and not RE_ICONE.search(texte):
        contenu = _petites_capitales(texte, u.taille)
    else:
        contenu = html.escape(texte)
        if u.amorce_grasse:
            contenu = re.sub(r"^([^:]{2,60}:)", r"<b>\1</b>", contenu)
    # Un grand numéro garde sa taille d'origine ; un pictogramme suit le corps du texte.
    tailles = {(m.icone // 1000, m.icone % 1000): (m.boite[3] - m.boite[1]) * PT for m in u.mots if m.icone}

    def image_en_ligne(m: re.Match) -> str:
        h = tailles.get((int(m.group(1)), int(m.group(2))), 0)
        h = h if h > 1.6 * u.taille else u.taille * 0.95
        return f"<img src='ic{m.group(1)}_{m.group(2)}.png' style='height:{h:.2f}pt'>"

    contenu = RE_ICONE.sub(image_en_ligne, contenu)
    return f"<p>{'<b>' + contenu + '</b>' if u.gras else contenu}</p>"


def _css(u: UniteScan) -> str:
    faces = "".join(f'@font-face {{font-family: t; src: url("{f}"); font-weight: {g}; font-style: {s};}}'
                    for f, g, s in FICHIERS_POLICE if os.path.exists(os.path.join(DOSSIER_POLICES, f)))
    r, g, b = u.couleur
    famille = "t" if faces else "serif"
    return (f"{faces} p {{font-family: {famille}; font-size: {u.taille:.2f}pt; line-height: 1.13; margin: 0; "
            f"padding: 0; color: rgb({r},{g},{b}); text-align: {u.alignement};}}")


def composer(sortie: fitz.Document, page: fitz.Page, unites: list[UniteScan],
             redresser: bool = False, zones: list[dict] | None = None,
             obstacles: list[tuple] | None = None) -> list[calque.Rapport]:
    """Ajoute à `sortie` la page nettoyée (image) surmontée des traductions. `unites` : toutes celles de la page."""
    from PIL import Image

    image, croche = _image(page, redresser)
    hauteur, largeur = image.shape[:2]
    a_poser = [u for u in unites if u.traduit]
    conserver = [_pixels(z["rect"], largeur, hauteur) for z in zones or [] if z["type"] == "conserver"]
    fond = effacer(image, a_poser, conserver)
    tampon = io.BytesIO()
    Image.fromarray(fond).save(tampon, "JPEG", quality=90)
    # Une page redressée a une marge en plus : elle prend la taille de son image.
    neuve = sortie.new_page(width=largeur * PT if croche else page.rect.width,
                            height=hauteur * PT if croche else page.rect.height)
    neuve.insert_image(neuve.rect, stream=tampon.getvalue())

    archive = fitz.Archive(DOSSIER_POLICES) if os.path.isdir(DOSSIER_POLICES) else fitz.Archive()
    for u in unites:
        for m in u.mots:
            if m.icone:
                x0, y0, x1, y1 = m.boite
                png = io.BytesIO()
                Image.fromarray(image[y0:y1, x0:x1]).save(png, "PNG")
                archive.add(png.getvalue(), f"ic{m.icone // 1000}_{m.icone % 1000}.png")

    corps = st.median(u.taille for u in unites) if unites else 10.0
    rapports: list[calque.Rapport] = []
    for u in a_poser:
        cadre = fitz.Rect(*_boite(u, [v.rect for v in unites if v is not u] + conserver + list(obstacles or []), largeur, hauteur)) * fitz.Matrix(PT, PT)
        contenu, css = _html(u, corps), _css(u)
        reste, echelle = neuve.insert_htmlbox(cadre, contenu, css=css, archive=archive, scale_low=ECHELLE_TEXTE_MIN)
        tient = reste >= 0
        if not tient:
            reste, echelle = neuve.insert_htmlbox(cadre, contenu, css=css, archive=archive, scale_low=0)
        rapports.append(calque.Rapport(page=u.page, extrait=u.texte[:40], taille_origine=round(u.taille, 1),
                                       taille=round(u.taille * echelle, 1), tient=tient))
    return rapports
