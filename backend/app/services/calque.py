"""
Calque d'un PDF à couche texte (épopée E17) : on retire le TEXTE de chaque page, on garde tout le reste (fond, images,
aplats, mise en forme) et on repose le texte traduit au même endroit.

Ce module ne traduit rien et ne parle pas à Ollama : il extrait des unités de texte (un paragraphe = des lignes
voisines de même style), puis pose les traductions que l'appelant lui donne. La traduction passe par le moteur
existant (`translation_runner._traduire_avec_controle` : cache, glossaire, contrôles) dans `calque_runner.py`.

Pièges mesurés sur Truth or Dare (20/12/2026), à ne pas redécouvrir :
  - un titre peut aussi être dessiné en TRACÉS vectoriels (faux gras, une forme par lettre) : supprimer le texte ne
    suffit pas. Seconde passe `graphics=REMOVE_IF_COVERED` avec une marge de 3 pt (0,6 pt laissait la première lettre
    de chaque titre) ;
  - les rectangles de redaction du texte restent serrés : un rectangle large emporterait le texte voisin ;
  - les polices embarquées sont des sous-ensembles sans accents : le texte est reposé avec une police système proche
    (Impact, Arial Black, Courier New, Trebuchet) quand elle existe, sinon avec les polices de base du PDF ;
  - une carte posée de biais (2° sur Truth or Dare) a un texte incliné : la mise en page se calcule dans le repère
    REDRESSÉ de la ligne, puis la pose est retournée du même angle. La boîte droite d'une ligne inclinée est gonflée
    (7 pt de trop sur 200 pt de large à 2°) : ni le regroupement ni la largeur ne doivent s'y fier ;
  - une ligne seule peut s'étendre vers la droite, jamais au-delà du prochain texte de la rangée ni du bord de
    l'aplat (carte, bandeau) qui la contient ; sinon la taille baisse, jusqu'à 50 % du corps d'origine.

Limites assumées : texte vertical reposé dans son sens, sans élargir sa boîte ni courbe, pas de texte dans une image (il reste tel quel ; pour un scan,
voir `calque_scan.py`), la graisse et la couleur sont gardées mais pas la forme exacte des lettres.
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass

import fitz

SUP = "/System/Library/Fonts/Supplemental/"
TAILLE_MIN_RELATIVE = 0.5     # on ne descend pas sous la moitié du corps d'origine
PAS_TAILLE_PT = 0.25
MARGE_TEXTE = 0.8             # rectangle de redaction du texte (vers l'extérieur) : serré
MARGE_TRACES = 3.0            # seconde passe, tracés des lettres dessinées : voir l'en-tête
INCLINAISON_MIN = 0.2         # degrés : en dessous, le texte est tenu pour droit
INCLINAISON_MAX = 30.0        # au-delà (texte vertical, à l'envers) la boîte reste celle de l'original
SEUIL_DECOR = 3               # une ligne identique répétée au moins ce nombre de fois sur la page est un décor
_PUCES = ("•", "-", "–", "▪")
FILIGRANE = re.compile(r"\(Order #\d+\)")


@dataclass
class Unite:
    """Un paragraphe de la page : ce qu'on traduit, et où on le repose."""

    page: int                       # indice de la page (à partir de 0) dans le document ouvert
    texte: str
    rects_lignes: list[fitz.Rect]
    police: str
    taille: float
    couleur: int
    centre: bool = False
    traduit: str | None = None      # None : non traduit, le texte d'origine reste en place
    angle: float = 0.0              # degrés, sens horaire à l'écran
    droits: list[fitz.Rect] | None = None   # lignes dans le repère redressé ; None : texte droit

    @property
    def lignes_droites(self) -> list[fitz.Rect]:
        return self.droits or self.rects_lignes

    @property
    def rect(self) -> fitz.Rect:
        r = fitz.Rect(self.rects_lignes[0])
        for x in self.rects_lignes[1:]:
            r |= x
        return r


@dataclass
class Rapport:
    """Ce que la pose a fait d'une unité : jamais de débordement silencieux."""

    page: int
    extrait: str
    taille_origine: float
    taille: float
    tient: bool
    polices_de_repli: bool = False


@dataclass
class _Ligne:
    texte: str
    rect: fitz.Rect
    span: dict
    bloc: int
    quad: fitz.Quad
    angle: float

    @property
    def droit(self) -> fitz.Rect:
        """La ligne dans le repère où elle est horizontale."""
        return _dans_le_repere(self.quad, self.angle) if self.angle else self.rect


# ── Extraction ────────────────────────────────────────────────────────────────

def _a_traduire(texte: str) -> bool:
    t = texte.strip()
    return bool(re.search(r"[^\W\d_]{3,}", t)) and not FILIGRANE.search(t)


def _dans_le_repere(quad: fitz.Quad, angle: float) -> fitz.Rect:
    return (quad * fitz.Matrix(-angle)).rect


def _inclinaison(direction) -> float:
    angle = math.degrees(math.atan2(direction[1], direction[0]))
    return round(angle, 2) if abs(angle) >= INCLINAISON_MIN else 0.0


def _lignes(page: fitz.Page) -> list[_Ligne]:
    sortie: list[_Ligne] = []
    for i, bloc in enumerate(page.get_text("dict")["blocks"]):
        if bloc["type"] != 0:
            continue
        for ligne in bloc["lines"]:
            spans = [s for s in ligne["spans"] if s["text"].strip()]
            if not spans:
                continue
            r = fitz.Rect(spans[0]["bbox"])
            for s in spans[1:]:
                r |= fitz.Rect(s["bbox"])
            angle = _inclinaison(ligne["dir"])
            quad = fitz.recover_line_quad(ligne, spans) if angle else r.quad
            sortie.append(_Ligne(" ".join(s["text"].strip() for s in spans), r, spans[0], i, quad, angle))
    return sortie


def _regrouper(lignes: list[_Ligne]) -> list[list[_Ligne]]:
    """Lignes → paragraphes : même style, rapprochées, pas de puce entre elles, pas de fin de phrase suivie d'une
    ligne courte (un paragraphe ne se prolonge pas sur la ligne d'après quand celle-ci est plus étroite que 80 %)."""
    groupes: list[list[_Ligne]] = []
    cur: list[_Ligne] | None = None
    largeur_max = 0.0
    apres_puce = False
    for ln in lignes:
        if ln.texte.strip() in _PUCES:
            cur, apres_puce = None, True
            continue
        if not _a_traduire(ln.texte):
            cur = None
            continue
        joint = False
        if cur and not apres_puce:
            prev = cur[-1]
            sp, ps = ln.span, prev.span
            meme_style = (round(sp["size"], 1) == round(ps["size"], 1) and sp["font"] == ps["font"]
                          and sp["color"] == ps["color"] and abs(ln.angle - prev.angle) < 0.5)
            a, b = ln.droit, prev.droit
            proche = -sp["size"] <= a.y0 - b.y1 < 0.5 * sp["size"] and a.y0 > b.y0 + 0.3 * sp["size"]
            meme_bloc = ln.bloc == prev.bloc
            fin_phrase = prev.texte.rstrip().endswith((".", "!", "?", ":", "»"))
            if meme_style and proche:
                if meme_bloc:
                    joint = not (fin_phrase and ln.texte[:1].isupper() and prev.droit.width < 0.8 * largeur_max)
                else:
                    joint = sp["size"] <= 9.5 and not ln.texte.isupper() and not fin_phrase
        if joint:
            cur.append(ln)
            largeur_max = max(largeur_max, ln.droit.width)
        else:
            cur = [ln]
            largeur_max = ln.droit.width
            groupes.append(cur)
        apres_puce = False
    return groupes


def extraire_unites(page: fitz.Page, indice_page: int | None = None) -> list[Unite]:
    """Les paragraphes traduisibles de la page. Décors répétés (bandeaux « PARANOIA ») et filigranes exclus."""
    lignes = _lignes(page)
    compte: dict[str, int] = {}
    for ln in lignes:
        compte[ln.texte] = compte.get(ln.texte, 0) + 1
    # Un décor répété (bandeau) n'est pas traduit ; mais les puces « • » se répètent aussi, et séparent les paragraphes.
    lignes = [ln for ln in lignes if compte[ln.texte] < SEUIL_DECOR or ln.texte.strip() in _PUCES]
    unites: list[Unite] = []
    for groupe in _regrouper(lignes):
        texte = " ".join(ln.texte for ln in groupe)
        texte = re.sub(r"(\w)- (\w)", r"\1\2", texte)       # césures de fin de ligne
        sp = groupe[0].span
        centre = False
        angle = groupe[0].angle
        droits = [_dans_le_repere(ln.quad, angle) for ln in groupe] if angle else None
        if len(groupe) > 1:
            centres = [r.x0 + r.width / 2 for r in droits or [ln.rect for ln in groupe]]
            bords = [r.x0 for r in droits or [ln.rect for ln in groupe]]
            centre = max(centres) - min(centres) < 3 and max(bords) - min(bords) > 3
        unites.append(Unite(page=page.number if indice_page is None else indice_page, texte=texte,
                            rects_lignes=[ln.rect for ln in groupe], police=sp["font"], taille=sp["size"],
                            couleur=sp["color"], centre=centre, angle=angle, droits=droits))
    return unites


def separer_prefixe(texte: str) -> tuple[str, str]:
    """« /// SKILLS » → (« /// », « SKILLS ») : le décor typographique de tête ne se traduit pas."""
    m = re.match(r"^([\W_]*)(.*)$", texte, re.S)
    # « ¿ » et « ¡ » appartiennent à la phrase source, pas au décor : ils ne précèdent pas la traduction.
    return m.group(1).replace("¿", "").replace("¡", ""), m.group(2)


def recomposer(unite: Unite, prefixe: str, corps_source: str, traduit: str) -> str:
    """Le texte à poser : traduction sur une seule ligne logique, en capitales si l'original l'était."""
    traduit = traduit.replace("\n", " ").strip()
    if corps_source.isupper():
        traduit = traduit.upper()
    return prefixe + traduit


# ── Polices ───────────────────────────────────────────────────────────────────

def _police(nom: str) -> tuple[str, str | None]:
    """(nom interne, fichier TTF ou None). None : police de base du PDF (Helvetica, Courier)."""
    n = nom.lower()
    gras = any(k in n for k in ("bold", "blac", "heavy"))
    ital = "italic" in n or "oblique" in n

    def _fichier(f: str) -> str | None:
        return SUP + f if os.path.exists(SUP + f) else None

    if "condensed" in n and "blac" in n:
        return "impact", _fichier("Impact.ttf")
    if "arial" in n and "blac" in n:
        return "arialblack", _fichier("Arial Black.ttf")
    if "orator" in n or "daniel" in n:
        return "couriergras", _fichier("Courier New Bold.ttf")
    suffixe = {(0, 0): "", (1, 0): " Bold", (0, 1): " Italic", (1, 1): " Bold Italic"}[(int(gras), int(ital))]
    return "treb" + suffixe.replace(" ", "").lower(), _fichier(f"Trebuchet MS{suffixe}.ttf")


_BASE14 = {"impact": "hebo", "arialblack": "hebo", "couriergras": "cobo", "trebuchetms": "helv",
           "treb": "helv", "trebbold": "hebo", "trebitalic": "heit", "trebbolditalic": "hebi"}
_TYPOGRAPHIE = {"‘": "'", "’": "'", "“": '"', "”": '"', "…": "...", "–": "-", "—": "-", " ": " ", "œ": "oe", "Œ": "OE"}


def _simplifier_pour_base14(texte: str) -> str:
    """Les polices de base n'ont pas tous les signes typographiques : on les ramène à leur forme simple."""
    return "".join(_TYPOGRAPHIE.get(c, c) for c in texte)


# ── Pose ─────────────────────────────────────────────────────────────────────

def _couleur(c: int) -> tuple[float, float, float]:
    return ((c >> 16 & 255) / 255, (c >> 8 & 255) / 255, (c & 255) / 255)


def _boite(unite: Unite, page: fitz.Page, autres: list[fitz.Quad], conteneurs: list[fitz.Rect]) -> fitz.Rect:
    """Rectangle où poser le texte, dans le repère redressé de l'unité : celui de l'original ; une ligne seule peut
    s'étendre à droite."""
    lignes = unite.lignes_droites
    rect = fitz.Rect(lignes[0])
    for r in lignes[1:]:
        rect |= r
    boite = fitz.Rect(rect)
    a_l_ecran = (unite.angle + page.rotation + 180) % 360 - 180
    if len(lignes) == 1 and not unite.centre and abs(a_l_ecran) <= INCLINAISON_MAX:
        cos, sin = math.cos(math.radians(unite.angle)), math.sin(math.radians(unite.angle))
        hauteur = (unite.rect.y0 + unite.rect.y1) / 2

        def _borne(x: float) -> float:      # abscisse de la page → abscisse du repère, à la hauteur de la ligne
            return x * cos + hauteur * sin

        # Page pivotée : les coordonnées du texte restent celles de la page non pivotée, bords compris.
        limite = (_borne(page.rect.x1 - 10) if not page.rotation
                  else _dans_le_repere((page.rect * page.derotation_matrix).quad, unite.angle).x1 - 10)
        for quad in autres:
            r2 = _dans_le_repere(quad, unite.angle)
            if r2.x0 >= rect.x1 - 1 and min(r2.y1, rect.y1) - max(r2.y0, rect.y0) > 0.4 * rect.height:
                limite = min(limite, r2.x0 - 4)
        for c in conteneurs:
            if page.rotation and c.contains(unite.rect):
                limite = min(limite, _dans_le_repere(c.quad, unite.angle).x1 - 6)
                break
            if c.contains(unite.rect):
                # le bord d'une carte inclinée rentre d'autant que sa boîte droite est haute
                limite = min(limite, _borne(c.x1 - 6 - c.height * abs(sin)))
                break
        boite.x1 = max(rect.x1, limite)
    boite.y1 += 1.5
    return boite


def appliquer(page: fitz.Page, unites: list[Unite]) -> list[Rapport]:
    """
    Retire le texte des unités traduites (et leurs tracés de lettres) puis pose la traduction. Une unité sans
    traduction n'est pas touchée : son texte d'origine reste lisible.
    """
    a_poser = [u for u in unites if u.traduit]
    if not a_poser:
        return []
    # Obstacles : TOUT le texte de la page (numéros de page compris), relevé avant que la redaction n'en retire une partie.
    toutes_les_lignes = _lignes(page)
    conteneurs = sorted((d["rect"] for d in page.get_drawings() if d.get("fill") and d["rect"].get_area() < 0.6 * page.rect.get_area()),
                        key=lambda r: r.get_area())

    # 1) texte : une application par unité, rectangles serrés, ni images ni dessins touchés
    for u in a_poser:
        for r in u.rects_lignes:
            page.add_redact_annot(r + (-MARGE_TEXTE, -MARGE_TEXTE, MARGE_TEXTE, MARGE_TEXTE), fill=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE)
    # 2) lettres dessinées en tracés
    for u in a_poser:
        for r in u.rects_lignes:
            page.add_redact_annot(r + (-MARGE_TRACES, -MARGE_TRACES, MARGE_TRACES, MARGE_TRACES), fill=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                              text=fitz.PDF_REDACT_TEXT_NONE)

    rapports: list[Rapport] = []
    for u in a_poser:
        nom, fichier = _police(u.police)
        texte = u.traduit
        if fichier is None:
            nom = _BASE14.get(nom, "helv")
            texte = _simplifier_pour_base14(texte)
        options = {"fontname": nom} | ({"fontfile": fichier} if fichier else {})
        if u.angle:     # la boîte est calculée droite, puis retournée de l'angle d'origine
            options["morph"] = (fitz.Point(0, 0), fitz.Matrix(-u.angle))
        boite = _boite(u, page, [ln.quad for ln in toutes_les_lignes if ln.rect not in u.rects_lignes], conteneurs)
        align = fitz.TEXT_ALIGN_CENTER if u.centre else fitz.TEXT_ALIGN_LEFT
        taille, tient = u.taille, False
        while taille >= u.taille * TAILLE_MIN_RELATIVE:
            if page.insert_textbox(boite + (0, -0.5, 0, 0), texte, fontsize=taille, color=_couleur(u.couleur),
                                   align=align, **options) >= 0:
                tient = True
                break
            taille -= PAS_TAILLE_PT
        if not tient:
            # Dernier recours : poser quand même (déborde vers le bas), et le DIRE dans le rapport.
            bas = fitz.Rect(boite)
            bas.y1 += 60
            page.insert_textbox(bas, texte, fontsize=u.taille * TAILLE_MIN_RELATIVE, color=_couleur(u.couleur),
                                align=align, **options)
            taille = u.taille * TAILLE_MIN_RELATIVE
        rapports.append(Rapport(page=u.page, extrait=u.texte[:40], taille_origine=round(u.taille, 1),
                                taille=round(taille, 1), tient=tient, polices_de_repli=fichier is None))
    return rapports
