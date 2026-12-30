"""
Contenu abîmé ou perdu : constats 4, 5, 6, 9 et 12 de l'audit du 29/12/2026.
"""

import pymupdf
import pytest

from app.models.schemas import EtatJob, Langue, StatutJob
from app.services import balises, calque, calque_runner, export_document, job_manager, translator, tts
from app.services.translation_runner import build_output_path


def test_calque_une_initiale_accentuee_n_est_pas_un_decor():
    assert calque.separer_prefixe("Équipe") == ("", "Équipe")
    assert calque.separer_prefixe("/// ÉTAPE 2") == ("/// ", "ÉTAPE 2")
    assert calque.separer_prefixe("¿Qué es?") == ("", "Qué es?")
    assert calque._a_traduire("Été")


def _texte_pdf(tmp_path, markdown: str) -> str:
    traduit = tmp_path / "doc_traduit_x.md"
    traduit.write_text("# Chapitre\n\n" + markdown + "\n", encoding="utf-8")
    pdf = export_document.generer_pdf(str(traduit))["chemin"]
    with pymupdf.open(pdf) as d:
        # Ce qui dépasse la page reste dans le fichier : seul le texte VISIBLE compte.
        return "".join(p.get_text(clip=p.rect) for p in d).replace("\n", "")


def test_pdf_une_longue_ligne_de_code_n_est_pas_coupee(tmp_path):
    ligne = "x = " + " + ".join(f"v{i:03d}" for i in range(40)) + "  # FINDELIGNE"
    assert "FINDELIGNE" in _texte_pdf(tmp_path, f"```\n{ligne}\n```")


def test_pdf_un_tableau_trop_large_garde_toutes_ses_colonnes(tmp_path):
    n = 14
    tableau = "\n".join([
        "|" + "|".join(f"Entete{i:02d}xx" for i in range(n)) + "|",
        "|" + "---|" * n,
        "|" + "|".join(f"Valeur{i:02d}yy" for i in range(n)) + "|",
    ])
    texte = _texte_pdf(tmp_path, tableau)
    assert all(f"Valeur{i:02d}yy" in texte and f"Entete{i:02d}xx" in texte for i in range(n))


def test_un_nom_a_parentheses_ne_casse_pas_les_images():
    tag = "![](livre (1)_images/img-0.png)"
    assert translator._RE_TAG_IMAGE.findall(f"avant {tag} après (fin)") == [tag]
    assert tts.nettoyer_markdown_pour_lecture(f"avant {tag} après") == "avant après"
    html, n = export_document.markdown_en_html(tag, lambda chemin: f'src="{chemin}"', "c0")
    assert n == 1 and "livre (1)_images/img-0.png" in html


def test_la_lecture_audio_garde_le_texte_entre_deux_comparaisons():
    lu = tts.nettoyer_markdown_pour_lecture("Si p < 0,05 alors.\n\nUn paragraphe entier.\n\nEt x > 3. <br> <em>fin</em>")
    assert "Un paragraphe entier." in lu and "0,05" in lu and "<" not in lu.replace("p < 0,05", "")
    assert "em" not in lu.split()


def test_deux_tailles_d_un_modele_ont_chacune_leur_fichier(tmp_path):
    source = str(tmp_path / "livre.pdf")
    assert build_output_path(source, "qwen2.5:7b") != build_output_path(source, "qwen2.5:14b")


def test_une_traduction_nommee_sans_la_taille_reste_reprise_par_son_modele(tmp_path):
    source = str(tmp_path / "livre.pdf")
    ancien = tmp_path / "livre_traduit_qwen2-5.md"
    ancien.write_text("x\n", encoding="utf-8")
    job_manager.sauvegarder_etat(EtatJob(
        job_id="j", chemin_pdf=source, chemin_sortie=str(ancien), langue_source=Langue.ANGLAIS,
        langue_cible=Langue.FRANCAIS, modele_ollama="qwen2.5:7b", statut=StatutJob.EN_PAUSE,
    ))
    assert build_output_path(source, "qwen2.5:7b") == str(ancien)
    assert build_output_path(source, "qwen2.5:14b") != str(ancien)


@pytest.mark.parametrize("longueur", [88, 270])
def test_pdf_aucune_tranche_de_code_ne_perd_de_caracteres(tmp_path, longueur):
    jetons = [f"<{i:04d}>" for i in range(longueur // 6)]
    texte = _texte_pdf(tmp_path, "```\n" + "".join(jetons) + "\n```")
    assert [j for j in jetons if j not in texte] == []


def test_pdf_un_mot_sans_espace_reste_entier(tmp_path):
    jetons = [f"a{i:03d}b" for i in range(40)]
    texte = _texte_pdf(tmp_path, f"Voici `{''.join(jetons)}` fin.").replace("\u200b", "")
    assert [j for j in jetons if j not in texte] == []


@pytest.mark.parametrize("mot,n", [("DECEMBRE", 9), ("MONTANT", 10), ("WWWWWW", 11)])
def test_pdf_un_tableau_en_capitales_garde_toutes_ses_colonnes(tmp_path, mot, n):
    cellules = [f"{chr(65 + i)}{mot[1:]}" for i in range(n)]
    tableau = "|" + "|".join([mot] * n) + "|\n|" + "---|" * n + "\n|" + "|".join(cellules) + "|"
    texte = _texte_pdf(tmp_path, tableau)
    assert [c for c in cellules if c not in texte] == []


def test_le_dossier_d_images_n_a_pas_de_parentheses():
    assert balises.dossier_images("/a (b)/1) Intro (x.pdf") == "/a (b)/1- Intro -x_images"


def test_un_calque_nomme_sans_la_taille_est_retrouve(tmp_path):
    source = str(tmp_path / "livre.pdf")
    ancien = str(tmp_path / "livre_traduit_qwen2-5_calque.pdf")
    job_manager.sauvegarder_etat(EtatJob(
        job_id="c", chemin_pdf=source, chemin_sortie=ancien, langue_source=Langue.ANGLAIS,
        langue_cible=Langue.FRANCAIS, modele_ollama="qwen2.5:7b", statut=StatutJob.EN_PAUSE,
    ))
    assert calque_runner.chemin_calque(source, "qwen2.5:7b") == ancien
    assert calque_runner.chemin_calque(source, "qwen2.5:14b") != ancien


def test_latest_n_ecrase_pas_la_traduction_d_une_autre_taille(tmp_path):
    source = str(tmp_path / "livre.pdf")
    ancien = tmp_path / "livre_traduit_qwen2-5.md"
    ancien.write_text("x\n", encoding="utf-8")
    job_manager.sauvegarder_etat(EtatJob(
        job_id="j", chemin_pdf=source, chemin_sortie=str(ancien), langue_source=Langue.ANGLAIS,
        langue_cible=Langue.FRANCAIS, modele_ollama="qwen2.5:7b", statut=StatutJob.TERMINE,
    ))
    assert build_output_path(source, "qwen2.5:latest") != str(ancien)
