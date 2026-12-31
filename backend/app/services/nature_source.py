"""
Nature d'un PDF source : texte natif, scan, scan déjà passé à l'OCR, ou mélange. Sert à guider les traitements possibles
(traduction du texte, Scan multi-colonnes, et plus tard le « calque » : épopée E17).

Déterministe, sans LLM, sans OCR : on regarde, page par page, ce que la page contient.

  texte            texte VISIBLE en quantité suffisante (une image de fond pleine page n'y change rien : le livre
                   Truth or Dare est un texte natif posé sur des fonds illustrés)
  texte_corrompu   du texte, mais illisible (police sans table ToUnicode) : à traiter comme un scan
  scan_ocr         image pleine page + texte INVISIBLE (rendu 3) : la couche d'un OCR passé après la numérisation,
                   de qualité inconnue
  page_image       image pleine page sans texte : scan non reconnu OU illustration pleine page ; seule une
                   lecture de la page (OCR) le dira, on ne tranche pas ici
  vide             ni texte, ni image, ni dessin notable

Un test sur un extrait ne vaut pas un document : au-delà de MAX_PAGES_CLASSEES pages, la classification se fait sur un
échantillon réparti sur tout le document, et le résultat le DIT (`echantillon`).
"""

from __future__ import annotations

from app.models.schemas import NatureSource, TraitementPossible

SEUIL_TEXTE_PAGE = 25            # caractères non blancs en dessous desquels une page n'a « pas de texte »
COUVERTURE_IMAGE = 0.5           # part de la page couverte par des images à partir de laquelle on parle de page image
COUVERTURE_GRAPHIQUE = 0.2       # idem pour une page SANS texte : en dessous, un logo sur page blanche reste « vide »
SEUIL_ILLISIBLE = 0.3           # part de caractères illisibles au-delà de laquelle la couche texte est corrompue
SEUIL_DESSINS = 20               # tracés vectoriels au-delà desquels une page sans texte ni image n'est pas vide
PART_DOMINANTE = 0.7             # part des pages (non vides) à partir de laquelle une classe donne la nature du document
# Au-delà (au moins 2 pages ET cette part), des pages de vrai texte font un document mixte, même si les images dominent :
# classé « scan », un ouvrage très illustré était refusé à la traduction.
PART_TEXTE_MIXTE = 0.2
MAX_PAGES_CLASSEES = 400

LIBELLES = {
    "texte": "Texte natif",
    "texte_corrompu": "Texte illisible (à traiter comme un scan)",
    "scan": "Scan (pages-images)",
    "scan_ocr": "Scan avec couche OCR",
    "mixte": "Mixte (texte et pages-images)",
    "inconnu": "Indéterminée",
}


def ratio_texte_corrompu(texte: str) -> float:
    """Part de caractères illisibles (contrôle ou U+FFFD) parmi les non-blancs."""
    significatifs = [c for c in texte if not c.isspace()]
    if not significatifs:
        return 0.0
    illisibles = sum(1 for c in significatifs if c == "�" or ord(c) < 32)
    return illisibles / len(significatifs)


def _couverture_images(page) -> float:
    """Part de la page couverte par ses images (rectangles rognés à la page, somme plafonnée à 1)."""
    aire_page = page.rect.get_area()
    if aire_page <= 0:
        return 0.0
    total = 0.0
    for info in page.get_image_info():
        total += (page.rect & info["bbox"]).get_area()
    return min(1.0, total / aire_page)


def _caracteres_invisibles(page) -> int:
    """Nombre de caractères en rendu invisible (mode 3) : la signature d'une couche OCR sous une image."""
    n = 0
    for trace in page.get_texttrace():
        if trace.get("type") == 3:
            n += len(trace.get("chars", ()))
    return n


def classer_page(page) -> tuple[str, bool]:
    """(classe, fond_image) d'une page PyMuPDF. `fond_image` : texte visible sur une image de fond pleine page."""
    texte = page.get_text("text")
    non_blancs = sum(1 for c in texte if not c.isspace())
    couverture = _couverture_images(page)
    pleine_image = couverture >= COUVERTURE_IMAGE

    if non_blancs >= SEUIL_TEXTE_PAGE and ratio_texte_corrompu(texte) > SEUIL_ILLISIBLE:
        return "texte_corrompu", False
    if non_blancs >= SEUIL_TEXTE_PAGE:
        if pleine_image:
            # Du texte sous une image : visible (livre à fonds illustrés) ou invisible (OCR d'un scan) ?
            invisibles = _caracteres_invisibles(page)
            if invisibles >= SEUIL_TEXTE_PAGE and invisibles >= 0.8 * non_blancs:
                return "scan_ocr", False
            return "texte", True
        return "texte", False
    # Sans texte : page graphique (image notable ou nombreux tracés) ou page blanche (un petit logo n'y change rien).
    if couverture >= COUVERTURE_GRAPHIQUE or len(page.get_drawings()) >= SEUIL_DESSINS:
        return "page_image", False
    return "vide", False


def _pages_a_classer(nb_pages: int) -> tuple[list[int], bool]:
    if nb_pages <= MAX_PAGES_CLASSEES:
        return list(range(nb_pages)), False
    pas = nb_pages / MAX_PAGES_CLASSEES
    return sorted({int(i * pas) for i in range(MAX_PAGES_CLASSEES)}), True


def _type_document(comptes: dict[str, int]) -> str:
    utiles = sum(n for c, n in comptes.items() if c != "vide")
    if utiles == 0:
        return "inconnu"
    texte = comptes.get("texte", 0)
    if texte >= 2 and texte / utiles >= PART_TEXTE_MIXTE and comptes.get("page_image", 0) / utiles >= PART_DOMINANTE:
        return "mixte"
    for classe, type_doc in (("texte", "texte"), ("scan_ocr", "scan_ocr"), ("texte_corrompu", "texte_corrompu"),
                             ("page_image", "scan")):
        if comptes.get(classe, 0) / utiles >= PART_DOMINANTE:
            return type_doc
    return "mixte"


def traitements_possibles(type_doc: str, comptes: dict[str, int], fond_image: int) -> list[TraitementPossible]:
    """Ce que la nature du document permet. `disponible` = existe dans l'application aujourd'hui."""
    T = TraitementPossible
    traduction = T(id="traduction_texte", libelle="Traduction du texte extrait", disponible=True)
    scan_colonnes = T(id="scan_colonnes", libelle="Scan multi-colonnes (OCR par colonne, puis traduction)",
                      disponible=True)
    recompose = T(id="pdf_recompose", libelle="PDF et page HTML recomposés (texte traduit)", disponible=True)
    calque = T(id="calque", libelle="Calque : page d'origine conservée, texte traduit reposé par-dessus",
               disponible=True)
    calque_scan = T(id="calque_scan", libelle="Calque d'un scan (texte effacé dans l'image, puis reposé)",
                    disponible=True, note="Police approchée ; à vérifier sur les illustrations.")
    if type_doc == "texte":
        notes = f"{fond_image} page(s) ont un fond illustré : le calque les conserverait." if fond_image else None
        return [traduction, recompose, calque.model_copy(update={"note": notes})]
    if type_doc == "scan_ocr":
        return [traduction.model_copy(update={"note": "La couche OCR est de qualité inconnue : à relire."}),
                scan_colonnes, recompose, calque_scan]
    if type_doc in ("scan", "texte_corrompu"):
        return [scan_colonnes.model_copy(update={"note": "Pas de texte exploitable : passer par l'OCR."}),
                recompose, calque_scan]
    if type_doc == "mixte":
        return [traduction.model_copy(update={"note": "Ne couvre que les pages à texte."}),
                scan_colonnes.model_copy(update={"note": "Pour les pages-images."}), recompose, calque]
    return []


def analyser_nature(chemin_pdf: str) -> NatureSource | None:
    """
    Nature du PDF, ou None quand on ne peut pas la mesurer (pas un PDF, fichier absent ou protégé) : jamais une
    valeur de remplacement.
    """
    if not chemin_pdf.lower().endswith(".pdf"):
        return None
    try:
        import fitz
        doc = fitz.open(chemin_pdf)
    except Exception:
        return None
    try:
        if doc.needs_pass:
            return None
        nb_pages = len(doc)
        indices, echantillon = _pages_a_classer(nb_pages)
        comptes: dict[str, int] = {}
        fond_image = 0
        sans_texte: list[int] = []
        for i in indices:
            try:
                classe, fond = classer_page(doc[i])
            except Exception:
                continue            # une page illisible n'est comptée nulle part
            comptes[classe] = comptes.get(classe, 0) + 1
            if classe in ("page_image", "texte_corrompu"):
                sans_texte.append(i + 1)
            fond_image += 1 if fond else 0
        type_doc = _type_document(comptes)
        return NatureSource(
            type=type_doc,
            libelle=LIBELLES[type_doc],
            nb_pages=nb_pages,
            pages_classees=sum(comptes.values()),
            echantillon=echantillon,
            pages=comptes,
            pages_fond_image=fond_image,
            pages_sans_texte=sans_texte[:50],
            traitements=traitements_possibles(type_doc, comptes, fond_image),
        )
    finally:
        doc.close()


# ── Ce que la nature impose à une traduction ─────────────────────────────────

# Extracteurs qui ne lisent QUE la couche texte (pymupdf4llm tourne avec use_ocr=NEVER, piège « OCR »). Tesseract et
# marker lisent l'image : un scan leur convient.
EXTRACTEURS_SANS_OCR = frozenset({"pymupdf4llm"})


def _liste_pages(pages: list[int], total: int) -> str:
    if not pages:
        return ""
    vues = ", ".join(str(p) for p in pages[:8])
    return f" (pages {vues}{'…' if total > 8 else ''})"


def controle_traduction(nature: NatureSource | None, extracteur: str) -> tuple[str | None, list[str]]:
    """
    (blocage, avertissements) pour traduire ce document avec cet extracteur.

    `blocage` : message quand la traduction ne produirait rien d'utile (scan lu par un extracteur sans OCR : il
    n'en sortirait que des balises d'image). Nature inconnue (None) : ni blocage ni avertissement, on ne devine pas.
    Les avertissements sont recopiés dans l'état du job, donc visibles dans la Bibliothèque.
    """
    if nature is None:
        return None, []
    sans_ocr = extracteur in EXTRACTEURS_SANS_OCR
    avertissements: list[str] = []
    nb_images = nature.pages.get("page_image", 0) + nature.pages.get("texte_corrompu", 0)
    mesure = f" (mesuré sur {nature.pages_classees} pages sur {nature.nb_pages})" if nature.echantillon else ""

    if nature.type in ("scan", "texte_corrompu") and sans_ocr:
        return (f"Ce PDF n'a pas de texte exploitable : {nb_images} page(s) sur {nature.pages_classees} sont des images"
                f"{mesure}. L'extracteur « {extracteur} » ne lit que le texte : il ne sortirait que des balises d'image.",
                [])
    if sans_ocr and nb_images and nature.type in ("mixte", "texte"):
        avertissements.append(
            f"{nb_images} page(s) sans texte{_liste_pages(nature.pages_sans_texte, nb_images)} ne seront pas traduites : "
            f"images ou scans{mesure}.")
    if nature.type == "scan_ocr":
        avertissements.append("Ce PDF est un scan avec une couche OCR déjà présente, de qualité inconnue : relire la "
                              "traduction, ou refaire l'OCR par « Documents complexes ».")
    return None, avertissements
