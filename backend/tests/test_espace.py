"""Espace disque : ne jeter que le régénérable, ne rien toucher pendant un traitement."""

import os

import pytest

from app.services import bibliotheque, espace, store, uploads

ID = "0123456789abcdef"


@pytest.fixture
def dossier(tmp_path, monkeypatch):
    monkeypatch.setattr(espace, "CORBEILLE", str(tmp_path / "corbeille"))
    monkeypatch.setattr(espace, "DOSSIER_PROCESSED", str(tmp_path / "processed"))
    monkeypatch.setattr(espace, "DELAI_REPOS_SECONDES", -60)
    d = os.path.join(uploads.DOSSIER_UPLOADS, ID)
    os.makedirs(d)
    return d


def ecrire(dossier, nom, texte="x"):
    chemin = os.path.join(dossier, nom)
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "w", encoding="utf-8") as f:
        f.write(texte)
    return chemin


def restants(dossier):
    return set(os.listdir(dossier))


def test_nettoyer_ne_jette_que_le_regenerable(dossier):
    gardes = ["Mon livre.pdf", "Mon livre_traduit_q.md", "Mon livre_traduit_q.cache.json",
              "Mon livre_traduit_q_signe.pdf", "Mon livre_traduit_q_calque.pdf",
              "orphelin_mise_en_page.pdf", "Mon livre_images/a.png", "Autre nom_images/b.png"]
    for nom in gardes:
        ecrire(dossier, nom)
    ecrire(dossier, "Mon livre_converti_py.md", "![](Mon%20livre_images/a.png) ![](Autre nom_images/b.png)")
    for nom in ["Mon livre_traduit_q_mise_en_page.pdf", "Mon livre_traduit_q_interactif.html",
                "Mon livre_traduit_q.errors.log", "Orpheline_images/c.png"]:
        ecrire(dossier, nom)

    avant = restants(dossier)
    assert espace.nettoyer(ID)["ignores"] == []
    assert avant - restants(dossier) == {
        "Mon livre_traduit_q_mise_en_page.pdf", "Mon livre_traduit_q_interactif.html",
        "Mon livre_traduit_q.errors.log", "Orpheline_images",
    }


def test_source_au_nom_d_export_conservee(dossier):
    ecrire(dossier, "a.md")
    source = ecrire(dossier, "a_mise_en_page.pdf")
    bibliotheque.enregistrer_document(source, os.path.join(dossier, "s.md"), "q", "en", "fr")
    espace.nettoyer(ID)
    assert os.path.exists(source)


@pytest.mark.parametrize("statut", ["en_cours", "en_attente"])
def test_traitement_en_cours_refuse(dossier, statut):
    ecrire(dossier, "a.errors.log")
    ecrire(dossier, "a.state.json", '{"statut": "%s"}' % statut)
    assert espace.nettoyer(ID)["ignores"]
    with pytest.raises(espace.EspaceRefuse):
        espace.supprimer_dossier(ID)
    assert "a.errors.log" in restants(dossier)


def test_fichier_recent_refuse(dossier, monkeypatch):
    monkeypatch.setattr(espace, "DELAI_REPOS_SECONDES", 120)
    ecrire(dossier, "a.errors.log")
    with pytest.raises(espace.EspaceRefuse):
        espace.supprimer_dossier(ID)


def test_supprimer_dossier_oublie_registre_et_store(dossier, tmp_path):
    source = ecrire(dossier, "a.pdf")
    sortie = ecrire(dossier, "a_traduit_q.md")
    bibliotheque.enregistrer_document(source, sortie, "q", "en", "fr")
    store.ecrire_etat(sortie, "{}")
    store.ecrire_morceau(sortie, "cle", "texte")
    voisin = os.path.join(uploads.DOSSIER_UPLOADS, "f" * 16, "b.md")
    store.ecrire_etat(voisin, "{}")

    espace.supprimer_dossier(ID)

    assert not os.path.exists(dossier)
    assert bibliotheque._charger() == []
    assert store.lire_etat(sortie) is None
    assert store.lire_morceaux(sortie) == {}
    assert store.lire_etat(voisin) == "{}"
    assert any("a_traduit_q.md" in f for _, _, f in os.walk(tmp_path / "corbeille"))


@pytest.mark.parametrize("identifiant", ["..", "../..", "0123", "ffffffffffffffff"])
def test_identifiant_hors_uploads_refuse(dossier, identifiant):
    with pytest.raises(espace.EspaceRefuse):
        espace.supprimer_dossier(identifiant)
