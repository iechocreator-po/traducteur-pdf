"""Moteurs d'image (E16, #619 ComfyUI local, #620 API cloud) : testés avec un FAUX serveur HTTP local.

Aucun test n'atteint un vrai ComfyUI ni une vraie API cloud : le cloud n'est donc PAS vérifié avec une vraie clé.
"""

import base64
import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app
from app.models.schemas import EtatJobIllustration, IllustrationChapitre, SceneIllustrable, StatutJob
from app.services import illustration_images, illustration_moteurs as mo, illustration_runner

client = TestClient(app)


def _png():
    t = io.BytesIO()
    Image.new("RGB", (16, 12), (10, 120, 60)).save(t, "PNG")
    return t.getvalue()


class Faux:
    """Faux serveur : ComfyUI (/system_stats, /object_info, /prompt, /history, /view) et OpenAI (/images/generations)."""

    modeles = ("gpt-4o", "gpt-image-2.6-flare", "gpt-image-1", "text-embedding-3-small", "dall-e-3")

    def __init__(self, statut_cloud=200, corps_cloud=None, checkpoints=("modele.safetensors",)):
        self.requetes: list[dict] = []
        self.statut_cloud, self.checkpoints = statut_cloud, list(checkpoints)
        self.corps_cloud = corps_cloud
        faux = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _rep(self, code, corps, type_="application/json"):
                octets = corps if isinstance(corps, bytes) else json.dumps(corps).encode()
                self.send_response(code)
                self.send_header("Content-Type", type_)
                self.send_header("Content-Length", str(len(octets)))
                self.end_headers()
                self.wfile.write(octets)

            def do_GET(self):
                faux.requetes.append({"get": self.path})
                if self.path == "/system_stats":
                    self._rep(200, {"system": {}})
                elif self.path.startswith("/object_info/CheckpointLoaderSimple"):
                    self._rep(200, {"CheckpointLoaderSimple": {"input": {"required": {"ckpt_name": [faux.checkpoints]}}}})
                elif self.path.startswith("/history/"):
                    self._rep(200, {"abc": {"status": {"status_str": "success"},
                                            "outputs": {"7": {"images": [{"filename": "a.png", "subfolder": "", "type": "output"}]}}}})
                elif self.path == "/models":
                    faux.requetes.append({"get": "/models", "auth": self.headers.get("Authorization")})
                    self._rep(faux.statut_cloud, {"data": [{"id": i} for i in faux.modeles]} if faux.statut_cloud == 200 else {"error": {"message": "x"}})
                elif self.path.startswith("/view"):
                    self._rep(200, _png(), "image/png")
                else:
                    self._rep(404, {})

            def do_POST(self):
                corps = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                faux.requetes.append({"post": self.path, "corps": corps, "auth": self.headers.get("Authorization")})
                if self.path == "/prompt":
                    self._rep(200, {"prompt_id": "abc"})
                elif self.path == "/images/generations":
                    if faux.corps_cloud is not None:
                        self._rep(faux.statut_cloud, faux.corps_cloud)
                    else:
                        self._rep(faux.statut_cloud, {"data": [{"b64_json": base64.b64encode(_png()).decode()}]})
                else:
                    self._rep(404, {})

        self.serveur = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.serveur.server_port}"
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()

    def posts(self):
        return [r for r in self.requetes if "post" in r]

    def fermer(self):
        self.serveur.shutdown()
        self.serveur.server_close()


@pytest.fixture
def faux():
    f = Faux()
    yield f
    f.fermer()


# ── Réglages ────────────────────────────────────────────────────────────────────

def test_la_cle_n_est_jamais_renvoyee_et_les_adresses_sont_validees():
    pub = mo.enregistrer_reglages(cloud_cle="sk-secret-123")
    assert pub["cloud_cle_definie"] is True and "sk-secret" not in json.dumps(pub)
    assert "sk-secret" not in json.dumps(mo.reglages_publics())
    with pytest.raises(ValueError, match="cet ordinateur"):
        mo.enregistrer_reglages(comfyui_url="http://192.168.1.20:8188")
    with pytest.raises(ValueError, match="https"):
        mo.enregistrer_reglages(cloud_url="http://api.exemple.org/v1")
    with pytest.raises(ValueError):
        mo.enregistrer_reglages(comfyui_url="http://user:pw@127.0.0.1:8188")
    with pytest.raises(ValueError):
        mo.enregistrer_reglages(cloud_cle="a b")
    assert mo.enregistrer_reglages(comfyui_url="http://localhost:9000/")["comfyui_url"] == "http://localhost:9000"


def test_le_consentement_exige_une_cle_et_retirer_la_cle_le_retire():
    with pytest.raises(ValueError, match="clé"):
        mo.enregistrer_consentement_cloud(True)
    mo.enregistrer_reglages(cloud_cle="k")
    assert mo.enregistrer_consentement_cloud(True)["cloud_autorise"] is True
    pub = mo.enregistrer_reglages(retirer_cle=True)
    assert pub["cloud_cle_definie"] is False and pub["cloud_autorise"] is False and pub["cloud_date"] is None


def test_tailles():
    assert mo.taille_comfyui("3:2") == (1216, 832) and mo.taille_comfyui("1:1") == (1024, 1024)
    assert mo.taille_comfyui("9:16")[0] < mo.taille_comfyui("9:16")[1]
    assert (mo.taille_cloud("3:2"), mo.taille_cloud("1:1"), mo.taille_cloud("2:3")) == ("1536x1024", "1024x1024", "1024x1536")
    assert mo.taille_cloud("nimporte quoi") == "1536x1024"


# ── ComfyUI (#619) ──────────────────────────────────────────────────────────────

def test_comfyui_genere_une_image_avec_le_prompt_la_taille_et_le_premier_modele(faux):
    m = mo.MoteurComfyUI(faux.url)
    assert m.etat().disponible
    assert m.generer("a woman on a quay", "3:2") == _png()
    flux = faux.posts()[0]["corps"]["prompt"]
    assert flux["2"]["inputs"]["text"] == "a woman on a quay"
    assert flux["1"]["inputs"]["ckpt_name"] == "modele.safetensors"
    assert (flux["4"]["inputs"]["width"], flux["4"]["inputs"]["height"]) == (1216, 832)


def test_comfyui_utilise_le_modele_choisi_dans_les_reglages(faux):
    mo.MoteurComfyUI(faux.url, "autre.safetensors").generer("x", "1:1")
    assert faux.posts()[0]["corps"]["prompt"]["1"]["inputs"]["ckpt_name"] == "autre.safetensors"


def test_comfyui_sans_aucun_modele_installe_le_dit(faux):
    faux.checkpoints = []
    with pytest.raises(mo.GenerationEchouee, match="aucun modèle"):
        mo.MoteurComfyUI(faux.url).generer("x", "1:1")
    assert faux.posts() == []


def test_comfyui_absent_message_honnete_sans_image_factice():
    m = mo.MoteurComfyUI("http://127.0.0.1:1")      # port fermé
    e = m.etat()
    assert e.disponible is False and "non joignable" in e.raison
    with pytest.raises(mo.MoteurIndisponible, match="pas joignable"):
        m.generer("x", "1:1")


# ── API cloud (#620) ────────────────────────────────────────────────────────────

def test_cloud_sans_cle_ou_sans_consentement_n_envoie_rien(faux):
    for cle, ok in (("", False), ("k", False), ("", True)):
        m = mo.MoteurCloud(faux.url, "gpt-image-1", cle, ok)
        assert m.etat().disponible is False
        with pytest.raises(mo.MoteurIndisponible):
            m.generer("texte du récit", "3:2")
    assert faux.requetes == [], "rien n'a quitté le poste sans clé ET consentement"


def test_cloud_avec_cle_et_consentement_envoie_le_bon_appel(faux):
    m = mo.MoteurCloud(faux.url, "gpt-image-1", "sk-abc", True)
    assert m.generer("a quay at dawn, gouache", "1:1") == _png()
    r = faux.posts()[0]
    assert r["post"] == "/images/generations" and r["auth"] == "Bearer sk-abc"
    assert r["corps"] == {"model": "gpt-image-1", "prompt": "a quay at dawn, gouache", "size": "1024x1024", "n": 1}


@pytest.mark.parametrize("code,attendu", [(401, "refusé la clé"), (403, "refusé la clé"), (429, "429"), (500, "HTTP 500")])
def test_cloud_erreurs_lisibles_sans_fuite_de_la_cle(code, attendu):
    f = Faux(statut_cloud=code, corps_cloud={"error": {"message": "mauvaise clé sk-abc fournie"}})
    try:
        with pytest.raises(mo.GenerationEchouee) as e:
            mo.MoteurCloud(f.url, "m", "sk-abc", True).generer("p", "1:1")
        assert attendu in str(e.value) and "sk-abc" not in str(e.value)
    finally:
        f.fermer()


@pytest.mark.parametrize("corps", [{"data": []}, {"data": [{"url": "https://x/y.png"}]}, {"data": [{"b64_json": "!!pas du base64"}]}, {}])
def test_cloud_reponse_inexploitable_n_est_pas_une_image(corps):
    f = Faux(corps_cloud=corps)
    try:
        with pytest.raises(mo.GenerationEchouee, match="exploitable"):
            mo.MoteurCloud(f.url, "m", "k", True).generer("p", "1:1")
    finally:
        f.fermer()


# ── Génération en file et routes ────────────────────────────────────────────────

def _doc(tmp_path):
    sortie = tmp_path / "livre.md"
    sortie.write_text("# x\n", encoding="utf-8")
    sc = SceneIllustrable(id="0-1", titre="t", lieu="Le port", personnages=["Maëlle"], action="a", ambiance="b",
                          description_visuelle="A woman on a quay.")
    illustration_runner.sauvegarder_etat(EtatJobIllustration(
        job_id="j", chemin_sortie=str(sortie), modele_ollama="m", statut=StatutJob.TERMINE,
        chapitres=[IllustrationChapitre(index=0, titre="A", analyse=True, etape="termine", scenes=[sc])]))
    return str(sortie)


@pytest.fixture
def doc(tmp_path, monkeypatch):
    from app.api import routes

    monkeypatch.setattr(routes, "charger_flags", lambda: {"illustration_recit": True})
    return _doc(tmp_path)


def _attendre(job_id):
    fin = time.time() + 15
    while time.time() < fin:
        g = client.get("/api/illustration/generer/statut", params={"job_id": job_id}).json()
        if g["statut"] in ("termine", "erreur", "annule"):
            return g
        time.sleep(0.05)
    raise AssertionError("génération jamais terminée")


def test_route_generer_comfyui_rattache_l_image_et_n_envoie_pas_les_parametres_midjourney(doc, faux):
    mo.enregistrer_reglages(comfyui_url=faux.url)
    moteurs = client.get("/api/illustration/moteurs").json()
    assert {m["id"]: m["disponible"] for m in moteurs["moteurs"]} == {"comfyui": True, "cloud": False}
    rep = client.post("/api/illustration/generer", json={
        "chemin_md": doc, "scene": "0-1", "moteur": "comfyui", "options": {"ratio": "3:2", "style": "gouache"}})
    assert rep.status_code == 200
    assert _attendre(rep.json()["job_id"])["statut"] == "termine"
    assert illustration_images.trouver_image(doc, "0-1")
    texte = faux.posts()[0]["corps"]["prompt"]["2"]["inputs"]["text"]
    assert texte == "gouache, A woman on a quay" and "--ar" not in texte


def test_route_generer_moteur_absent_donne_409_sans_image_ni_repli(doc):
    mo.enregistrer_reglages(comfyui_url="http://127.0.0.1:1", cloud_cle="k")
    mo.enregistrer_consentement_cloud(True)
    rep = client.post("/api/illustration/generer", json={"chemin_md": doc, "scene": "0-1", "moteur": "comfyui"})
    assert rep.status_code == 409 and "non joignable" in rep.json()["detail"]
    assert illustration_images.trouver_image(doc, "0-1") is None


def test_route_generer_cloud_sans_consentement_409_et_rien_envoye(doc, faux):
    mo.enregistrer_reglages(cloud_url=faux.url, cloud_cle="k")
    rep = client.post("/api/illustration/generer", json={"chemin_md": doc, "scene": "0-1", "moteur": "cloud"})
    assert rep.status_code == 409 and "Consentement" in rep.json()["detail"]
    assert faux.requetes == []


def test_consentement_retire_entre_la_demande_et_l_envoi_rien_ne_part(doc, faux, monkeypatch):
    mo.enregistrer_reglages(cloud_url=faux.url, cloud_cle="k")
    mo.enregistrer_consentement_cloud(True)
    en_file = []
    monkeypatch.setattr("app.services.job_manager.soumettre_travail", lambda job_id, f: en_file.append((job_id, f)))
    rep = client.post("/api/illustration/generer", json={"chemin_md": doc, "scene": "0-1", "moteur": "cloud"})
    assert rep.status_code == 200
    mo.enregistrer_consentement_cloud(False)          # l'utilisateur retire son accord pendant que le travail attend
    en_file[0][1]()
    g = mo.etat_generation(rep.json()["job_id"])
    assert g["statut"] == "erreur" and "Consentement" in g["erreur"]
    assert faux.requetes == []


def test_route_generer_cloud_complet_avec_faux_serveur(doc, faux):
    mo.enregistrer_reglages(cloud_url=faux.url, cloud_cle="sk-test")
    mo.enregistrer_consentement_cloud(True)
    rep = client.post("/api/illustration/generer", json={"chemin_md": doc, "scene": "0-1", "moteur": "cloud"})
    assert _attendre(rep.json()["job_id"])["statut"] == "termine"
    assert illustration_images.trouver_image(doc, "0-1")


def test_scene_inconnue_moteur_inconnu_et_flag_eteint(doc, monkeypatch):
    assert client.post("/api/illustration/generer", json={"chemin_md": doc, "scene": "9-9", "moteur": "comfyui"}).status_code == 422
    assert client.post("/api/illustration/generer", json={"chemin_md": doc, "scene": "0-1", "moteur": "midjourney"}).status_code == 422
    from app.api import routes

    monkeypatch.setattr(routes, "charger_flags", lambda: {"illustration_recit": False})
    for methode, route in (("get", "moteurs"), ("get", "generer/statut")):
        assert getattr(client, methode)(f"/api/illustration/{route}", params={"job_id": "x"}).status_code == 403
    assert client.put("/api/illustration/reglages", json={}).status_code == 403
    assert client.post("/api/illustration/reglages/cloud", json={"autorise": True}).status_code == 403
    assert client.post("/api/illustration/reglages/cloud/verifier").status_code == 403


def test_les_reglages_par_l_api_ne_fuient_pas_la_cle(doc):
    rep = client.put("/api/illustration/reglages", json={"cloud_cle": "sk-top-secret", "comfyui_checkpoint": "m.safetensors"})
    assert rep.status_code == 200 and "sk-top" not in rep.text
    assert "sk-top" not in client.get("/api/illustration/moteurs").text
    assert client.put("/api/illustration/reglages", json={"comfyui_url": "http://10.0.0.5:8188"}).status_code == 422


# ── Vérification de la clé et des modèles (#620) ────────────────────────────────

def test_verifier_liste_les_modeles_d_image_sans_envoyer_de_texte(faux):
    v = mo.MoteurCloud(faux.url, "gpt-image-1", "sk-abc", False).verifier()      # même sans consentement : aucun texte ne part
    assert v["cle_acceptee"] is True and v["modele_regle_liste"] is True
    assert v["modeles_image"] == ["dall-e-3", "gpt-image-1", "gpt-image-2.6-flare"], "seuls les modèles d'image, triés"
    assert faux.posts() == [] and faux.requetes[-1]["auth"] == "Bearer sk-abc"


def test_verifier_signale_un_modele_regle_absent_de_la_liste(faux):
    v = mo.MoteurCloud(faux.url, "gpt-image-0", "k", True).verifier()
    assert v["modele_regle_liste"] is False and v["modele_regle"] == "gpt-image-0"


def test_verifier_sans_cle_ou_avec_cle_refusee(faux):
    with pytest.raises(mo.MoteurIndisponible, match="Aucune clé"):
        mo.MoteurCloud(faux.url, "m", "", True).verifier()
    f = Faux(statut_cloud=401)
    try:
        with pytest.raises(mo.GenerationEchouee, match="refusé la clé"):
            mo.MoteurCloud(f.url, "m", "sk-abc", True).verifier()
    finally:
        f.fermer()


def test_modele_refuse_oriente_vers_la_verification():
    f = Faux(statut_cloud=404, corps_cloud={"error": {"message": "The model `gpt-image-0` does not exist"}})
    try:
        with pytest.raises(mo.GenerationEchouee, match="Vérifier la clé"):
            mo.MoteurCloud(f.url, "gpt-image-0", "sk-abc", True).generer("p", "1:1")
    finally:
        f.fermer()


def test_route_verifier_ne_fuit_pas_la_cle_et_dit_les_erreurs(doc, faux):
    assert client.put("/api/illustration/reglages", json={"cloud_url": faux.url}).status_code == 200
    r = client.post("/api/illustration/reglages/cloud/verifier")
    assert r.status_code == 409 and "Aucune clé" in r.json()["detail"], "sans clé : rien n'est envoyé"
    client.put("/api/illustration/reglages", json={"cloud_cle": "sk-secret-123"})
    r = client.post("/api/illustration/reglages/cloud/verifier")
    assert r.status_code == 200 and "gpt-image-1" in r.json()["modeles_image"] and "sk-secret" not in r.text
    faux.statut_cloud = 401
    r = client.post("/api/illustration/reglages/cloud/verifier")
    assert r.status_code == 502 and "refusé la clé" in r.json()["detail"] and "sk-secret" not in r.text
