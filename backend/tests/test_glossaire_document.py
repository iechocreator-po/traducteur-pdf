import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.schemas import EtatJob, Langue
from app.services import glossaire, glossaire_suggestion, translation_runner
from app.services import glossaire_document as gd

TEXTE = ("# Alpha\n\nThe Troubleshooter enters Alpha Complex. A Troubleshooter obeys Friend Computer. "
         "Alpha\nComplex is safe. The place has a nice interface. " * 3)


@pytest.fixture(autouse=True)
def isolement(tmp_path, monkeypatch):
    monkeypatch.setattr(glossaire, "_FICHIER_GLOSSAIRE", str(tmp_path / "general.json"))
    monkeypatch.setattr(gd, "DOSSIER_MODELES", str(tmp_path / "modeles"))
    glossaire_suggestion._etats.clear()


@pytest.fixture
def doc(tmp_path):
    chemin = tmp_path / "Truth or Dare.md"
    chemin.write_text(TEXTE, encoding="utf-8")
    return str(chemin.resolve())


@pytest.fixture
def client():
    return TestClient(app)


def _sources(doc):
    return [t["source"] for t in gd.charger(doc)["termes"]]


# ── Service ──────────────────────────────────────────────────────────────────

def test_fichier_a_cote_du_document_partage_avec_sa_conversion(doc, tmp_path):
    gd.ajouter(doc, "Alpha Complex", None, "anglais", "français")
    assert (tmp_path / "Truth or Dare.glossaire.json").exists()
    assert gd.chemin_glossaire(str(tmp_path / "X_converti_md.md")) == gd.chemin_glossaire(str(tmp_path / "X.pdf"))


def test_doublon_refuse_sans_tenir_compte_de_la_casse(doc):
    gd.ajouter(doc, "Alpha  Complex")
    with pytest.raises(gd.TermeEnDouble):
        gd.ajouter(doc, "alpha complex", "Complexe Alpha")
    assert gd.charger(doc)["termes"][0]["cible"] is None


@pytest.mark.parametrize("source,cible", [("", None), ("a => b", None), ("Ok", "x => y"), ("x" * 101, None)])
def test_saisie_invalide(doc, source, cible):
    with pytest.raises(gd.TermeInvalide):
        gd.ajouter(doc, source, cible)


def test_le_store_reprend_si_le_fichier_disparait(doc, tmp_path):
    gd.ajouter(doc, "TNN")
    (tmp_path / "Truth or Dare.glossaire.json").unlink()
    assert _sources(doc) == ["TNN"]


def test_fichier_retouche_a_la_main_statut_inconnu_non_applique(doc, tmp_path):
    (tmp_path / "Truth or Dare.glossaire.json").write_text(
        json.dumps({"termes": [{"source": "Troubleshooter", "cible": "Dépanneur"}, "n'importe quoi", {}]}))
    assert gd.charger(doc)["termes"][0]["statut"] == "a_valider"
    assert gd.termes_pour("A Troubleshooter.", doc, "français") == []


def test_le_moteur_ne_recoit_que_les_acceptes_en_mots_entiers(doc):
    gd.ajouter(doc, "Ace")
    gd.ajouter(doc, "Troubleshooter", "Dépanneur", "anglais", "français")
    gd.ajouter_propositions(doc, [{"source": "Friend Computer"}], "anglais", "français")
    texte = "The place of Troubleshooters and Friend Computer."
    assert gd.termes_pour(texte, doc, "français") == ["Troubleshooter => Dépanneur"]


def test_le_document_remplace_le_general(doc):
    glossaire.sauvegarder_termes(["Troubleshooter", "PDF"])
    gd.ajouter(doc, "troubleshooter", "Dépanneur", "anglais", "français")
    assert gd.termes_pour("A Troubleshooter PDF", doc, "français") == ["troubleshooter => Dépanneur", "PDF"]


def test_autre_langue_cible_ignore_les_traductions_imposees(doc):
    gd.ajouter(doc, "Alpha Complex", None, "anglais", "français")
    gd.ajouter(doc, "Troubleshooter", "Dépanneur", "anglais", "français")
    assert gd.termes_pour("Troubleshooter in Alpha Complex", doc, "espagnol") == ["Alpha Complex"]


def test_ecarter_une_proposition_empeche_de_la_reproposer(doc):
    assert gd.ajouter_propositions(doc, [{"source": "TNN"}], "anglais", "français") == 1
    gd.supprimer(doc, "tnn")
    assert gd.ajouter_propositions(doc, [{"source": "TNN"}], "anglais", "français") == 0
    gd.ajouter(doc, "TNN")                      # l'utilisateur peut toujours le saisir
    assert _sources(doc) == ["TNN"]


def test_import_ajouter_puis_remplacer(doc):
    gd.ajouter(doc, "TNN", "RTN")
    bilan = gd.importer(doc, gd.lire_contenu("TNN\nHurt => Blessé\n => vide\n", "liste"))
    assert bilan == {"ajoutes": 1, "doublons": 1, "rejetes": 1}
    assert gd.charger(doc)["termes"][0]["cible"] == "RTN"
    gd.importer(doc, [{"source": "Massagebot"}], mode="remplacer")
    assert _sources(doc) == ["Massagebot"]
    with pytest.raises(gd.TermeInvalide):
        gd.importer(doc, [], mode="remplacer")


@pytest.mark.parametrize("format_", ["json", "csv"])
def test_export_reimportable_sans_les_propositions(doc, tmp_path, format_):
    gd.ajouter(doc, "Health Boxes", "Cases de santé", "anglais", "français")
    gd.ajouter(doc, "=cmd", None)
    gd.ajouter_propositions(doc, [{"source": "TNN"}], "anglais", "français")
    contenu = gd.exporter(doc, format_)
    assert "TNN" not in contenu
    if format_ == "csv":
        assert "\n'=cmd;" in contenu
    autre = str(tmp_path / "autre.md")
    gd.importer(autre, gd.lire_contenu(contenu, format_))
    assert [(t["source"], t["cible"]) for t in gd.charger(autre)["termes"]] == [
        ("Health Boxes", "Cases de santé"), ("=cmd", None)]


def test_glossaire_nomme_reutilise_par_un_document(doc, tmp_path):
    gd.ajouter(doc, "TNN")
    gd.creer("../Paranoia: base", f"document:{doc}")
    autre = str(tmp_path / "autre.md")
    ids = [s["id"] for s in gd.reutilisables(autre)]
    assert ids == ["modele:Paranoia base"]
    gd.importer(autre, gd.entrees_de(ids[0], autre))
    assert _sources(autre) == ["TNN"]
    with pytest.raises(gd.TermeInvalide):
        gd.entrees_de("document:/etc/passwd", autre)


# ── Moteur ───────────────────────────────────────────────────────────────────

def _etat(doc):
    return EtatJob(job_id="j", chemin_pdf=doc, chemin_sortie=doc + ".out.md", langue_source=Langue("anglais"),
                   langue_cible=Langue("français"), modele_ollama="m", statut="en_cours")


def test_moteur_impose_le_terme_et_le_change_de_cle_de_cache(doc, monkeypatch):
    recus = []

    def faux(texte, modele, ls, lc, termes_a_conserver=None, **_):
        recus.append(termes_a_conserver)
        return "Un Dépanneur arrive."

    monkeypatch.setattr(translation_runner, "traduire_texte", faux)
    cache: dict[str, str] = {}
    etat = _etat(doc)
    translation_runner._traduire_avec_controle("A Troubleshooter arrives.", etat, cache, "1")
    gd.ajouter(doc, "Troubleshooter", "Dépanneur", "anglais", "français")
    translation_runner._traduire_avec_controle("A Troubleshooter arrives.", etat, cache, "1")
    assert recus == [[], ["Troubleshooter => Dépanneur"]]   # ajouter un terme retraduit le morceau
    assert not etat.avertissements


# ── Propositions de l'IA et occurrences ──────────────────────────────────────

def test_filtre_des_propositions():
    texte = "Alpha Complex and Troubleshooters. Alpha Complex, a Troubleshooter. Once: Zorg. TNN TNN"
    candidats = [{"source": s} for s in
                 ("Alpha Complex", "Troubleshooter", "Troubleshooters", "Zorg", "Inventé", "TNN", "42")]
    retenus = glossaire_suggestion.filtrer(candidats, texte, connus=["tnn"])
    assert [r["source"] for r in retenus] == ["Alpha Complex", "Troubleshooter"]


def test_decoupage_ne_perd_rien():
    texte = "Une phrase. " * 100
    extraits = glossaire_suggestion.decouper(texte, 200)
    assert all(len(e) <= 200 for e in extraits)
    assert " ".join(extraits) == texte.strip()


def test_occurrences_et_texte_illisible(doc, tmp_path):
    assert glossaire_suggestion.compter(["Alpha Complex"], doc) == {"Alpha Complex": 6}
    extrait = glossaire_suggestion.occurrences(doc, "Alpha Complex")[0]
    assert extrait["terme"] == "Alpha Complex" and extrait["page"] is None
    casse = tmp_path / "casse.pdf"
    casse.write_bytes(b"pas un pdf")
    assert glossaire_suggestion.compter(["x"], str(casse)) == {"x": None}


def _lancer_en_direct(monkeypatch, reponse):
    monkeypatch.setattr(glossaire_suggestion, "soumettre_travail", lambda job_id, travail: travail())
    monkeypatch.setattr(glossaire_suggestion, "_generer_valide", reponse)


def test_suggestions_ajoutees_a_valider(doc, monkeypatch):
    def reponse(modele, system, prompt, schema, plafond=None):
        return schema(termes=[{"terme": "Alpha Complex", "traduction": "", "type": "nom_propre"},
                              {"terme": "Troubleshooter", "traduction": "Dépanneur", "type": "terme_jeu"},
                              {"terme": "Inventé", "traduction": ""}])

    _lancer_en_direct(monkeypatch, reponse)
    etat = glossaire_suggestion.lancer(doc, "m", "anglais", "français")
    assert (etat["statut"], etat["ajoutes"]) == ("termine", 2)
    assert {t["statut"] for t in gd.charger(doc)["termes"]} == {"a_valider"}
    assert gd.termes_pour(TEXTE, doc, "français") == []
    gd.traiter_propositions(doc, accepter=True)
    assert "Troubleshooter => Dépanneur" in gd.termes_pour(TEXTE, doc, "français")


def test_suggestions_ollama_en_panne(doc, monkeypatch):
    def panne(*a, **k):
        raise ConnectionError("Ollama arrêté")

    _lancer_en_direct(monkeypatch, panne)
    etat = glossaire_suggestion.lancer(doc, "m", "anglais", "français")
    assert etat["statut"] == "erreur" and "Ollama" in etat["message"]
    assert etat["ajoutes"] is None


# ── Routes ───────────────────────────────────────────────────────────────────

def test_routes_parcours_complet(client, doc):
    corps = {"chemin_source": doc, "source": "Troubleshooter", "cible": "Dépanneur",
             "langue_source": "anglais", "langue_cible": "français"}
    assert client.post("/api/glossaire-document/termes", json=corps).status_code == 200
    assert client.post("/api/glossaire-document/termes", json=corps).status_code == 409
    lu = client.get("/api/glossaire-document", params={"chemin_source": doc}).json()
    assert lu["termes"][0]["vu"] == 6 and lu["suggestion"] is None

    r = client.patch("/api/glossaire-document/termes",
                     json={"chemin_source": doc, "source": "troubleshooter", "cible": ""})
    assert r.json()["cible"] is None
    r = client.patch("/api/glossaire-document/termes", json={"chemin_source": doc, "source": "absent"})
    assert r.status_code == 404

    r = client.post("/api/glossaire-document/import", json={"chemin_source": doc, "contenu": "TNN\nHurt => Blessé"})
    assert r.json()["ajoutes"] == 2
    assert client.post("/api/glossaire-document/import", json={"chemin_source": doc}).status_code == 422
    export = client.get("/api/glossaire-document/export", params={"chemin_source": doc, "format": "csv"})
    assert "Hurt;Blessé" in export.text
    r = client.get("/api/glossaire-document/occurrences", params={"chemin_source": doc, "terme": "Friend Computer"})
    assert len(r.json()["extraits"]) == 3
    r = client.delete("/api/glossaire-document/termes", params={"chemin_source": doc, "source": "TNN"})
    assert r.status_code == 200
    assert client.get("/api/glossaire-document/reutilisables", params={"chemin_source": doc}).status_code == 200


def test_routes_gardes(client, doc):
    r = client.post("/api/glossaire-document/termes", json={"chemin_source": "relatif.md", "source": "x"})
    assert r.status_code == 422
    r = client.post("/api/glossaire-document/termes",
                    json={"chemin_source": doc, "source": "x"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_proposition_au_pluriel_ramenee_au_singulier_employe():
    texte = "Troubleshooters arrive. A Troubleshooter leaves. Sadlands, the Sadlands."
    retenus = glossaire_suggestion.filtrer([{"source": "Troubleshooters"}, {"source": "Sadlands"}], texte, connus=[])
    assert sorted(r["source"] for r in retenus) == ["Sadlands", "Troubleshooter"]


def test_un_glossaire_se_cree_se_clone_se_renomme_et_se_supprime(doc, client):
    gd.ajouter(doc, "Alpha Complex", None, "anglais", "français")
    a = client.post("/api/glossaires", json={"depuis": f"document:{doc}", "nom": "Paranoia"}).json()
    assert a == {"id": "modele:Paranoia", "nom": "Paranoia", "nb_termes": 1}
    b = client.post("/api/glossaires", json={"depuis": a["id"]}).json()
    c = client.post("/api/glossaires", json={"depuis": a["id"]}).json()
    assert [b["nom"], c["nom"]] == ["Paranoia (copie)", "Paranoia (copie 2)"]
    # la copie se modifie sans toucher à l'original
    client.post("/api/glossaire-document/termes", json={"chemin_source": b["id"], "source": "Friend Computer"})
    assert len(gd.charger(b["id"])["termes"]) == 2 and len(gd.charger(a["id"])["termes"]) == 1
    assert client.patch("/api/glossaires", json={"id": b["id"], "nom": "Jeu"}).json()["id"] == "modele:Jeu"
    assert client.patch("/api/glossaires", json={"id": "modele:Jeu", "nom": "Paranoia"}).status_code == 409
    assert client.delete("/api/glossaires", params={"id": "modele:Jeu"}).status_code == 200
    assert gd.charger("modele:Jeu")["termes"] == []        # le double du store ne le fait pas revivre
    noms = [m["nom"] for m in client.get("/api/glossaires").json()["modeles"]]
    assert noms == ["Paranoia", "Paranoia (copie 2)"]


@pytest.mark.parametrize("identifiant", ["modele:../secret", "modele:a/b", "modele:absent"])
def test_un_identifiant_de_glossaire_ne_sort_pas_de_son_dossier(client, identifiant):
    reponse = client.get("/api/glossaire-document", params={"chemin_source": identifiant})
    assert reponse.status_code in (404, 422)
    assert client.delete("/api/glossaires", params={"id": identifiant}).status_code in (404, 422)


def test_le_general_se_copie_et_un_nom_pris_est_refuse(monkeypatch):
    monkeypatch.setattr(gd.glossaire, "charger_termes", lambda: ["TNN", "Labyrinth tile => tuile Labyrinthe"])
    assert gd.creer("Base", "general")["nb_termes"] == 2
    assert {t["source"]: t["cible"] for t in gd.charger("modele:Base")["termes"]} == {
        "TNN": None, "Labyrinth tile": "tuile Labyrinthe"}
    with pytest.raises(gd.TermeEnDouble):
        gd.creer("Base")
    with pytest.raises(gd.TermeInvalide):
        gd.creer(None)
