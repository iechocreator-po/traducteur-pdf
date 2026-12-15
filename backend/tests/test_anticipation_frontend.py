"""
Onglet Anticipation du frontend (module E) : cohérence de frontend/anticipation/cards.json, câblage dans index.html
et copie vendorée du module partagé `anticipation` (intacte, par son manifeste). Le rendu des cartes (échappement,
épingles, filtres, iframe isolée) est testé dans le module lui-même (modules/anticipation/*.test.js).
"""

import json
import re
import hashlib
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
CARDS = json.loads((FRONTEND / "anticipation" / "cards.json").read_text(encoding="utf-8"))
STATUTS = {"idee", "maquette", "planifiee", "en_construction", "livree", "rejetee"}


def test_cards_json_coherent():
    cards = CARDS["cards"]
    assert cards, "au moins une carte"
    ids = [c["id"] for c in cards]
    assert len(set(ids)) == len(ids), "ids uniques"
    numeros = [c.get("numero") for c in cards]
    assert all(re.fullmatch(r"E\d{2,}", str(n)) for n in numeros), "chaque carte est une épopée numérotée E01, E02…"
    assert len(set(numeros)) == len(numeros), "numéros uniques (jamais réutilisés)"
    for c in cards:
        assert c["statut"] in STATUTS, c["id"]
        assert c["titre"] and c["description"] and re.fullmatch(r"\d{4}-\d{2}-\d{2}", c["date"]), c["id"]
        if "page" in c:
            assert re.fullmatch(r"docs/[a-z0-9][a-z0-9/-]*\.html", c["page"]) and "//" not in c["page"], c["page"]
            assert (FRONTEND / c["page"]).is_file(), f"page absente : {c['page']}"
        for cle in ("derniereRevue", "dernierAudit"):
            if cle in c:
                assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", c[cle]["date"]), f"{c['id']} {cle}"
                assert all(re.fullmatch(r"[0-9a-f]{7,40}", h) for h in c[cle].get("commits", []))


def test_onglet_cable_dans_index():
    html = (FRONTEND / "index.html").read_text(encoding="utf-8")
    assert 'data-module="anticipation"' in html
    assert 'id="antic-content"' in html, "conteneur obligatoire du module partagé"
    assert '<script src="vendor/anticipation/anticipation-ui.js"></script>' in html
    assert re.search(r'<script src="js/module-anticipation\.js\?v=\d+"></script>', html)
    assert 'href="vendor/anticipation/anticipation.css"' in html
    commun = (FRONTEND / "js" / "commun.js").read_text(encoding="utf-8")
    assert '"anticipation"' in commun, "activerModule connaît le module"



def test_copie_vendoree_intacte():
    """Le module se corrige dans modules/anticipation, puis se revendore : une copie retouchée casse ce test."""
    dossier = FRONTEND / "vendor" / "anticipation"
    version = (dossier / "VERSION").read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"anticipation/v\d+\.\d+\.\d+", version), version
    lignes = [m for m in (dossier / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines() if m.strip()]
    attendu = {}
    for ligne in lignes:
        somme, chemin = ligne.split("  ", 1)
        attendu[chemin] = somme
    reel = {
        str(f.relative_to(dossier)): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in dossier.rglob("*")
        if f.is_file() and f.name not in {"VERSION", "MANIFEST.sha256", ".DS_Store"}
    }
    assert reel == attendu, "copie vendorée retouchée, ajoutée ou incomplète : revendorer depuis le tag"
