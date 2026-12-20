"""PROTOTYPE (épopée E17, bilbao #624) — pas branché sur l'application, polices macOS en dur.
Prototype « calque » v2 : retire le texte d'une page PDF native, garde fond + images, repose le texte traduit.
Usage : python calque_proto.py <pdf> <sortie.pdf> <modele_ollama> <page> [<page>...]   (pages à partir de 1)
"""
import json, re, sys, os, urllib.request
import fitz

SRC, OUT, MODELE = sys.argv[1], sys.argv[2], sys.argv[3]
PAGES = [int(p) for p in sys.argv[4:]]
CACHE = OUT + ".cache.json"
cache = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
SUP = "/System/Library/Fonts/Supplemental/"


def traduire(texte):
    if texte in cache:
        return cache[texte]
    prompt = ("Traduis de l'anglais vers le français ce texte tiré du jeu de rôle satirique PARANOIA "
              "(humour noir, ton bureaucratique). Réponds par la traduction seule, sans guillemets ni "
              "commentaire. Garde les noms propres, les sigles et les noms de personnages tels quels.\n\n" + texte)
    req = urllib.request.Request("http://localhost:11434/api/chat", json.dumps({
        "model": MODELE, "stream": False, "think": False, "options": {"temperature": 0.2},
        "messages": [{"role": "user", "content": prompt}]}).encode(), {"Content-Type": "application/json"})
    rep = json.load(urllib.request.urlopen(req, timeout=600))["message"]["content"].strip()
    cache[texte] = rep
    json.dump(cache, open(CACHE, "w"), ensure_ascii=False, indent=1)
    return rep


def police(nom):
    """(nom interne, fichier TTF) : repli sur une police système proche de l'originale."""
    n = nom.lower()
    gras = any(k in n for k in ("bold", "blac", "heavy"))
    ital = "italic" in n or "oblique" in n
    if "condensed" in n and "blac" in n:
        return "impact", SUP + "Impact.ttf"
    if "arial" in n and "blac" in n:
        return "arialblack", SUP + "Arial Black.ttf"
    if "orator" in n or "daniel" in n:
        return "couriergras", SUP + "Courier New Bold.ttf"
    suffixe = {(0, 0): "", (1, 0): " Bold", (0, 1): " Italic", (1, 1): " Bold Italic"}[(int(gras), int(ital))]
    return "treb" + suffixe.replace(" ", "").lower(), SUP + "Trebuchet MS" + suffixe + ".ttf"


def couleur(c):
    return ((c >> 16 & 255) / 255, (c >> 8 & 255) / 255, (c & 255) / 255)


def a_traduire(t):
    t = t.strip()
    return bool(re.search(r"[A-Za-z]{3,}", t)) and not re.fullmatch(r"(PARANOIA[\s\t]*)+", t) and "Order #" not in t


def lignes_page(page):
    """Lignes de texte dans l'ordre de lecture : (texte, rect, span0, id_bloc)."""
    sortie = []
    for i, b in enumerate(page.get_text("dict")["blocks"]):
        if b["type"] != 0:
            continue
        for l in b["lines"]:
            spans = [s for s in l["spans"] if s["text"].strip()]
            if not spans:
                continue
            r = fitz.Rect(spans[0]["bbox"])
            for s in spans[1:]:
                r |= fitz.Rect(s["bbox"])
            sortie.append((" ".join(s["text"].strip() for s in spans), r, spans[0], i))
    return sortie


def style(sp):
    return (sp["font"], round(sp["size"], 1), sp["color"])


def regrouper(lignes):
    """Lignes → paragraphes. Un paragraphe = lignes consécutives de même style, rapprochées, sans puce."""
    unites, cur, apres_puce = [], None, False
    for txt, r, sp, bloc in lignes:
        if txt.strip() in ("•", "-", "–", "▪"):
            cur, apres_puce = None, True
            continue
        if not a_traduire(txt):
            cur = None
            continue
        joint = False
        if cur and not apres_puce:
            prev = cur["lignes"][-1]
            meme_style = style(sp)[:2] == style(prev[2])[:2] and sp["color"] == prev[2]["color"]
            proche = -sp["size"] <= r.y0 - prev[1].y1 < 0.5 * sp["size"] and r.y0 > prev[1].y0 + 0.3 * sp["size"]
            meme_bloc = bloc == prev[3]
            fin_phrase = prev[0].rstrip().endswith((".", "!", "?", ":", "»"))
            if meme_style and proche and (meme_bloc and not (fin_phrase and txt[:1].isupper() and prev[1].width < 0.8 * cur["largeur_max"])
                                          or (not meme_bloc and sp["size"] <= 9.5 and not txt.isupper() and not fin_phrase)):
                joint = True
        if joint:
            cur["lignes"].append((txt, r, sp, bloc))
            cur["largeur_max"] = max(cur["largeur_max"], r.width)
        else:
            cur = {"lignes": [(txt, r, sp, bloc)], "largeur_max": r.width}
            unites.append(cur)
        apres_puce = False
    return unites


doc = fitz.open(SRC)
doc.select([p - 1 for p in PAGES])
rapport = []
for page in doc:
    toutes = lignes_page(page)
    unites = regrouper(toutes)
    rects_unites = [fitz.Rect(u["lignes"][0][1]) for u in unites]
    conteneurs = sorted((d["rect"] for d in page.get_drawings() if d.get("fill") and d["rect"].get_area() < 0.6 * page.rect.get_area()),
                        key=lambda r: r.get_area())
    # 1) retirer le texte ET les glyphes tracés en vectoriel (faux gras), jamais les images ni les grands aplats
    for u in unites:                      # une application par unité : deux rectangles voisins se gênent sinon
        for _, r, _, _ in u["lignes"]:
            page.add_redact_annot(r + (-0.8, -0.8, 0.8, 0.8), fill=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE)
    # glyphes dessinés en tracés (faux gras) : le test « entièrement couvert » exige une marge de ~3 pt
    for u in unites:
        for _, r, _, _ in u["lignes"]:
            page.add_redact_annot(r + (-3, -3, 3, 3), fill=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                              text=fitz.PDF_REDACT_TEXT_NONE)

    # 2) poser le texte traduit
    for u in unites:
        lignes = u["lignes"]
        txt = " ".join(t for t, _, _, _ in lignes)
        txt = re.sub(r"(\w)- (\w)", r"\1\2", txt)
        sp = lignes[0][2]
        rect = fitz.Rect(lignes[0][1])
        for _, r, _, _ in lignes[1:]:
            rect |= r
        propres = {id(x) for x in lignes}
        m = re.match(r"^([^A-Za-z0-9]*)(.*)$", txt, re.S)
        prefixe, corps = m.group(1), m.group(2)
        fr = traduire(corps).replace("\n", " ")
        if corps.isupper():
            fr = fr.upper()
        fr = prefixe + fr
        nom, fichier = police(sp["font"])
        taille0 = sp["size"]
        couleur_ = couleur(sp["color"])
        # alignement : lignes centrées si leurs centres coïncident alors que leurs bords gauches diffèrent
        align = fitz.TEXT_ALIGN_LEFT
        if len(lignes) > 1:
            cs = [r.x0 + r.width / 2 for _, r, _, _ in lignes]
            xs = [r.x0 for _, r, _, _ in lignes]
            if max(cs) - min(cs) < 3 and max(xs) - min(xs) > 3:
                align = fitz.TEXT_ALIGN_CENTER
        boite = fitz.Rect(rect)
        if len(lignes) == 1 and align == fitz.TEXT_ALIGN_LEFT:
            # une ligne seule peut s'étendre à droite jusqu'au prochain texte de la même rangée
            limite = page.rect.x1 - 10
            for t2, r2, _, _ in toutes:
                if r2 != lignes[0][1] and r2.x0 >= rect.x1 - 1 and min(r2.y1, rect.y1) - max(r2.y0, rect.y0) > 0.4 * rect.height:
                    limite = min(limite, r2.x0 - 4)
            # ... sans sortir du plus petit aplat (carte, bandeau) qui contient le texte d'origine
            for dr in conteneurs:
                if dr.contains(rect):
                    limite = min(limite, dr.x1 - 6)
            boite.x1 = max(rect.x1, limite)
        boite.y1 += 1.5
        taille, ok = taille0, False
        while taille >= taille0 * 0.5:
            rc = page.insert_textbox(boite + (0, -0.5, 0, 0), fr, fontname=nom, fontfile=fichier, fontsize=taille,
                                     color=couleur_, align=align)
            if rc >= 0:
                ok = True
                break
            taille -= 0.25
        if not ok:
            b2 = fitz.Rect(boite)
            b2.y1 += 60
            page.insert_textbox(b2, fr, fontname=nom, fontfile=fichier, fontsize=taille0 * 0.5, color=couleur_, align=align)
        rapport.append((page.number + 1, round(taille0, 1), round(taille, 1), "OK" if ok else "DÉBORDE", txt[:36], fr[:40]))

doc.save(OUT, garbage=3, deflate=True)
for r in rapport:
    print(r)
