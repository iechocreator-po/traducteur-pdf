"""Les cinq défauts relevés par la revue des correctifs de l'audit."""
import pymupdf
import pytest

from app.models.schemas import EtatJob, Langue
from app.services import pdf_extractor, signature
from app.services import translation_runner as tr


def _pdf(chemin, textes, signets=None):
    doc = pymupdf.open()
    for t in textes:
        doc.new_page().insert_text((72, 72), t)
    if signets:
        doc.set_toc(signets)
    doc.save(str(chemin))
    doc.close()
    return str(chemin)


def test_une_copie_signee_d_avant_la_marque_reste_signable(tmp_path):
    _pdf(tmp_path / "bail.pdf", ["original"])
    copie = _pdf(tmp_path / "bail_signe.pdf", ["signé avant la marque"])

    assert signature.chemin_signe(copie) == copie


@pytest.fixture
def moteur(monkeypatch):
    """Traduction immédiate et sans Ollama ; l'extraction rend le texte posé dans `source["texte"]`."""
    source = {"texte": ""}
    monkeypatch.setattr(tr, "traduire_texte", lambda t, *a, **k: "FR " + t)
    monkeypatch.setattr(tr, "soumettre_travail", lambda job_id, travail: travail())
    monkeypatch.setattr(pdf_extractor, "extraire_texte", lambda c, e="pymupdf4llm": source["texte"])
    return source


def _chapitres(version):
    return ("# Alpha\n\n" + f"alpha text version {version}. " * 5
            + "\n\n# Bravo\n\n" + f"bravo text version {version}. " * 5 + "\n")


def _lancer(chemin, chapitres):
    return tr.demarrer_traduction(chemin, Langue.ANGLAIS, Langue.FRANCAIS, "m:1", chapitres_selectionnes=chapitres)


def test_un_pdf_remplace_ne_se_poursuit_pas(tmp_path, moteur):
    signets = [[1, "Alpha", 1], [1, "Bravo", 2]]
    pdf = _pdf(tmp_path / "doc.pdf", ["a", "b"], signets)
    moteur["texte"] = _chapitres("ONE")
    _lancer(pdf, [0])

    _pdf(tmp_path / "doc.pdf", ["c", "d"], signets)
    moteur["texte"] = _chapitres("TWO")

    with pytest.raises(tr.SourceModifiee):
        _lancer(pdf, [1])
    assert "TWO" not in open(tr.build_output_path(pdf, "m:1"), encoding="utf-8").read()


def test_le_meme_pdf_se_poursuit(tmp_path, moteur):
    pdf = _pdf(tmp_path / "doc.pdf", ["a", "b"], [[1, "Alpha", 1], [1, "Bravo", 2]])
    moteur["texte"] = _chapitres("ONE")
    _lancer(pdf, [0])
    _lancer(pdf, [1])

    sortie = open(tr.build_output_path(pdf, "m:1"), encoding="utf-8").read()
    assert "alpha text" in sortie and "bravo text" in sortie


def test_une_seconde_tentative_coupee_garde_la_premiere(tmp_path, monkeypatch):
    appels = []

    def traducteur(texte, *a, **k):
        appels.append(1)
        if len(appels) == 1:
            return "mot " * 20
        raise tr.ReponseCoupee("plafond")

    monkeypatch.setattr(tr, "traduire_texte", traducteur)
    etat = EtatJob(job_id="j", chemin_pdf=str(tmp_path / "a.md"), chemin_sortie=str(tmp_path / "a_traduit.md"),
                   modele_ollama="m", langue_source=Langue.ANGLAIS, langue_cible=Langue.FRANCAIS, statut="en_cours",
                   derniere_section_completee=0, total_sections=1, total_pages=0, total_mots=0, mots_traduits=0,
                   temps_debut=0.0)

    assert tr._traduire_avec_controle(("word " * 400).strip(), etat, {}, "essai").startswith("mot mot")
    assert etat.avertissements


def test_la_planification_refuse_un_chapitre_sans_texte(tmp_path, monkeypatch):
    chapitres = [{"index": 0, "titre": "A", "niveau": 1, "contenu": "texte"},
                 {"index": 1, "titre": "B", "niveau": 1, "contenu": ""}]
    monkeypatch.setattr(tr, "_chapitres_ou_implicite", lambda s, e: (chapitres, False))

    with pytest.raises(tr.SelectionInvalide):
        tr.verifier_selection_document(str(tmp_path / "x.pdf"), "pymupdf4llm", [1])


@pytest.mark.parametrize("choix", [[0], [1]])
def test_signets_introuvables_un_choix_partiel_est_refuse(tmp_path, moteur, choix):
    pdf = _pdf(tmp_path / "scan.pdf", ["a", "b"], [[1, "Cover", 1], [1, "Zebra Quantum", 2]])
    moteur["texte"] = "body without any heading. " * 20

    with pytest.raises(tr.SelectionInvalide, match="signets"):
        _lancer(pdf, choix)
    with pytest.raises(tr.SelectionInvalide, match="signets"):
        tr.verifier_selection_document(pdf, "pymupdf4llm", choix)


def test_signets_introuvables_tout_coche_traduit_le_document(tmp_path, moteur):
    pdf = _pdf(tmp_path / "scan.pdf", ["a", "b"], [[1, "Cover", 1], [1, "Zebra Quantum", 2]])
    moteur["texte"] = "body without any heading. " * 20
    _lancer(pdf, [0, 1])

    assert "body without" in open(tr.build_output_path(pdf, "m:1"), encoding="utf-8").read()


def test_un_bloc_a_conserver_n_est_pas_coupe():
    texte = "Intro.\n\n<!-- conserver -->\nun\n\ndeux\n<!-- /conserver -->\n\nSuite."
    bloc = "<!-- conserver -->\nun\n\ndeux\n<!-- /conserver -->"

    assert tr._paragraphes(texte) == ["Intro.", bloc, "Suite."]
    assert any(bloc in moitie for moitie in tr._deux_moities(texte))
    assert tr._deux_moities(bloc) is None


def test_signer_un_pdf_deja_nomme_signe_garde_un_double(tmp_path):
    import io

    from PIL import Image

    _pdf(tmp_path / "bail.pdf", ["original"])
    recu = _pdf(tmp_path / "bail_signe.pdf", ["reçu déjà signé"])
    avant = (tmp_path / "bail_signe.pdf").read_bytes()
    tampon = io.BytesIO()
    Image.new("RGBA", (20, 10), "black").save(tampon, format="PNG")
    place = [{"page": 1, "x": 0.1, "y": 0.1, "largeur": 0.2, "hauteur": 0.1}]

    signature.signer(recu, tampon.getvalue(), place)
    signature.signer(recu, tampon.getvalue(), place)  # désormais marquée : pas de nouveau double

    assert (tmp_path / "bail_signe.pdf.ancien").read_bytes() == avant
    assert not (tmp_path / "bail_signe.pdf.ancien-2").exists()
