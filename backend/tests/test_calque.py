"""Calque (épopée E17) : texte retiré, fond et images gardés, traduction reposée par le moteur existant."""

import shutil
import time

import fitz
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.api.erreurs import ErreurMetier
from app.main import app
from app.models.schemas import Langue, StatutJob
from app.services import calque, calque_runner, calque_scan, calque_zones, translation_runner
from app.services.job_manager import charger_etat

PHRASE = "The troubleshooter walks into the briefing room and sits down quietly. "


def _image(page):
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 90), False)
    pix.set_rect(pix.irect, (200, 220, 200))
    page.insert_image(page.rect, pixmap=pix)


def _pdf(tmp_path, nom="livre.pdf", pages=2, scan=False):
    doc = fitz.open()
    for i in range(pages):
        p = doc.new_page(width=300, height=400)
        _image(p)
        if not scan:
            p.insert_textbox(fitz.Rect(20, 20, 280, 120), PHRASE * 2, fontsize=10, fontname="helv")
            p.insert_text((20, 300), f"CHAPTER {i + 1}", fontsize=16, fontname="hebo")
    chemin = tmp_path / nom
    doc.save(str(chemin))
    return str(chemin)


def _texte(chemin):
    return "\n".join(p.get_text() for p in fitz.open(chemin))


@pytest.fixture
def fausse_traduction(monkeypatch):
    appels = []

    def traduire(texte, modele, ls, lc, termes_a_conserver=None, interruption=None, **kw):
        appels.append(texte)
        return "Le dépanneur entre dans la salle de briefing et s'assoit en silence." if "briefing" in texte else \
            texte.replace("CHAPTER", "CHAPITRE")

    monkeypatch.setattr(translation_runner, "traduire_texte", traduire)
    return appels


def _attendre(sortie, statuts=(StatutJob.TERMINE, StatutJob.ERREUR, StatutJob.EN_PAUSE, StatutJob.ANNULE)):
    for _ in range(100):
        etat = charger_etat(sortie)
        if etat and etat.statut in statuts:
            return etat
        time.sleep(0.1)
    raise AssertionError("Le calque n'a pas fini à temps.")


def _lancer(chemin, **kw):
    return calque_runner.soumettre_calque(chemin, Langue.ANGLAIS, Langue.FRANCAIS, "llama3.1", verifier_ollama=False, **kw)


# ── Le service : retirer le texte, garder le reste ───────────────────────────

def test_le_texte_est_remplace_et_le_fond_reste(tmp_path):
    doc = fitz.open(_pdf(tmp_path, pages=1))
    page = doc[0]
    unites = calque.extraire_unites(page)
    assert [u.texte.split()[0] for u in unites] == ["The", "CHAPTER"]
    for u in unites:
        u.traduit = "Le dépanneur entre." if u.texte.startswith("The") else "CHAPITRE 1"
    rapports = calque.appliquer(page, unites)
    texte = page.get_text()
    assert "briefing" not in texte and "troubleshooter" not in texte and "CHAPTER" not in texte
    assert "dépanneur" in texte and "CHAPITRE 1" in texte
    assert len(page.get_images()) == 1                       # le fond n'a pas bougé
    assert all(r.tient for r in rapports)


def test_un_paragraphe_non_traduit_garde_son_texte_d_origine(tmp_path):
    doc = fitz.open(_pdf(tmp_path, pages=1))
    page = doc[0]
    unites = calque.extraire_unites(page)
    unites[0].traduit = "Le dépanneur entre."          # le titre « CHAPTER 1 » reste sans traduction
    calque.appliquer(page, unites)
    assert "CHAPTER 1" in page.get_text()


def test_un_debordement_est_rapporte_pas_cache(tmp_path):
    doc = fitz.open(_pdf(tmp_path, pages=1))
    page = doc[0]
    u = calque.extraire_unites(page)[1]                 # « CHAPTER 1 », une ligne courte
    u.traduit = "Un titre démesurément long qui ne peut pas tenir dans la place d'un si petit titre " * 8
    (rapport,) = calque.appliquer(page, [u])
    assert rapport.tient is False and rapport.taille == u.taille * calque.TAILLE_MIN_RELATIVE


def test_le_decor_repete_n_est_pas_traduit(tmp_path):
    doc = fitz.open()
    p = doc.new_page(width=300, height=400)
    for y in (300, 330, 360):
        p.insert_text((20, y), "PARANOIA", fontsize=9)
    p.insert_text((20, 100), "A sentence worth translating", fontsize=10)
    assert [u.texte for u in calque.extraire_unites(p)] == ["A sentence worth translating"]


# ── Le job : le moteur existant traduit, le calque pose ──────────────────────

def test_le_calque_passe_par_le_moteur_de_traduction(tmp_path, fausse_traduction):
    source = _pdf(tmp_path)
    job_id, sortie, deja = _lancer(source)
    assert deja is False and sortie.endswith("_calque.pdf")
    etat = _attendre(sortie)
    assert etat.statut == StatutJob.TERMINE
    assert etat.derniere_section_completee == etat.total_sections == 4      # 2 pages × (paragraphe + titre)
    texte = _texte(sortie)
    assert "dépanneur" in texte and "CHAPITRE 2" in texte and "troubleshooter" not in texte
    assert all(len(p.get_images()) == 1 for p in fitz.open(sortie))
    # Même moteur : le cache est celui de la traduction (par contenu), le 2e paragraphe identique n'est pas retraduit.
    assert len(fausse_traduction) == 3                                       # « The… » une fois pour les 2 pages


def test_seules_les_pages_demandees_sont_ecrites(tmp_path, fausse_traduction):
    _, sortie, _ = _lancer(_pdf(tmp_path, pages=3), pages=[2])
    assert _attendre(sortie).statut == StatutJob.TERMINE
    sortie_doc = fitz.open(sortie)
    assert len(sortie_doc) == 1 and "CHAPITRE 2" in sortie_doc[0].get_text()


def test_un_paragraphe_en_echec_laisse_l_original_et_finit_en_erreur(tmp_path, monkeypatch):
    def traduire(texte, modele, ls, lc, termes_a_conserver=None, interruption=None, **kw):
        if "CHAPTER" in texte:
            raise ValueError("modèle muet")
        return "Le dépanneur entre dans la salle."

    monkeypatch.setattr(translation_runner, "traduire_texte", traduire)
    _, sortie, _ = _lancer(_pdf(tmp_path, pages=1))
    etat = _attendre(sortie)
    assert etat.statut == StatutJob.ERREUR and etat.erreurs
    texte = _texte(sortie)                                  # le PDF est écrit, le titre reste lisible en anglais
    assert "CHAPTER 1" in texte and "dépanneur" in texte


def test_une_page_sans_texte_ni_image_est_refusee_avant_toute_traduction(tmp_path, fausse_traduction):
    vide = fitz.open()
    vide.new_page(width=300, height=400)
    vide.save(str(tmp_path / "vide.pdf"))
    with pytest.raises(ErreurMetier) as e:
        _lancer(str(tmp_path / "vide.pdf"))
    assert e.value.erreur.code == "calque_impossible" and fausse_traduction == []


def test_page_inexistante_refusee(tmp_path):
    with pytest.raises(ErreurMetier) as e:
        _lancer(_pdf(tmp_path, pages=2), pages=[9])
    assert "absente" in e.value.erreur.message


def test_un_statut_en_cours_sans_job_vivant_est_presente_en_pause(tmp_path, fausse_traduction):
    _, sortie, _ = _lancer(_pdf(tmp_path, pages=1))
    etat = _attendre(sortie)
    etat.statut = StatutJob.EN_COURS                       # état laissé par un serveur arrêté en plein calque
    from app.services.job_manager import sauvegarder_etat
    sauvegarder_etat(etat)
    assert calque_runner.lire_statut(sortie).statut == StatutJob.EN_PAUSE


# ── Les routes ───────────────────────────────────────────────────────────────

def test_routes_fermees_quand_le_flag_est_eteint(tmp_path, monkeypatch):
    monkeypatch.setattr("app.api.routes.charger_flags", lambda: {"export_calque": False})
    client = TestClient(app)
    assert client.post("/api/calque", json={"chemin_pdf": _pdf(tmp_path)}).status_code == 403
    assert client.get("/api/calque/statut", params={"chemin_sortie": str(tmp_path / "x_calque.pdf")}).status_code == 403


def test_route_lance_puis_donne_le_statut(tmp_path, monkeypatch, fausse_traduction):
    monkeypatch.setattr("app.api.routes.charger_flags", lambda: {"export_calque": True})
    monkeypatch.setattr("app.services.translator.verifier_ollama_pret", lambda modele: (True, "ok"))
    client = TestClient(app)
    r = client.post("/api/calque", json={"chemin_pdf": _pdf(tmp_path, pages=1)})
    assert r.status_code == 200
    sortie = r.json()["chemin_sortie"]
    _attendre(sortie)
    statut = client.get("/api/calque/statut", params={"chemin_sortie": sortie}).json()
    assert statut["statut"] == "termine" and statut["total_sections"] == 2
    vide = fitz.open()
    vide.new_page(width=300, height=400)
    vide.save(str(tmp_path / "vide.pdf"))
    refus = client.post("/api/calque", json={"chemin_pdf": str(tmp_path / "vide.pdf")})
    assert refus.status_code == 422 and refus.json()["erreur"]["code"] == "calque_impossible"
    assert client.get("/api/calque/statut", params={"chemin_sortie": "/x/autre.pdf"}).status_code == 422


def test_les_puces_separent_les_paragraphes_meme_repetees(tmp_path):
    doc = fitz.open()
    p = doc.new_page(width=300, height=400)
    for i, y in enumerate((100, 130, 160)):
        p.insert_text((20, y), "•", fontsize=10)
        p.insert_text((40, y), f"Point number {i} about something", fontsize=10)
    assert len(calque.extraire_unites(p)) == 3


def test_une_ligne_ne_s_etend_pas_sur_un_numero_de_page_voisin(tmp_path):
    doc = fitz.open()
    p = doc.new_page(width=300, height=400)
    p.insert_text((20, 100), "Short title", fontsize=10)
    p.insert_text((250, 100), "27", fontsize=10)          # numéro : jamais traduit, mais obstacle
    (u,) = calque.extraire_unites(p)
    u.traduit = "Un titre français nettement plus long que l'original anglais"
    (rapport,) = calque.appliquer(p, [u])
    mot_27 = next(w for w in p.get_text("words") if w[4] == "27")
    titre_fin = max(w[2] for w in p.get_text("words") if w[4] != "27")
    assert titre_fin < mot_27[0]                           # le titre s'arrête avant le numéro
    assert rapport.taille < rapport.taille_origine


def _scan_avec_texte(tmp_path):
    """Une page-image qui MONTRE du texte, sans couche texte : ce que produit un numériseur."""
    source = fitz.open()
    p = source.new_page(width=300, height=200)
    p.insert_text((30, 60), "THE BRIEFING ROOM", fontsize=18, fontname="tibo")
    p.insert_textbox(fitz.Rect(30, 80, 270, 170), PHRASE * 2, fontsize=11, fontname="tiro")
    pix = p.get_pixmap(dpi=200)
    doc = fitz.open()
    q = doc.new_page(width=300, height=200)
    q.insert_image(q.rect, pixmap=pix)
    chemin = tmp_path / "numerise.pdf"
    doc.save(str(chemin))
    return str(chemin)


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract absent")
def test_scan_le_texte_est_efface_de_l_image_et_repose(tmp_path, monkeypatch):
    monkeypatch.setattr(translation_runner, "traduire_texte",
                        lambda *a, **k: "Le dépanneur entre dans la salle de briefing et s'assoit en silence. " * 2)
    _job, sortie, _deja = _lancer(_scan_avec_texte(tmp_path))
    assert _attendre(sortie).statut == StatutJob.TERMINE
    assert "briefing" in _texte(sortie) and "troubleshooter" not in _texte(sortie)
    # L'image de fond ne porte plus les lettres anglaises.
    page = fitz.open(sortie)[0]
    image = fitz.Pixmap(page.parent, page.get_images()[0][0])
    assert calque_scan._ocr(_rgb(image), "eng") == {}


def _rgb(pix):
    import numpy as np

    return np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n).copy()


def test_scan_une_boite_grandit_dans_le_vide_sans_toucher_le_voisin():
    u = calque_scan.UniteScan(page=0, texte="abc def", lignes=[[calque_scan.Mot("abc", (100, 100, 200, 112), 90)]])
    x0, _, x1, y1 = calque_scan._boite(u, [(230, 100, 260, 112), (100, 115, 200, 130)], 1000, 1000)
    assert x0 == 100 and x1 == 224 and y1 <= 114


def test_les_zones_sont_normalisees_et_relues_par_page(tmp_path):
    source = str(tmp_path / "livre.pdf")
    zones = [{"type": "conserver", "rect": [0.5, 0.4, 0.1, 0.2]}, {"type": "autre", "rect": [0, 0, 1, 1]},
             {"type": "bloc", "rect": [0, 0, 0.001, 0.001]}, {"type": "bloc"}]
    assert calque_zones.enregistrer(source, 2, zones) == [{"type": "conserver", "rect": [0.1, 0.2, 0.5, 0.4]}]
    assert list(calque_zones.lire(source)) == [2]
    calque_zones.enregistrer(source, 2, [])
    assert calque_zones.lire(source) == {}


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract absent")
def test_scan_une_zone_conserver_garde_l_original_et_un_bloc_reunit_le_texte(tmp_path):
    page = fitz.open(_scan_avec_texte(tmp_path))[0]
    titre = {"type": "conserver", "rect": [0, 0, 1, 0.35]}
    unites = calque_scan.lire_page(page, 0, "eng", [titre])
    assert unites and all("BRIEFING" not in u.texte for u in unites)
    bloc = calque_scan.lire_page(page, 0, "eng", [{"type": "bloc", "rect": [0, 0, 1, 1]}])
    assert len(bloc) == 1 and "BRIEFING" in bloc[0].texte and "troubleshooter" in bloc[0].texte


def test_les_routes_des_zones(tmp_path, monkeypatch):
    monkeypatch.setattr("app.api.routes.charger_flags", lambda: {"export_calque": True})
    client = TestClient(app)
    source = _pdf(tmp_path)
    zones = [{"type": "conserver", "rect": [0, 0, 1, 0.5]}]
    assert client.post("/api/calque/zones", json={"chemin_pdf": source, "page": 1, "zones": zones}).status_code == 200
    lu = client.get("/api/calque/zones", params={"chemin_pdf": source, "page": 1}).json()
    assert lu["nb_pages"] == 2 and lu["zones"] == zones
    assert client.get("/api/calque/apercu", params={"chemin_pdf": source}).headers["content-type"] == "image/png"
    assert client.get("/api/calque/zones", params={"chemin_pdf": source, "page": 9}).status_code == 422


def test_une_zone_conserver_suit_la_rotation_de_la_page():
    page = fitz.open().new_page(width=300, height=400)
    page.set_rotation(90)
    texte = fitz.Rect(20, 20, 120, 40)                       # coordonnées non pivotées, comme l'extraction
    centre = fitz.Point(70, 30) * page.rotation_matrix       # là où l'utilisateur le voit et dessine sa zone
    x, y = centre.x / page.rect.width, centre.y / page.rect.height
    zone = {"type": "conserver", "rect": [x - 0.05, y - 0.05, x + 0.05, y + 0.05]}
    assert calque_runner._conservee(texte, page, [zone])
    assert not calque_runner._conservee(fitz.Rect(20, 300, 120, 320), page, [zone])


def test_scan_une_zone_conserver_au_milieu_d_une_ligne_n_est_pas_effacee():
    image = np.full((60, 300, 3), 255, np.uint8)
    for x0 in (20, 140, 220):
        image[20:40, x0:x0 + 40] = 0                          # deux mots et, entre eux, un logo
    mots = [calque_scan.Mot("Old", (20, 20, 60, 40), 90), calque_scan.Mot("Town", (220, 20, 260, 40), 90)]
    unite = calque_scan.UniteScan(page=0, texte="Old Town", lignes=[mots])
    fond = calque_scan.effacer(image, [unite], [(130, 10, 190, 50)])
    assert (fond[20:40, 140:180] == 0).all()


def test_scan_sans_la_langue_tesseract_le_calque_est_refuse_avant_de_traduire(tmp_path, monkeypatch, fausse_traduction):
    monkeypatch.setattr(calque_runner.shutil, "which", lambda nom: "/usr/bin/tesseract")
    monkeypatch.setattr(calque_runner, "_langues_tesseract", lambda: {"fra"})
    with pytest.raises(ErreurMetier, match="eng"):
        _lancer(_pdf(tmp_path, pages=1, scan=True))
    assert fausse_traduction == []



def test_un_texte_incline_est_repose_avec_la_meme_inclinaison(tmp_path):
    """Carte posée de biais : la traduction suit l'angle et le point de départ de la ligne d'origine."""
    doc = fitz.open()
    page = doc.new_page(width=300, height=400)
    depart = fitz.Point(40, 200)
    page.insert_text(depart, "HE IS GETTING TOO OLD", fontsize=10, fontname="helv", morph=(depart, fitz.Matrix(-2)))

    unite, = calque.extraire_unites(page)
    assert unite.angle == pytest.approx(2.0, abs=0.05)
    unite.traduit = "IL DEVIENT TROP VIEUX"
    assert calque.appliquer(page, [unite])[0].tient

    ligne, = [ln for b in page.get_text("dict")["blocks"] for ln in b.get("lines", [])]
    assert ligne["dir"] == pytest.approx((0.99939, 0.0349), abs=1e-3)
    assert ligne["spans"][0]["origin"] == pytest.approx(tuple(depart), abs=3)
