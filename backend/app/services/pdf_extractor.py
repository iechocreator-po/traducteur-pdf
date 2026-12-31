"""
Service d'extraction de contenu PDF.
Logique pure, sans dépendance à une interface ou à Ollama — facile à tester.
"""

import base64
import os
import re
import shutil
import subprocess

import pdfplumber
import pymupdf4llm

from app.services.balises import dossier_images as _dossier_images
from app.config.feature_flags import est_active


def extraire_texte(chemin_pdf: str, extracteur: str = "pymupdf4llm") -> str:
    """Extrait tout le texte d'un PDF en utilisant l'extracteur choisi."""
    if extracteur == "pymupdf4llm":
        return _extraire_avec_pymupdf4llm(chemin_pdf)
    if extracteur == "marker":
        return _extraire_avec_marker(chemin_pdf)
    if extracteur == "tesseract":
        return _extraire_avec_tesseract(chemin_pdf)
    if extracteur in ("llamaparse", "unstructured"):
        raise NotImplementedError(
            f"L'extracteur '{extracteur}' n'est pas encore implémenté."
        )
    raise ValueError(f"Extracteur inconnu : '{extracteur}'")


_RE_IMAGE_BASE64 = re.compile(r"!\[([^\]]*)\]\(data:image/(\w+);base64,([A-Za-z0-9+/=]+)\)")

# pymupdf4llm essaie d'extraire le texte natif présent DANS une zone image
# (utile pour un schéma légendé) et l'entoure de ces marqueurs — déjà présent
# aujourd'hui (flag off compris, force_text=True par défaut dans la librairie),
# mais invisible tant qu'aucune UI n'affichait le Markdown brut. Visible
# seulement quand l'image elle-même n'a pas pu être capturée (zone vide au
# rendu) : sans nettoyage, ce marqueur fuit tel quel jusque dans le document
# traduit et l'export HTML.
_RE_TEXTE_IMAGE = re.compile(
    r"<!-- Start of picture text -->\n?(.*?)<!-- End of picture text -->\n?",
    re.DOTALL,
)


def _nettoyer_texte_image(m: re.Match) -> str:
    morceaux = [p.strip() for p in m.group(1).split("<br>") if p.strip()]
    return ", ".join(morceaux) + "\n\n" if morceaux else ""


def _mode_ocr_jamais():
    """
    Interdit à pymupdf4llm de faire de l'OCR (voir _extraire_avec_pymupdf4llm).

    Importé paresseusement et de façon défensive : `OCRMode` vit dans un module
    interne de la librairie, dont le chemin peut changer d'une version à l'autre.
    En cas d'absence, on retourne None et l'appelant n'envoie tout simplement pas
    le paramètre — comportement d'origine, jamais un plantage.
    """
    try:
        from pymupdf4llm.helpers.document_layout import OCRMode
        return OCRMode.NEVER
    except Exception:
        return None


def _extraire_avec_pymupdf4llm(chemin_pdf: str) -> str:
    """
    Convertit un PDF en Markdown avec pymupdf4llm.

    ⚠️ `use_ocr=OCRMode.NEVER` EST OBLIGATOIRE, et ce n'est pas un détail de
    performance (bug trouvé le 30/7/2026). Depuis pymupdf4llm 1.28, la librairie
    active Tesseract TOUTE SEULE dès qu'elle en détecte l'installation
    (`select_ocr_function` teste `pymupdf.get_tessdata()`, qui trouve le dossier
    Homebrew même sans TESSDATA_PREFIX). Sur une page contenant une figure, elle
    décide alors d'OCR-iser la page et **remplace le vrai texte par le résultat
    de l'OCR**. Mesuré sur Chapter 9 :

        page 4  — texte réel : 1 495 caractères (« …the famous mathematician
                  Leonhard Euler, the field of graph theory was born… »)
                  avec OCR    :   148 caractères (« Map of K6nigsberg As a graph
                  35 ®—2 = @ … »)

    Une page entière du livre disparaissait donc de la traduction, remplacée par
    du charabia — silencieusement, et d'autant plus insidieusement que Tesseract
    est documenté chez nous comme un extracteur SÉPARÉ et explicite, à choisir
    pour les PDF scannés. Le garde s'applique aux DEUX chemins (flag actif ou
    non) : c'est une perte de contenu, pas une option d'affichage.

    Extraction des images : on n'utilise NI `write_images=True` (sa propre
    écriture construit le chemin depuis un nom assaini mais sauvegarde sous le
    nom d'origine — un PDF dont le nom contient un espace fait planter
    l'extraction, bug vérifié dans pymupdf4llm/helpers/utils.py:md_path), NI
    `embed_images=True` : les images embarquées sont des rognures produites par
    l'analyse de mise en page, pas les figures du document. Sur Chapter 9 elles
    donnaient un panneau de figure tronqué et un simple fragment de texte
    (« An example hub ») pris pour une image, tandis que la figure 20 (carte de
    Königsberg) n'était jamais extraite.

    On lit donc les images RÉELLEMENT embarquées dans le PDF avec PyMuPDF
    (`page.get_images` + `extract_image`), qui rend les deux figures complètes et
    à leur résolution d'origine (500×271 et 500×257).
    """
    mode_ocr = _mode_ocr_jamais()
    options = {"use_ocr": mode_ocr} if mode_ocr is not None else {}

    # Pages de table des matières : pymupdf4llm les fusionne en paragraphes et en faux tableaux
    # (voir services/table_matieres.py). Sans TdM repérée, le chemin d'origine reste intact.
    pages_tdm = _pages_tdm(chemin_pdf)

    if not est_active("extraction_images_pdf"):
        if not pages_tdm:
            return pymupdf4llm.to_markdown(chemin_pdf, **options)
        # Concaténer les pages découpées redonne exactement la sortie d'un seul appel
        # (vérifié sur pymupdf4llm 1.28) : seules les pages de TdM changent.
        pages = pymupdf4llm.to_markdown(chemin_pdf, page_chunks=True, **options)
        return "".join(_texte_page(p) for p in _remplacer_pages_tdm(pages, chemin_pdf, pages_tdm))

    pages = pymupdf4llm.to_markdown(
        chemin_pdf, page_chunks=True, ignore_images=True, **options
    )
    pages = _remplacer_pages_tdm(pages, chemin_pdf, pages_tdm)
    texte = _assembler_pages_avec_images(pages, chemin_pdf)
    # Filet : sans OCR il ne devrait plus y avoir de « picture text », mais le
    # nettoyage reste inoffensif et protège les documents déjà convertis.
    return _RE_TEXTE_IMAGE.sub(_nettoyer_texte_image, texte)


def _texte_page(page_md) -> str:
    return page_md.get("text", "") if isinstance(page_md, dict) else str(page_md)


def _pages_tdm(chemin_pdf: str) -> list[int]:
    """Pages (base 0) de la table des matières imprimée ; [] en cas de doute ou d'erreur."""
    import pymupdf
    from app.services.table_matieres import pages_table_matieres
    try:
        with pymupdf.open(chemin_pdf) as doc:
            return pages_table_matieres(doc)
    except Exception:
        return []


def _remplacer_pages_tdm(pages: list, chemin_pdf: str, pages_tdm: list[int]) -> list:
    """
    Remplace le Markdown des pages de TdM par leur rendu ligne par ligne. La table ENTIÈRE est écrite à
    la place de sa première page et les suivantes sont vidées : un saut de page ne doit pas ouvrir de
    paragraphe (voir table_matieres.rendre_table — le retrait de tête serait perdu à la traduction).
    """
    pages_tdm = [n for n in pages_tdm if n < len(pages)]
    if not pages_tdm:
        return pages
    import pymupdf
    from app.services.table_matieres import rendre_table, titre_markdown_de
    resultat = list(pages)

    def remplacer(numero: int, texte: str) -> None:
        resultat[numero] = {**resultat[numero], "text": texte} if isinstance(resultat[numero], dict) else texte

    with pymupdf.open(chemin_pdf) as doc:
        pages_tdm = [n for n in pages_tdm if n < len(doc)]
        if not pages_tdm:
            return pages
        titre = titre_markdown_de(_texte_page(resultat[pages_tdm[0]]))
        remplacer(pages_tdm[0], rendre_table(doc, pages_tdm, titre))
        for numero in pages_tdm[1:]:
            remplacer(numero, "")
    return resultat


def _assembler_pages_avec_images(pages: list[dict], chemin_pdf: str) -> str:
    """
    Recolle le Markdown page par page en insérant, à la fin de chaque page, les
    images réellement embarquées dans cette page du PDF.

    Placer les tags en fin de page plutôt qu'à leur position typographique exacte
    est un choix assumé : le texte d'une figure et son ancrage visuel ne sont pas
    représentables fidèlement en Markdown, et une image rattachée à SA page reste
    juste à la lecture comme à la traduction (le découpage en morceaux respecte
    les paragraphes, donc le tag reste collé à son contexte).
    """
    import pymupdf

    base, _ = os.path.splitext(chemin_pdf)
    dossier_images = _dossier_images(chemin_pdf)
    nom_dossier = os.path.basename(dossier_images)

    morceaux = []
    compteur = 0
    with pymupdf.open(chemin_pdf) as doc:
        for numero, page_md in enumerate(pages):
            texte = page_md.get("text", "") if isinstance(page_md, dict) else str(page_md)
            morceaux.append(texte)

            if numero >= len(doc):
                continue
            for info_image in doc[numero].get_images(full=True):
                try:
                    image = doc.extract_image(info_image[0])
                except Exception:
                    continue  # image illisible : on garde le texte, on saute l'image
                os.makedirs(dossier_images, exist_ok=True)
                nom_fichier = f"img-{compteur}.{image['ext']}"
                compteur += 1
                with open(os.path.join(dossier_images, nom_fichier), "wb") as f:
                    f.write(image["image"])
                morceaux.append(f"\n![]({nom_dossier}/{nom_fichier})\n")

    return "\n".join(morceaux)


def _ecrire_images_embarquees(texte: str, chemin_pdf: str) -> str:
    """Remplace chaque image base64 embarquée par pymupdf4llm par un fichier
    écrit dans <base>_images/, référencé par un chemin relatif court."""
    base, _ = os.path.splitext(chemin_pdf)
    dossier_images = _dossier_images(chemin_pdf)
    nom_dossier = os.path.basename(dossier_images)
    compteur = {"n": 0}

    def _remplacer(m: re.Match) -> str:
        alt, extension, donnees_b64 = m.group(1), m.group(2), m.group(3)
        os.makedirs(dossier_images, exist_ok=True)
        nom_fichier = f"img-{compteur['n']}.{extension}"
        compteur["n"] += 1
        with open(os.path.join(dossier_images, nom_fichier), "wb") as f:
            f.write(base64.b64decode(donnees_b64))
        return f"![{alt}]({nom_dossier}/{nom_fichier})"

    return _RE_IMAGE_BASE64.sub(_remplacer, texte)


_MARKER_CONVERTER = None


def _obtenir_marker_converter():
    """Charge le convertisseur Marker (et ses modèles) une seule fois, à la demande."""
    global _MARKER_CONVERTER
    if _MARKER_CONVERTER is None:
        from marker.converters.pdf import PdfConverter
        from marker.models import create_model_dict

        _MARKER_CONVERTER = PdfConverter(artifact_dict=create_model_dict())
    return _MARKER_CONVERTER


def _extraire_avec_marker(chemin_pdf: str) -> str:
    """
    Convertit un PDF en Markdown avec la librairie Marker.
    Marker retourne aussi un dict d'images (3e valeur, ignorée ci-dessous) —
    contrairement à Tesseract, ce n'est pas une limite technique mais un choix
    de portée délibéré : l'extraction d'images (flag "extraction_images_pdf")
    ne couvre pour l'instant que l'extracteur pymupdf4llm.
    """
    from marker.output import text_from_rendered

    converter = _obtenir_marker_converter()
    rendered = converter(chemin_pdf)
    texte, _, _ = text_from_rendered(rendered)
    return texte


def tesseract_disponible() -> bool:
    """Vrai si le binaire tesseract est installé sur la machine."""
    return shutil.which("tesseract") is not None


def _langues_tesseract() -> str:
    """
    Croise les langues de l'app (anglais/français/espagnol) avec les modèles
    Tesseract réellement installés. Retourne une spec du type « eng+fra ».
    """
    try:
        res = subprocess.run(
            ["tesseract", "--list-langs"],
            capture_output=True, text=True, timeout=10,
        )
        installees = set(res.stdout.strip().splitlines()[1:])
    except Exception:
        return "eng"
    souhaitees = [langue for langue in ("eng", "fra", "spa") if langue in installees]
    return "+".join(souhaitees) or "eng"


def _extraire_avec_tesseract(chemin_pdf: str, dpi: int = 300) -> str:
    """
    OCR page par page : rendu de chaque page en image (PyMuPDF) puis
    reconnaissance par le binaire tesseract. À utiliser pour les PDF sans
    couche texte exploitable (scans, exports Aperçu à police corrompue).
    Une page photographiée de biais est d'abord redressée (même mesure que le Scan multi-colonnes) : sinon chaque
    ligne lue par Tesseract traverse plusieurs lignes du texte.
    """
    if not tesseract_disponible():
        raise RuntimeError(
            "Tesseract n'est pas installé. Installe-le avec : brew install tesseract"
        )
    import io

    import fitz
    from PIL import Image

    from app.services.scan_colonnes import redresser

    langues = _langues_tesseract()
    pages_texte = []
    with fitz.open(chemin_pdf) as doc:
        for i, page in enumerate(doc):
            pix = page.get_pixmap(dpi=dpi, colorspace="rgb", alpha=False)
            image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            redressee = redresser(image, dpi)
            if redressee is image:
                png = pix.tobytes("png")    # page droite : octets inchangés
            else:
                tampon = io.BytesIO()
                redressee.save(tampon, format="PNG")
                png = tampon.getvalue()
            res = subprocess.run(
                ["tesseract", "stdin", "stdout", "-l", langues],
                input=png,
                capture_output=True,
                timeout=300,
            )
            if res.returncode != 0:
                erreur = res.stderr.decode("utf-8", errors="replace")[:200]
                raise RuntimeError(f"Échec OCR de la page {i + 1} : {erreur}")
            pages_texte.append(res.stdout.decode("utf-8", errors="replace").strip())
    return "\n\n".join(pages_texte)


def extraire_urls(chemin_pdf: str) -> list[str]:
    """
    Extrait les URLs présentes dans les annotations de liens du PDF
    (liens cliquables), indépendamment du texte brut.
    """
    urls = []
    with pdfplumber.open(chemin_pdf) as pdf:
        for page in pdf.pages:
            annotations = page.annots or []
            for annot in annotations:
                uri = annot.get("uri")
                if uri:
                    urls.append(uri)
    return urls


def _est_tag_image(ligne: str) -> bool:
    """Vrai si la ligne est un tag Markdown d'image ![alt](chemin), seule sur sa ligne."""
    return bool(re.match(r"^!\[.*\]\(.*\)\s*$", ligne.strip()))


def _paragraphes_insecables(bloc: str) -> list[str]:
    """Paragraphes d'un bloc (séparés par une ligne vide), un bloc de code fencé comptant pour UN paragraphe même
    s'il contient des lignes vides. Un tableau n'a pas de ligne vide : il est déjà un seul paragraphe."""
    morceaux: list[str] = []
    courant: list[str] = []
    dans_code = False
    for paragraphe in bloc.split("\n\n"):
        courant.append(paragraphe)
        for ligne in paragraphe.splitlines():
            if ligne.strip().startswith("```"):
                dans_code = not dans_code
        if not dans_code:
            if "\n\n".join(courant).strip():
                morceaux.append("\n\n".join(courant))
            courant = []
    if courant and "\n\n".join(courant).strip():
        morceaux.append("\n\n".join(courant))      # bloc de code jamais refermé : gardé entier
    return morceaux


def decouper_en_chunks(texte: str, taille_max: int = 3000) -> list[str]:
    """
    Découpe le Markdown en chunks en respectant les frontières structurelles :
    - Ne coupe jamais à l'intérieur d'un bloc de code (```), d'un tableau (|)
      ou d'un tag d'image (![]())
    - Préfère couper avant un titre (#) ou entre deux paragraphes
    - Si un bloc dépasse taille_max seul, il est conservé tel quel (non tronqué)
    """
    import re

    blocs: list[str] = []
    bloc_courant: list[str] = []
    dans_code = False

    for ligne in texte.splitlines():
        # Suivi des blocs de code fencés
        if ligne.strip().startswith("```"):
            dans_code = not dans_code

        est_titre = not dans_code and re.match(r"^#{1,6} ", ligne)

        if est_titre and bloc_courant:
            blocs.append("\n".join(bloc_courant))
            bloc_courant = [ligne]
        else:
            bloc_courant.append(ligne)

    if bloc_courant:
        blocs.append("\n".join(bloc_courant))

    # Sous-découpe les blocs trop gros sur les frontières de paragraphes. Seuls le CODE (```) et les TABLEAUX (|)
    # doivent rester entiers : c'est le PARAGRAPHE qui les contient qui est insécable, pas toute la section.
    # Tester le bloc entier gardait une section de 15 k caractères en un seul morceau pour une table de trois
    # lignes (audit extraction, 13/11/2026) : la régression du 2026-07-23, corrigée alors pour les images, revenait
    # par les tableaux (45 k chars / ~13 k tokens → contexte Ollama 32k → stall mémoire). Un tag image occupe une
    # ligne isolée ; l'étape de fusion ci-dessous le garde collé à son paragraphe voisin.
    blocs_affines: list[str] = []
    for bloc in blocs:
        if len(bloc) <= taille_max:
            blocs_affines.append(bloc)
        else:
            blocs_affines.extend(_paragraphes_insecables(bloc))
    blocs = blocs_affines

    # Fusionne les blocs jusqu'à taille_max, sans jamais couper un tableau
    chunks: list[str] = []
    chunk_actuel = ""

    for bloc in blocs:
        separateur = "\n\n" if chunk_actuel else ""
        candidat = chunk_actuel + separateur + bloc

        est_tableau = any(
            ligne.strip().startswith("|") or _est_tag_image(ligne) for ligne in bloc.splitlines()
        )

        if chunk_actuel and len(candidat) > taille_max and not est_tableau:
            chunks.append(chunk_actuel.strip())
            chunk_actuel = bloc
        else:
            chunk_actuel = candidat

    if chunk_actuel.strip():
        chunks.append(chunk_actuel.strip())

    return chunks


def compter_pages(chemin_pdf: str) -> int:
    """Retourne le nombre total de pages du PDF."""
    with pdfplumber.open(chemin_pdf) as pdf:
        return len(pdf.pages)


def extraire_toc_pdf(chemin_pdf: str) -> list[dict] | None:
    """
    Extrait la table des matières intégrée (signets PDF) via pymupdf.
    Retourne None si le PDF n'a pas de signets ou si chemin_pdf est un .md.
    Chaque entrée : {index, titre, niveau, page}.
    """
    if not chemin_pdf.lower().endswith(".pdf"):
        return None
    try:
        import fitz
        doc = fitz.open(chemin_pdf)
        toc = doc.get_toc()
        if not toc:
            return None
        return [
            {"index": i, "titre": titre, "niveau": niveau, "page": page}
            for i, (niveau, titre, page) in enumerate(toc)
        ]
    except Exception:
        return None


# Marqueur écrit par translation_runner au début de chaque chapitre traduit.
# Il porte l'index ET le titre de la SOURCE — c'est ce qui permet à la
# Bibliothèque de présenter exactement la même liste que « Nouveau document ».
_RE_MARQUEUR_CHAPITRE = re.compile(
    r"^<!--\s*===\s*chapitre\s+(\d+)\s*:\s*(.*?)\s*===\s*-->\s*$", re.MULTILINE
)

# Titre traduit d'un chapitre (feature bilbao 348) : ligne 0 SEULEMENT du corps,
# jamais un scan. _extraire_chapitres inclut la ligne # dans le contenu d'un
# chapitre, donc le corps traduit commence par le titre traduit — mais scanner
# tout le corps reproduirait exactement le bug qui a motivé le marqueur source
# (feature 327) : un « # » injecté ailleurs par Ollama (ex. un séparateur
# « * * * » préfixé à tort) serait pris pour un titre.
_RE_PREMIERE_LIGNE_TITRE = re.compile(r"^#{1,6}\s+(.+)")


def _titre_traduit_depuis_corps(contenu: str) -> str | None:
    """
    Déduit le titre traduit d'un chapitre à partir de son corps déjà traduit —
    sans appel LLM supplémentaire, le titre est déjà là (voir feature 348).

    Retourne None dès que la première ligne non vide n'est pas un titre
    Markdown — chapitre implicite sans titre, corps tronqué par un arrêt
    impromptu (écriture non atomique interrompue en cours de ligne), ou toute
    autre anomalie. L'appelant se replie alors sur le titre SOURCE du marqueur,
    jamais sur un titre vide ou une exception.
    """
    for ligne in contenu.splitlines():
        ligne = ligne.strip()
        if not ligne:
            continue
        m = _RE_PREMIERE_LIGNE_TITRE.match(ligne)
        return (_sans_emphase(m.group(1)) or None) if m else None
    return None


def _sans_emphase(titre: str) -> str:
    """Titre sans balises d'emphase Markdown : « Chapter 1: **Vaches sphériques** » → « Chapter 1: Vaches sphériques »."""
    titre = re.sub(r"\*\*|__|`", "", titre)
    titre = re.sub(r"(?<!\w)[*_](\S(?:.*?\S)?)[*_](?!\w)", r"\1", titre)
    return re.sub(r"\s+", " ", titre).strip()


def _titre_traduit_plausible(titre_source: str, titre_traduit: str | None) -> str | None:
    """Écarte un « titre traduit » qui n'est pas la traduction du titre : la première ligne du corps est parfois un
    intertitre du texte (« Series » → « Also available in the Bloomsbury Sigma series: »). Une traduction de titre ne
    fait pas plus du double et demi de sa source ; au-delà, on garde le titre source (repli déjà prévu)."""
    if not titre_traduit or not titre_source:
        return titre_traduit
    return titre_traduit if len(titre_traduit) <= 2.5 * len(titre_source) + 20 else None


# Numérotation en tête d'un titre SOURCE (« 20 Multiprocessing… », « Part 5: … », « Chapter 3. … », « IV Résultats »).
# La table des matières la porte, mais le titre du corps traduit souvent pas : dans le PDF, le numéro est sur une ligne
# à part. Un « I » isolé sans ponctuation n'en est pas un (« I Robot »). Un chiffre romain est en majuscules et bien
# formé, un nombre a au plus 3 chiffres : « Civil War », « Ill Winds » ou « 2001 Highlights » ne sont pas numérotés
# (« Civil Guerre de Sécession », revue du 24/11/2026).
_ROMAIN = r"(?-i:(?=[IVXLC])C{0,3}(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3}))"
_RE_NUMERO_TITRE = re.compile(
    r"^\s*(?P<prefixe>(?:(?P<mot>part|partie|parte|chapter|chapitre|cap[ií]tulo|section|book|livre)\s+)?"
    r"(?P<num>\d{1,3}(?:\.\d+)*|" + _ROMAIN + r")(?P<ponct>[.:)\-–—]?)\s+)(?=\S)",
    re.IGNORECASE)


def numeroter_titre_traduit(titre_source: str, titre_traduit: str | None) -> str | None:
    """Remet devant le titre traduit la numérotation du titre source quand la traduction l'a perdue
    (« 20 Multiprocessing and Vectorization » + « Multitraitement et vectorisation » → « 20 Multitraitement… ») :
    la Bibliothèque montre alors les mêmes numéros que « Nouveau document ». Le préfixe source est gardé tel quel
    (« Part 5: »), jamais traduit ; rien n'est ajouté si le numéro est déjà dans les premiers mots."""
    if not titre_traduit:
        return titre_traduit
    m = _RE_NUMERO_TITRE.match(titre_source or "")
    if not m or (m.group("num") == "I" and not m.group("mot") and not m.group("ponct")):
        return titre_traduit
    if m.group("num").lower() in re.findall(r"\w+(?:\.\w+)*", titre_traduit.lower())[:3]:
        return titre_traduit
    return m.group("prefixe") + titre_traduit


def chapitres_depuis_marqueurs(texte: str) -> list[dict]:
    """
    Découpe un document TRADUIT sur les marqueurs posés par le moteur.

    Pourquoi cette fonction existe (feature bilbao 327) : « Nouveau document »
    liste les chapitres de la SOURCE — donc les signets du PDF quand il y en a,
    qui donnent des titres propres. La Bibliothèque, elle, lisait le fichier
    TRADUIT et y re-détectait des titres Markdown. Les deux listes divergeaient
    forcément :

      source  (signets PDF) : 1 chapitre — « Chapter 9: From Structure to Function »
      traduit (titres bruts): 4 entrées  — dont « * * * », un simple séparateur
                                            qu'Ollama avait préfixé d'un « # »

    Le moteur écrivant déjà `<!-- === chapitre N : titre === -->` avec l'index et
    le titre de la source, on découpe là-dessus : la correspondance est EXACTE,
    sans heuristique de rapprochement de titres.

    Retourne [] si le document n'a aucun marqueur (chapitre implicite « Document
    entier », ou fichier produit avant l'introduction des marqueurs) — l'appelant
    retombe alors sur la détection historique.
    """
    marques = list(_RE_MARQUEUR_CHAPITRE.finditer(texte))
    if not marques:
        return []

    lignes_avant = texte[: marques[0].start()].count("\n")
    chapitres = []
    for i, m in enumerate(marques):
        debut = m.end()
        fin = marques[i + 1].start() if i + 1 < len(marques) else len(texte)
        contenu = texte[debut:fin].strip("\n")

        # Le niveau n'est pas dans le marqueur : on le déduit du premier titre du
        # corps, pour conserver l'indentation de la liste. Défaut 1.
        niveau = 1
        for ligne in contenu.splitlines():
            if ligne.startswith("#"):
                niveau = len(ligne) - len(ligne.lstrip("#"))
                break

        ligne_debut = texte[: m.start()].count("\n")
        ligne_fin = texte[:fin].count("\n")
        chapitres.append({
            "index": int(m.group(1)),
            "titre": m.group(2),
            "titre_traduit": numeroter_titre_traduit(
                m.group(2), _titre_traduit_plausible(m.group(2), _titre_traduit_depuis_corps(contenu))),
            "niveau": max(1, min(niveau, 6)),
            "contenu": contenu,
            "ligne_debut": ligne_debut,
            "ligne_fin": ligne_fin,
        })
    _ = lignes_avant  # en-tête du document, hors de tout chapitre
    return chapitres


def aligner_niveaux_sur_source(chapitres: list[dict], source: list[dict]) -> list[dict]:
    """Donne aux chapitres d'un document traduit le niveau de la SOURCE, celui que montre « Nouveau document ».
    Le marqueur ne porte pas le niveau et `chapitres_depuis_marqueurs` le devine depuis le premier titre du corps,
    qui suit la mise en forme du PDF et pas la structure (« Series » en ### → niveau 3 au lieu de 1). Le niveau
    source n'est repris que si l'index ET le titre correspondent ; sinon la valeur devinée reste."""
    par_index = {c["index"]: c for c in source}
    for chap in chapitres:
        src = par_index.get(chap["index"])
        if src and (src.get("titre") or "").strip() == (chap.get("titre") or "").strip():
            chap["niveau"] = max(1, min(int(src.get("niveau") or 1), 6))
    return chapitres


_RE_TITRE_MD = re.compile(r"^(#{1,6})\s+\S")


def _titres_de_niveau(contenu: str, niveau: int) -> list[tuple[int, str]]:
    """(position du début de ligne, ligne) de chaque titre Markdown d'EXACTEMENT `niveau` dièses."""
    resultat, pos = [], 0
    for ligne in contenu.splitlines(keepends=True):
        m = _RE_TITRE_MD.match(ligne)
        if m and len(m.group(1)) == niveau:
            resultat.append((pos, ligne.strip()))
        pos += len(ligne)
    return resultat


def deplier_chapitres_couverts(chapitres: list[dict], source: list[dict], couverts: list[int]) -> list[dict]:
    """
    Rend visibles, dans un document TRADUIT, les sous-chapitres « couverts » : traduits à l'intérieur du bloc de
    leur partie (`chapitres_couverts`), ils n'ont pas de marqueur et la Bibliothèque ne les listait pas
    (Advances in Financial ML, 22/11/2026 : Part 4 et Part 5 sans leurs chapitres 17 à 22).

    Le titre traduit ne se rapproche pas du titre source ; l'ORDRE, si : un sous-chapitre qui commence par le
    k-ième titre de niveau L (en dièses) du bloc source commence par le k-ième titre de niveau L du bloc traduit.
    La correspondance n'est retenue que si les deux blocs ont autant de titres de ce niveau (un titre perdu ou
    inventé par le modèle décalerait tout) ; sinon les sous-chapitres restent dans leur partie, sans entrée.
    Fin d'un sous-chapitre : le titre suivant du même niveau, ou la fin du bloc. Le bloc de la partie n'est pas
    raccourci (il contient toujours ses sous-chapitres, comme pour l'export : voir estChapitreImbrique).
    """
    if not couverts:
        return chapitres
    par_index_src = {c["index"]: c for c in source}
    presents = {c["index"] for c in chapitres}
    ajouts: dict[int, list[dict]] = {}
    for bloc in chapitres:
        src_bloc = par_index_src.get(bloc["index"])
        if not src_bloc or "ligne_debut" not in src_bloc:
            continue
        enfants = [
            par_index_src[i] for i in sorted(couverts)
            if i in par_index_src and i not in presents and "ligne_debut" in par_index_src[i]
            and src_bloc["ligne_debut"] < par_index_src[i]["ligne_debut"] < src_bloc["ligne_fin"]
        ]
        par_niveau: dict[int, list[dict]] = {}
        for enfant in enfants:
            m = _RE_TITRE_MD.match((enfant.get("contenu") or "").lstrip())
            if m:
                par_niveau.setdefault(len(m.group(1)), []).append(enfant)
        for niveau_md, groupe in par_niveau.items():
            titres_src = _titres_de_niveau(src_bloc.get("contenu") or "", niveau_md)
            titres_trad = _titres_de_niveau(bloc["contenu"], niveau_md)
            if len(titres_trad) > len(titres_src):
                # Bloc traduit avant que les signets soient bornés (relier_toc_a_markdown, étape 3) : il déborde
                # sur les chapitres qui suivent la partie (Part 5 + Index). Les titres en trop doivent alors être,
                # dans l'ordre, ceux de la source juste après la partie ; ils ne servent que de fin au dernier enfant.
                suite = [t for c in source if c.get("ligne_debut", -1) >= src_bloc["ligne_fin"]
                         for t in _titres_de_niveau(c.get("contenu") or "", niveau_md)]
                titres_src = titres_src + suite[: len(titres_trad) - len(titres_src)]
            if len(titres_src) != len(titres_trad):
                continue
            k = 0
            for enfant in groupe:
                premiere = enfant["contenu"].lstrip().splitlines()[0].strip()
                while k < len(titres_src) and titres_src[k][1] != premiere:
                    k += 1
                if k >= len(titres_src):
                    break
                debut = titres_trad[k][0]
                fin = titres_trad[k + 1][0] if k + 1 < len(titres_trad) else len(bloc["contenu"])
                contenu = bloc["contenu"][debut:fin].strip("\n")
                ligne_debut = bloc["ligne_debut"] + 1 + bloc["contenu"][:debut].count("\n")
                ajouts.setdefault(bloc["index"], []).append({
                    "index": enfant["index"],
                    "titre": enfant["titre"],
                    "titre_traduit": numeroter_titre_traduit(enfant["titre"], _titre_traduit_plausible(
                        enfant["titre"], _titre_traduit_depuis_corps(contenu))),
                    "niveau": max(1, min(int(enfant.get("niveau") or 1), 6)),
                    "contenu": contenu,
                    "ligne_debut": ligne_debut,
                    "ligne_fin": ligne_debut + contenu.count("\n") + 1,
                    "couvert": True,
                })
                k += 1
    if not ajouts:
        return chapitres
    resultat = []
    for bloc in chapitres:
        resultat.append(bloc)
        resultat.extend(sorted(ajouts.get(bloc["index"], []), key=lambda c: c["index"]))
    return resultat


def _deplier_selon_etat(chemin_traduit: str, chapitres: list[dict]) -> list[dict]:
    """Applique `deplier_chapitres_couverts` avec l'état du job et les chapitres de la source. Best-effort : sans
    état, sans sous-chapitre couvert ou sans source lisible, la liste des marqueurs reste telle quelle."""
    from app.services.job_manager import charger_etat  # import local : job_manager ne dépend pas d'ici

    etat = charger_etat(chemin_traduit)
    if not etat or not etat.chapitres_couverts or not etat.chemin_pdf or not os.path.isfile(etat.chemin_pdf):
        return chapitres
    try:
        source = chapitres_avec_contenu(etat.chemin_pdf, etat.extracteur_pdf or "pymupdf4llm")
    except Exception as e:  # noqa: BLE001 — la liste des marqueurs reste lisible
        print(f"[chapitres] sous-chapitres couverts non dépliés : {e}", flush=True)
        return chapitres
    return deplier_chapitres_couverts(chapitres, source, etat.chapitres_couverts)


def identifier_chapitres(chemin: str, extracteur: str = "pymupdf4llm") -> list[dict]:
    """
    Identifie tous les chapitres (titres # à ######) dans un PDF ou Markdown.
    Si chemin est un PDF et qu'un fichier _converti_*.md existe, l'utilise pour éviter
    une re-extraction. Retourne une liste de dicts {index, titre, niveau, contenu}.

    Un document TRADUIT porte les marqueurs du moteur : on les préfère, ce qui
    aligne la Bibliothèque sur « Nouveau document » (feature 327).
    """
    texte = _lire_source(chemin, extracteur)
    depuis_marqueurs = chapitres_depuis_marqueurs(texte)
    if depuis_marqueurs:
        return _deplier_selon_etat(chemin, depuis_marqueurs)
    return _extraire_chapitres(texte)


def convertir_et_sauvegarder(chemin_pdf: str, extracteur: str = "pymupdf4llm") -> tuple[str, str]:
    """
    Extrait le Markdown d'un PDF et le sauvegarde dans un _converti_*.md à côté
    de la source (en-tête `<!-- extracteur : ... -->` + annexe des liens
    cliquables du PDF). Retourne (chemin_sortie, contenu_md_brut).
    Partagée par POST /convert et la persistance automatique de _lire_source().
    """
    from app.services.persistance import ecrire_texte_atomique, empreinte_fichier

    # Prise AVANT l'extraction : un PDF remplacé pendant celle-ci sera reconnu au prochain appel.
    source = empreinte_fichier(chemin_pdf)
    contenu_md = extraire_texte(chemin_pdf, extracteur)
    chemin_sortie = chemin_converti(chemin_pdf, extracteur)
    entete = f"<!-- extracteur : {extracteur} -->\n"
    if source:
        entete += f"<!-- pdf : {source} -->\n"
    morceaux = [entete + "\n", contenu_md]
    # Annexe les liens cliquables du PDF (souvent perdus par l'extraction texte)
    try:
        uniques = list(dict.fromkeys(extraire_urls(chemin_pdf)))
        if uniques:
            morceaux.append("\n\n---\n\n## Liens du document original\n\n")
            morceaux.extend(f"- <{url}>\n" for url in uniques)
    except Exception:
        pass  # Non critique — la conversion reste valide sans l'annexe
    # Atomique (piège 6) : ce fichier est relu tel quel comme cache de l'extraction. Écrit en plusieurs fois, un
    # arrêt laissait un fichier tronqué retraduit indéfiniment, et une lecture concurrente le voyait sans annexe.
    ecrire_texte_atomique(chemin_sortie, "".join(morceaux))
    return chemin_sortie, contenu_md


def chemin_converti(chemin_pdf: str, extracteur: str) -> str:
    """Nom du `_converti` d'UN extracteur : la seule règle, pour l'écrire comme pour le relire."""
    base, _ = os.path.splitext(chemin_pdf)
    suffixe = extracteur[:2] if extracteur else ""
    return f"{base}_converti_{suffixe}.md" if suffixe else f"{base}_converti.md"


_RE_SOURCE_CONVERTI = re.compile(r"^<!-- pdf : ([0-9a-f]{64}) -->$", re.MULTILINE)


def converti_a_jour(chemin_converti_md: str, chemin_pdf: str) -> bool:
    """
    Vrai si le `_converti` vient bien du PDF présent à ce chemin. L'en-tête porte l'empreinte du PDF : la date seule
    ne suffit pas, une copie dans le Finder garde celle d'origine. Un `_converti` fait avant l'empreinte est repris
    si le PDF n'est pas plus récent que lui, et la reçoit alors. PDF disparu : le `_converti` est tout ce qui reste.
    """
    from app.services.persistance import ecrire_texte_atomique, empreinte_fichier

    source = empreinte_fichier(chemin_pdf)
    if source is None:
        return True
    with open(chemin_converti_md, "r", encoding="utf-8", newline="") as f:
        texte = f.read()
    notee = _RE_SOURCE_CONVERTI.search(texte[:300])
    if notee:
        return notee.group(1) == source
    # Un import est rangé sous l'empreinte de son contenu : s'il la porte encore, c'est le même PDF, même réimporté
    # (date neuve), et son `_converti`, peut-être retouché à la main, reste le bon.
    import_intact = os.path.basename(os.path.dirname(os.path.abspath(chemin_pdf))) == source[:16]
    if not import_intact and os.path.getmtime(chemin_pdf) > os.path.getmtime(chemin_converti_md):
        return False
    entete, saut, reste = texte.partition("\n")
    if saut and entete.startswith("<!-- extracteur :"):
        try:
            ecrire_texte_atomique(chemin_converti_md, f"{entete}\n<!-- pdf : {source} -->\n{reste}")
        except OSError:
            pass  # la lecture reste possible, l'empreinte sera notée une autre fois
    return True


def _mettre_de_cote(chemin: str) -> None:
    """Copie un `_converti` avant de le refaire : des retouches à la main ne se retrouvent nulle part ailleurs."""
    copie, n = f"{chemin}.ancien", 1
    while os.path.exists(copie):
        n += 1
        copie = f"{chemin}.ancien-{n}"
    shutil.copy2(chemin, copie)


def _lire_source(chemin: str, extracteur: str) -> str:
    """Lit le Markdown depuis un .md, cherche un _converti_*.md pour un PDF, ou extrait."""
    if chemin.lower().endswith(".md"):
        with open(chemin, "r", encoding="utf-8") as f:
            return f.read()
    # Le `_converti` de l'extracteur DEMANDÉ, jamais « le premier trouvé » : avec deux conversions, l'ordre du glob
    # servait le texte PyMuPDF à qui demandait Tesseract, sans le dire (audit extraction, 13/11/2026).
    converti = chemin_converti(chemin, extracteur)
    perime = os.path.isfile(converti) and not converti_a_jour(converti, chemin)
    if os.path.isfile(converti) and not perime:
        with open(converti, "r", encoding="utf-8") as f:
            return f.read()
    # Périmé : refait sur place, sinon les autres lecteurs gardent le texte de l'ancien PDF.
    if perime or est_active("extraction_images_pdf"):
        # Persiste le .md (+ images) au premier appel, comme /convert le fait déjà
        # manuellement — les appels suivants retombent sur le glob ci-dessus, sans
        # jamais rappeler l'extraction PDF. Best-effort : une erreur d'écriture ne
        # doit pas empêcher la lecture, juste renoncer au cache.
        try:
            if perime:
                _mettre_de_cote(converti)
            chemin_sortie, _ = convertir_et_sauvegarder(chemin, extracteur)
            with open(chemin_sortie, "r", encoding="utf-8") as f:
                return f.read()
        except OSError:
            pass
    return extraire_texte(chemin, extracteur)


# Mots ignorés lors de l'appariement TOC↔Markdown : trop courants pour être
# distinctifs (un titre de signet « Chapter 6: Stages of Sight » doit matcher sur
# « stages », « sight », pas sur « chapter »). Inclut les nombres écrits, car la
# TOC dit « Chapter 6 » là où l'OCR écrit « CHAPTER SIX » (6 ≠ six).
_MOTS_VIDES_TITRE = {
    "chapter", "chapitre", "part", "partie", "the", "of", "and", "a", "an", "to",
    "in", "on", "for", "from", "le", "la", "les", "de", "des", "du", "et",
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
    "eighteen", "nineteen", "twenty",
}


def _mots_distinctifs(titre: str) -> set[str]:
    """Mots significatifs d'un titre (minuscules, sans ponctuation, sans mots
    vides ni nombres seuls) — servent de clé d'appariement robuste."""
    mots = re.sub(r"[^\w\s]", " ", titre).lower().split()
    return {m for m in mots if len(m) > 2 and m not in _MOTS_VIDES_TITRE and not m.isdigit()}


def relier_toc_a_markdown(toc: list[dict], chapitres_md: list[dict]) -> list[dict]:
    """
    Relie chaque entrée de la TOC PDF (signets, titres propres) au chapitre
    Markdown extrait qui porte son CONTENU.

    Robustesse (l'ancienne version prenait le 1er titre « contenant » l'autre, ce
    qui faisait matcher tous les chapitres non trouvés sur le premier titre vide
    « * * * » → contenu du Half-Title partout) :
    - appariement sur les **mots distinctifs** du titre (ignore « chapter », les
      nombres, les mots vides) ;
    - les headings Markdown sans mot distinctif (« * * * », « Notes ») sont ignorés ;
    - progression **monotone** (chaque signet matche APRÈS le précédent) ; à égalité
      de recouvrement, le PREMIER candidat dont le contenu fait au moins la moitié du
      plus long : l'entrée d'une table des matières (quelques mots) perd toujours
      contre le vrai chapitre, mais deux « Exercises » de taille voisine se relient
      dans l'ordre (« le plus long » reliait le premier au dernier du livre et vidait
      tous les signets entre les deux, audit extraction du 13/11/2026).

    Aucun texte n'est perdu. Un signet sans mot distinctif (« Chapter 2 ») prend la
    première section Markdown libre entre ses voisins reliés ;
    toute section encore libre est ajoutée au chapitre relié qui la précède. Un contenu
    vide était compté traduit par le moteur : le texte n'était jamais traduit, statut
    `termine`.
    """
    mds = [
        {**c, "_mots": _mots_distinctifs(c["titre"])}
        for c in chapitres_md
    ]

    # 1. Appariement par mots distinctifs, monotone.
    positions: list[int | None] = []
    pos_min = 0  # index Markdown minimal autorisé (monotone)
    for entree in toc:
        mots_toc = _mots_distinctifs(entree["titre"])
        candidats = []
        for j in range(pos_min, len(mds)):
            chap_md = mds[j]
            if not chap_md["_mots"]:
                continue  # heading sans mot distinctif (séparateurs, « Notes »…)
            recouvrement = len(mots_toc & chap_md["_mots"])
            if recouvrement:
                candidats.append((recouvrement, j))
        choisi = None
        if candidats:
            meilleur_rec = max(r for r, _ in candidats)
            ex_aequo = [j for r, j in candidats if r == meilleur_rec]
            plus_long = max(len(mds[j]["contenu"]) for j in ex_aequo)
            choisi = next(j for j in ex_aequo if len(mds[j]["contenu"]) * 2 >= plus_long)
            pos_min = choisi + 1  # le prochain signet matche plus loin
        positions.append(choisi)

    def couvert(j: int, pris: list[int]) -> bool:
        return any(mds[k]["ligne_debut"] <= mds[j]["ligne_debut"] < mds[k]["ligne_fin"] for k in pris)

    # 2. Signet SANS MOT DISTINCTIF (« Chapter 2 » face à « CHAPTER TWO ») : la première section libre entre ses
    # voisins reliés. Un signet qui a des mots distinctifs et ne les retrouve pas est absent du Markdown : il reste
    # vide plutôt que de capter un séparateur (bug « Half-Title partout ») ; le texte voisin, lui, est gardé par
    # le filet ci-dessous ou par le préambule.
    for k, pos in enumerate(positions):
        if pos is not None or _mots_distinctifs(toc[k]["titre"]):
            continue
        avant = max((p for p in positions[:k] if p is not None), default=-1)
        apres = min((p for p in positions[k + 1:] if p is not None), default=len(mds))
        pris = [p for p in positions if p is not None]
        positions[k] = next((j for j in range(avant + 1, apres) if not couvert(j, pris)), None)

    chapitres_relies = []
    for entree, pos in zip(toc, positions):
        meilleur = mds[pos] if pos is not None else None
        chapitres_relies.append({
            "index": entree["index"],
            "titre": entree["titre"],
            "niveau": entree["niveau"],
            "page": entree.get("page"),
            "contenu": meilleur["contenu"] if meilleur else "",
            "ligne_debut": meilleur["ligne_debut"] if meilleur else 0,
            "ligne_fin": meilleur["ligne_fin"] if meilleur else 0,
        })

    # 3. Un signet s'arrête au signet suivant de niveau égal ou supérieur (niveaux de la TABLE DES MATIÈRES). Le
    # bloc Markdown, lui, suit les dièses du PDF : « # Part 5 » courait jusqu'à la fin du livre parce que l'Index
    # y est un « ### » ; Part 5 contenait alors l'Index, traduit deux fois (Advances in Financial ML, 22/11/2026).
    for k, chap in enumerate(chapitres_relies):
        if not chap["contenu"]:
            continue
        bornes = [s["ligne_debut"] for s in chapitres_relies[k + 1:]
                  if s["contenu"] and s["niveau"] <= chap["niveau"]
                  and chap["ligne_debut"] < s["ligne_debut"] < chap["ligne_fin"]]
        if bornes:
            borne = min(bornes)
            chap["contenu"] = "\n".join(chap["contenu"].split("\n")[: borne - chap["ligne_debut"]]).rstrip("\n")
            chap["ligne_fin"] = borne

    # 4. Filet : une section que rien ne couvre (plages des signets, une fois bornées) rejoint le chapitre relié
    # qui la précède.
    def couvert_par_signet(j: int) -> bool:
        return any(c["contenu"] and c["ligne_debut"] <= mds[j]["ligne_debut"] < c["ligne_fin"]
                   for c in chapitres_relies)

    for j in range(len(mds)):
        if couvert_par_signet(j):
            continue
        hote = max((c for c in chapitres_relies if c["contenu"] and c["ligne_debut"] <= mds[j]["ligne_debut"]),
                   key=lambda c: c["ligne_debut"], default=None)
        # Un sous-chapitre couvert n'est jamais traduit seul : ce qu'on lui ajouterait hors de la plage de son
        # parent serait perdu. On remonte jusqu'au chapitre le plus englobant.
        while hote is not None:
            parent = next((c for c in chapitres_relies if c["contenu"] and c["niveau"] < hote["niveau"]
                           and c["ligne_debut"] < hote["ligne_debut"] < c["ligne_fin"]), None)
            if parent is None:
                break
            hote = parent
        if hote is not None:
            # La section peut englober des chapitres déjà reliés (un titre de partie sans signet) : on s'arrête au
            # premier, sinon leur texte serait traduit deux fois.
            suivants = [c["ligne_debut"] for c in chapitres_relies
                        if c["contenu"] and mds[j]["ligne_debut"] < c["ligne_debut"] < mds[j]["ligne_fin"]]
            fin = min(suivants, default=mds[j]["ligne_fin"])
            morceau = "\n".join(mds[j]["contenu"].split("\n")[: fin - mds[j]["ligne_debut"]]).rstrip("\n")
            hote["contenu"] = hote["contenu"].rstrip("\n") + "\n\n" + morceau
            hote["ligne_fin"] = max(hote["ligne_fin"], fin)
    # Aucun signet relié à du texte (OCR sans titres, titres différents des signets) : des chapitres tous vides
    # seraient comptés traduits. La liste vide fait traduire le « Document entier ».
    if not any(c["contenu"].strip() for c in chapitres_relies):
        return []
    return chapitres_relies


def chapitres_avec_contenu(chemin: str, extracteur: str = "pymupdf4llm") -> list[dict]:
    """
    Retourne tous les chapitres d'un PDF ou Markdown avec leur contenu.
    Priorité aux signets PDF (mêmes index que la route /chapitres), reliés au
    Markdown par titre ; fallback sur les titres Markdown.

    Le texte qui précède le premier chapitre n'appartient à aucun chapitre : il n'était jamais traduit, sans
    erreur. Une section de N pages (Laboratoire › Découper) commence presque toujours au milieu d'un chapitre,
    ce qui perdait ses premières pages. Ce préambule est donc rattaché au début du premier chapitre (celui qui
    porte du contenu et commence le plus tôt) : les index ne bougent pas (sélection, reprise et
    `chapitres_traduits` en dépendent), rien n'est perdu. Les commentaires et lignes vides de tête (en-tête
    `<!-- extracteur -->`) ne comptent pas. Un document traduit (marqueurs du moteur) n'est pas concerné.
    """
    texte = _lire_source(chemin, extracteur)
    depuis_marqueurs = chapitres_depuis_marqueurs(texte)
    if depuis_marqueurs:
        return _deplier_selon_etat(chemin, depuis_marqueurs)
    chapitres_md = _extraire_chapitres(texte)
    toc_pdf = extraire_toc_pdf(chemin) if chemin.lower().endswith(".pdf") else None
    chapitres = relier_toc_a_markdown(toc_pdf, chapitres_md) if toc_pdf else chapitres_md
    return _rattacher_preambule(chapitres, texte)


_RE_LIGNE_COMMENTAIRE = re.compile(r"^\s*<!--.*-->\s*$")


def _rattacher_preambule(chapitres: list[dict], texte: str) -> list[dict]:
    """Rattache au premier chapitre le texte réel qui le précède (voir chapitres_avec_contenu)."""
    portes = [c for c in chapitres if c["contenu"].strip()]
    if not portes:
        return chapitres
    premier = min(portes, key=lambda c: c["ligne_debut"])
    lignes = texte.splitlines()
    debut = next((i for i in range(min(premier["ligne_debut"], len(lignes)))
                  if lignes[i].strip() and not _RE_LIGNE_COMMENTAIRE.match(lignes[i])), None)
    if debut is None:
        return chapitres
    preambule = "\n".join(lignes[debut:premier["ligne_debut"]]).rstrip("\n")
    return [
        {**c, "contenu": preambule + "\n\n" + c["contenu"], "ligne_debut": debut} if c is premier else c
        for c in chapitres
    ]


def _extraire_chapitres(texte: str) -> list[dict]:
    """
    Découpe le Markdown en chapitres selon les titres # à ######.
    Le contenu d'un chapitre inclut tous ses sous-titres : il se termine
    au prochain titre de niveau égal ou supérieur (≤ niveau courant).
    ligne_debut et ligne_fin sont inclus pour détecter les relations ancêtre/descendant.
    """
    lignes = texte.splitlines()
    debuts: list[tuple[int, int, str]] = []

    dans_code = False
    for i, ligne in enumerate(lignes):
        # Un « # commentaire » dans un bloc de code n'est pas un titre : il créait un chapitre et coupait le bloc
        # en deux (audit extraction, 13/11/2026). Même suivi que decouper_en_chunks.
        if ligne.strip().startswith("```"):
            dans_code = not dans_code
            continue
        m = None if dans_code else re.match(r"^(#{1,6})\s+(.+)", ligne)
        if m:
            debuts.append((i, len(m.group(1)), m.group(2).strip()))

    chapitres = []
    for idx, (num_ligne, niveau, titre) in enumerate(debuts):
        # Cherche le prochain titre de même niveau ou supérieur (moins de #)
        fin = len(lignes)
        for num_ligne_suivant, niveau_suivant, _ in debuts[idx + 1:]:
            if niveau_suivant <= niveau:
                fin = num_ligne_suivant
                break
        contenu = "\n".join(lignes[num_ligne:fin])
        chapitres.append({
            "index": idx,
            "titre": titre,
            "niveau": niveau,
            "contenu": contenu,
            "ligne_debut": num_ligne,
            "ligne_fin": fin,
        })
    return chapitres
