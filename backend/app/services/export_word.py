"""
Export Word (`<traduction>_mise_en_page.docx`) d'un document traduit.

Même lecture et même rendu Markdown que les exports PDF et HTML (services/export_document.py) : le HTML sûr produit
par `markdown_en_html` est relu ici et transcrit en OOXML, avec la bibliothèque standard seulement (un .docx est une
archive ZIP de fichiers XML). Le texte est recomposé, pas replacé : les styles Word (titres, listes, tableaux) restent
modifiables.
"""

from __future__ import annotations

import io
import os
import re
import zipfile
from html.parser import HTMLParser
from xml.sax.saxutils import escape, quoteattr

import pymupdf
from PIL import Image

from app.services import export_document as ed
from app.services.persistance import ecrire_binaire_atomique

# Caractères interdits en XML 1.0 : un seul suffit à rendre le fichier illisible par Word.
_INTERDITS = re.compile("[^\t\n\r\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")
# Largeur utile d'une page A4 à marges de 2 cm, en EMU (914 400 par pouce).
LARGEUR_UTILE_EMU = 6_120_000
_EMU_PAR_PIXEL = 9525   # à 96 points par pouce
_TITRES = {"h1": "Title", "h2": "Heading1", "h3": "Heading2", "h4": "Heading3", "h5": "Heading4"}
_MARQUES = {"strong": "<w:b/>", "b": "<w:b/>", "em": "<w:i/>", "i": "<w:i/>", "del": "<w:strike/>",
            "sup": '<w:vertAlign w:val="superscript"/>', "sub": '<w:vertAlign w:val="subscript"/>',
            "code": '<w:rStyle w:val="Code"/>', "a": '<w:rStyle w:val="Hyperlink"/>'}
_MONO = '<w:rFonts w:ascii="Courier New" w:hAnsi="Courier New" w:cs="Courier New"/>'
# Ordre imposé par le schéma OOXML dans <w:rPr>.
_ORDRE = ("<w:rStyle", "<w:rFonts", "<w:b/>", "<w:i/>", "<w:strike/>", "<w:vertAlign")


def chemin_sortie(chemin_traduit: str) -> str:
    return f"{os.path.splitext(chemin_traduit)[0]}_mise_en_page.docx"


def _xml(texte: str) -> str:
    return escape(_INTERDITS.sub("", texte))


class _Document(HTMLParser):
    """HTML d'`markdown_en_html` → corps OOXML. Le jeu de balises est fermé : voir export_document."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocs: list[str] = []
        self.runs: list[str] = []
        self.marques: list[str] = []
        self.style: str | None = None
        self.listes: list[str] = []          # "ul" / "ol"
        self.numeros: list[int] = []         # numId de chaque liste numérotée
        self.departs: list[int] = []         # son premier numéro
        self.retrait = 0
        self.dans_pre = False
        self.rangees: list[list[str]] | None = None
        self.cellule: list[str] | None = None
        self.medias: list[tuple[str, str, bytes]] = []   # (identifiant de relation, nom, octets)
        self.liens: list[tuple[str, str]] = []
        self.lien_ouvert = False
        self.ombre = False

    # ── paragraphes et fragments ──
    def _run(self, texte: str) -> None:
        # Une seule propriété de chaque sorte dans <w:rPr>, sinon Word refuse le fichier : la dernière ouverte gagne.
        props = {next(p for p in _ORDRE if _MARQUES[m].startswith(p)): _MARQUES[m] for m in self.marques}
        if "a" in self.marques and "code" in self.marques:   # du code dans un lien : style du lien, police du code
            props["<w:rStyle"], props["<w:rFonts"] = _MARQUES["a"], _MONO
        marques = [props[p] for p in _ORDRE if p in props]
        rpr = f"<w:rPr>{''.join(marques)}</w:rPr>" if marques else ""
        for i, ligne in enumerate(texte.split("\n")):
            if i:
                self.runs.append("<w:r><w:br/></w:r>")
            if ligne:
                self.runs.append(f'<w:r>{rpr}<w:t xml:space="preserve">{_xml(ligne)}</w:t></w:r>')

    def _fermer_paragraphe(self, meme_vide: bool = False) -> None:
        if not self.runs and not meme_vide:
            self.style = None
            return
        proprietes = f'<w:pStyle w:val="{self.style}"/>' if self.style else ""
        if self.listes and self.style == "ListParagraph":
            niveau = min(len(self.listes) - 1 + self.retrait, 8)
            num = self.numeros[-1] if self.listes[-1] == "ol" else 1
            proprietes += f'<w:numPr><w:ilvl w:val="{niveau}"/><w:numId w:val="{num}"/></w:numPr>'
        if self.ombre:
            proprietes += '<w:shd w:val="clear" w:color="auto" w:fill="FBE3B4"/>'
        ppr = f"<w:pPr>{proprietes}</w:pPr>" if proprietes else ""
        paragraphe = f"<w:p>{ppr}{''.join(self.runs)}</w:p>"
        (self.cellule if self.cellule is not None else self.blocs).append(paragraphe)
        self.runs, self.style, self.ombre = [], None, False

    def _fermer_bloc(self) -> None:
        """Fin de bloc : une balise laissée ouverte dans le texte (<b>, <sup>…) ne contamine pas la suite."""
        if self.lien_ouvert:
            self.runs.append("</w:hyperlink>")
            self.lien_ouvert = False
        self._fermer_paragraphe()
        self.marques.clear()

    def saut_de_page(self) -> None:
        self.blocs.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')

    def paragraphe(self, texte: str, style: str) -> None:
        self.style = style
        self._run(texte)
        self._fermer_paragraphe()

    # ── balises ──
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag in _TITRES:
            self._fermer_paragraphe()
            self.style = _TITRES[tag]
        elif tag == "p":
            self._fermer_paragraphe()
            classe = a.get("class", "")
            self.ombre = classe == "non-traduit"
            self.style = self.style or ("Quote" if self._citation else None)
        elif tag == "blockquote":
            self._citation = True
        elif tag in ("ul", "ol"):
            self._fermer_paragraphe()
            self.listes.append(tag)
            if tag == "ol":
                self.numeros.append(len(self.numeros) + 2)   # 1 = les puces
                self.departs.append(int(a.get("start") or 1))
        elif tag == "li":
            self._fermer_paragraphe()
            self.style = "ListParagraph"
            m = re.search(r"margin-left:([\d.]+)em", a.get("style", ""))
            self.retrait = round(float(m.group(1)) / 1.2) if m else 0
        elif tag == "pre":
            self._fermer_paragraphe()
            self.dans_pre, self.style = True, "CodeBloc"
        elif tag == "code" and self.dans_pre:
            return
        elif tag == "br":
            self.runs.append("<w:r><w:br/></w:r>")
        elif tag == "hr":
            self._fermer_paragraphe()
            self.blocs.append('<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="4" w:color="BBBBBB"/></w:pBdr>'
                              "</w:pPr></w:p>")
        elif tag == "table":
            self._fermer_paragraphe()
            self.rangees = []
        elif tag == "tr" and self.rangees is not None:
            self.rangees.append([])
        elif tag in ("td", "th"):
            self.cellule = []
            if tag == "th":
                self.marques.append("strong")
        elif tag == "figcaption":
            self._fermer_paragraphe()
            self.style = "Caption"
        elif tag == "img":
            self._image(a.get("src", ""), a.get("alt", ""))
        elif tag == "a":
            cible = a.get("href", "")
            if re.match(r"(https?://|mailto:)", cible, re.IGNORECASE):
                rid = f"rIdL{len(self.liens) + 1}"
                self.liens.append((rid, cible))
                self.runs.append(f'<w:hyperlink r:id="{rid}">')
                self.lien_ouvert = True
                self.marques.append("a")
        elif tag in _MARQUES:
            self.marques.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in _TITRES or tag in ("p", "li", "figcaption"):
            self._fermer_bloc()
        elif tag == "blockquote":
            self._citation = False
        elif tag in ("ul", "ol") and self.listes:
            self.listes.pop()
        elif tag == "pre":
            self._fermer_paragraphe()
            self.dans_pre = False
        elif tag == "code" and self.dans_pre:
            return
        elif tag in ("td", "th") and self.cellule is not None:
            self._fermer_bloc()
            if self.rangees:
                self.rangees[-1].append("".join(self.cellule) or "<w:p/>")
            self.cellule = None
        elif tag == "table":
            self._table()
        elif tag == "a":
            if self.lien_ouvert:
                self.runs.append("</w:hyperlink>")
                self.lien_ouvert = False
                self.marques.remove("a")
        elif tag in _MARQUES and tag in self.marques:
            self.marques.remove(tag)

    def handle_data(self, data: str) -> None:
        if not self.dans_pre:
            data = data.replace("\n", " ")
            # Entre deux blocs, le HTML n'a que des sauts de ligne : pas un paragraphe.
            if not data.strip() and not self.runs:
                return
        self._run(data)

    _citation = False

    # ── tableaux et images ──
    def _table(self) -> None:
        rangees, self.rangees = [r for r in (self.rangees or []) if r], None
        if not rangees:
            return
        colonnes = max(len(r) for r in rangees)
        largeur = 9638 // colonnes   # 17 cm en vingtièmes de point
        lignes = "".join(
            "<w:tr>" + "".join(f'<w:tc><w:tcPr><w:tcW w:w="{largeur}" w:type="dxa"/></w:tcPr>{c}</w:tc>'
                               for c in r + ["<w:p/>"] * (colonnes - len(r))) + "</w:tr>"
            for r in rangees)
        grille = f'<w:gridCol w:w="{largeur}"/>' * colonnes
        self.blocs.append(f'<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblW w:w="0" w:type="auto"/></w:tblPr>'
                          f"<w:tblGrid>{grille}</w:tblGrid>{lignes}</w:tbl><w:p/>")

    def _image(self, chemin: str, alt: str) -> None:
        try:
            extension = os.path.splitext(chemin)[1].lower().lstrip(".")
            if extension in ("png", "jpg", "jpeg"):
                image = pymupdf.Pixmap(chemin)
                largeur, hauteur = image.width, image.height
                with open(chemin, "rb") as f:
                    octets = f.read()
            else:   # webp, gif… : Word ne les lit pas tous, et PyMuPDF ne lit pas le webp
                with Image.open(chemin) as source:
                    largeur, hauteur = source.size
                    tampon = io.BytesIO()
                    source.convert("RGBA").save(tampon, "PNG")
                octets, extension = tampon.getvalue(), "png"
        except Exception:  # noqa: BLE001 — image illisible : le document sort quand même, et le dit
            self.paragraphe(f"[image illisible : {os.path.basename(chemin)}]", "Caption")
            return
        n = len(self.medias) + 1
        rid, nom = f"rIdI{n}", f"image{n}.{extension}"
        self.medias.append((rid, nom, octets))
        cx = min(largeur * _EMU_PAR_PIXEL, LARGEUR_UTILE_EMU)
        cy = round(cx * hauteur / largeur)
        self.runs.append(
            f'<w:r><w:drawing><wp:inline><wp:extent cx="{cx}" cy="{cy}"/>'
            f'<wp:docPr id="{n}" name="{nom}" descr={quoteattr(_INTERDITS.sub("", alt))}/>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic>'
            f'<pic:nvPicPr><pic:cNvPr id="{n}" name="{nom}"/><pic:cNvPicPr/></pic:nvPicPr>'
            f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic>'
            "</wp:inline></w:drawing></w:r>")
        self._fermer_paragraphe()


# ── Parties fixes de l'archive ───────────────────────────────────────────────

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_ENTETE = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_TYPES = (_ENTETE + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>'
          '<Default Extension="jpg" ContentType="image/jpeg"/><Default Extension="jpeg" ContentType="image/jpeg"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
          '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
          '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
          "</Types>")
_RELS = (_ENTETE + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
         f'<Relationship Id="rId1" Type="{_R}/officeDocument" Target="word/document.xml"/>'
         '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
         "</Relationships>")


def _style(ident: str, nom: str, paragraphe: str = "", texte: str = "", genre: str = "paragraph") -> str:
    base = '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/>' if genre == "paragraph" and ident != "Normal" else ""
    return (f'<w:style w:type="{genre}" w:styleId="{ident}"><w:name w:val="{nom}"/>{base}<w:qFormat/>'
            + (f"<w:pPr>{paragraphe}</w:pPr>" if paragraphe else "")
            + (f"<w:rPr>{texte}</w:rPr>" if texte else "") + "</w:style>")


def _styles() -> str:
    def titre(n: int, taille: int, couleur: str) -> str:
        return _style(f"Heading{n}", f"heading {n}",
                      f'<w:keepNext/><w:spacing w:before="240" w:after="120"/><w:outlineLvl w:val="{n - 1}"/>',
                      f'<w:b/><w:color w:val="{couleur}"/><w:sz w:val="{taille}"/>')
    mono = '<w:rFonts w:ascii="Courier New" w:hAnsi="Courier New" w:cs="Courier New"/>'
    bords = "".join(f'<w:{c} w:val="single" w:sz="4" w:color="BBBBBB"/>'
                    for c in ("top", "left", "bottom", "right", "insideH", "insideV"))
    return (_ENTETE + f'<w:styles xmlns:w="{_W}">'
            '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Georgia" w:hAnsi="Georgia" w:cs="Georgia"/>'
            '<w:sz w:val="21"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="100" w:line="276" '
            'w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
            + _style("Normal", "Normal")
            + _style("Title", "Title", '<w:jc w:val="center"/>', '<w:sz w:val="44"/>')
            + titre(1, 34, "0F5C5A") + titre(2, 26, "0F5C5A") + titre(3, 23, "1A1A1A") + titre(4, 21, "1A1A1A")
            + _style("Quote", "Quote", '<w:ind w:left="567"/>', '<w:color w:val="444444"/>')
            + _style("Caption", "caption", '<w:jc w:val="center"/>', '<w:color w:val="666666"/><w:sz w:val="17"/>')
            + _style("ListParagraph", "List Paragraph", '<w:spacing w:after="40"/>')
            + _style("CodeBloc", "Code Block", '<w:shd w:val="clear" w:color="auto" w:fill="F2F2F2"/>',
                     mono + '<w:sz w:val="17"/>')
            + _style("Code", "Code", texte=mono + '<w:sz w:val="18"/>', genre="character")
            + _style("Hyperlink", "Hyperlink", texte='<w:color w:val="0F5C5A"/><w:u w:val="single"/>',
                     genre="character")
            + f'<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/><w:tblPr>'
              f"<w:tblBorders>{bords}</w:tblBorders></w:tblPr></w:style></w:styles>")


def _numerotation(numeros: list[int], departs: list[int]) -> str:
    def niveaux(fmt: str) -> str:
        return "".join(
            f'<w:lvl w:ilvl="{n}"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/>'
            f'<w:lvlText w:val="{"•" if fmt == "bullet" else f"%{n + 1}."}"/>'
            f'<w:pPr><w:ind w:left="{720 + 360 * n}" w:hanging="360"/></w:pPr></w:lvl>' for n in range(9))
    # Chaque liste numérotée a son instance, sinon Word continue la numérotation de la précédente.
    instances = "".join(
        f'<w:num w:numId="{i}"><w:abstractNumId w:val="1"/>'
        + "".join(f'<w:lvlOverride w:ilvl="{n}"><w:startOverride w:val="{d}"/></w:lvlOverride>' for n in range(9))
        + "</w:num>" for i, d in zip(numeros, departs))
    return (_ENTETE + f'<w:numbering xmlns:w="{_W}">'
            f'<w:abstractNum w:abstractNumId="0">{niveaux("bullet")}</w:abstractNum>'
            f'<w:abstractNum w:abstractNumId="1">{niveaux("decimal")}</w:abstractNum>'
            f'<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>{instances}</w:numbering>')


def generer_docx(chemin_traduit: str, titre: str | None = None) -> dict:
    """Écrit `<traduction>_mise_en_page.docx`. Retourne {chemin, mode, chapitres, illustrations}."""
    doc = ed.lire_document(chemin_traduit, avec_source=False)
    dossier = os.path.dirname(chemin_traduit)
    titre = titre or os.path.basename(os.path.splitext(chemin_traduit)[0])

    def image(relatif: str) -> str | None:
        chemin = ed._chemin_image(dossier, relatif)   # même garde : jamais hors du dossier de la traduction
        return f"src={quoteattr(chemin)}" if chemin else None

    word = _Document()
    word.paragraphe(titre, "Title")
    meta = " · ".join(x for x in [
        f"{doc['langue_source']} → {doc['langue_cible']}" if doc["langue_source"] and doc["langue_cible"] else "",
        f"modèle {doc['modele']}" if doc["modele"] else "",
    ] if x)
    if meta:
        word.paragraphe(meta, "Caption")
    nb_chapitres = 0
    for c in doc["chapitres"]:
        md = c.get("contenu") or ""
        if not ed._a_du_texte(md):
            continue
        titre_c = ed._titre_chapitre(c)
        corps, _ = ed.markdown_en_html(md, image, f"c{c['index']}", None, titre_c)
        figures, _ = ed.figures_scenes(chemin_traduit, c["index"], image)
        word.saut_de_page()
        word.paragraphe(titre_c, "Heading1")
        word.feed(corps + figures)
        word._fermer_bloc()
        nb_chapitres += 1
    if not nb_chapitres:
        raise ed.ExportImpossible("Aucun chapitre traduit n'a de texte : rien à exporter.")

    espaces = (f'xmlns:w="{_W}" xmlns:r="{_R}" '
               'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
               'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
               'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"')
    document = (_ENTETE + f"<w:document {espaces}><w:body>{''.join(word.blocs)}"
                '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" '
                'w:left="1134" w:header="567" w:footer="567" w:gutter="0"/></w:sectPr></w:body></w:document>')
    relations = (
        _ENTETE + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{_R}/styles" Target="styles.xml"/>'
        f'<Relationship Id="rId2" Type="{_R}/numbering" Target="numbering.xml"/>'
        + "".join(f'<Relationship Id="{rid}" Type="{_R}/image" Target="media/{nom}"/>' for rid, nom, _ in word.medias)
        + "".join(f'<Relationship Id="{rid}" Type="{_R}/hyperlink" Target={quoteattr(_INTERDITS.sub("", cible))} '
                  'TargetMode="External"/>' for rid, cible in word.liens)
        + "</Relationships>")
    fiche = (_ENTETE + '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
             f'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{_xml(titre)}</dc:title>'
             "<dc:creator>Traducteur PDF (toledo)</dc:creator></cp:coreProperties>")

    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as z:
        for nom, contenu in (("[Content_Types].xml", _TYPES), ("_rels/.rels", _RELS), ("word/document.xml", document),
                             ("word/_rels/document.xml.rels", relations), ("word/styles.xml", _styles()),
                             ("word/numbering.xml", _numerotation(word.numeros, word.departs)), ("docProps/core.xml", fiche)):
            z.writestr(nom, contenu)
        for _, nom, octets in word.medias:
            z.writestr(f"word/media/{nom}", octets)
    chemin = chemin_sortie(chemin_traduit)
    ecrire_binaire_atomique(chemin, tampon.getvalue())
    return {"chemin": chemin, "mode": "document", "chapitres": nb_chapitres, "illustrations": len(word.medias)}
