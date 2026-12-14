"""Parité entre le portage Python (services/anticipation.py) et le noyau JS du module vendoré.

Le module est en JavaScript, le backend en Python : un changement du module (nouveau champ d'une carte, en-têtes d'une
page) qui ne serait pas répercuté dans services/anticipation.py ferait diverger l'écran et l'API. Ce test compare les
deux sur les vraies cartes. Écarts voulus, donc exclus : toledo nomme sa page par `page` (le module par `maquette`) et
y met une légende par défaut.
"""

import json
import shutil
import subprocess

import pytest

from app.services import anticipation

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node absent")

SCRIPT = r"""
import { readFileSync } from 'node:fs';
const { etatLectureSeule } = await import(process.argv[1] + '/anticipation-core.js');
const { entetesMaquette } = await import(process.argv[1] + '/anticipation-serveur.js');
const cartes = JSON.parse(readFileSync(0, 'utf8'));
const vues = etatLectureSeule(cartes.map((c) => (typeof c.page === 'string' && /^docs\/[a-z0-9][a-z0-9/-]*\.html$/.test(c.page) ? { ...c, maquette: 'x.html', scripts: true } : c))).cards;
console.log(JSON.stringify({ etat: etatLectureSeule([]), vues, entetes: entetesMaquette(true) }));
"""


def _sans_vide(valeur):
    """JSON.stringify écarte `undefined` ; Python écrit null. On compare sans les champs vides."""
    if isinstance(valeur, dict):
        return {k: _sans_vide(v) for k, v in valeur.items() if v is not None}
    if isinstance(valeur, list):
        return [_sans_vide(v) for v in valeur]
    return valeur


def test_meme_forme_que_le_noyau_du_module():
    cartes = anticipation.lire_cartes()
    sortie = subprocess.run(
        ["node", "--input-type=module", "-e", SCRIPT, str(anticipation.FRONTEND / "vendor" / "anticipation")],
        input=json.dumps(cartes), capture_output=True, text=True, check=True, timeout=30,
    )
    js = json.loads(sortie.stdout)
    py = anticipation.etat_lecture_seule()
    assert {k: v for k, v in py.items() if k != "cards"} == {k: v for k, v in js["etat"].items() if k != "cards"}
    assert len(py["cards"]) == len(js["vues"]) == len(cartes)
    for vue_py, vue_js, carte in zip(py["cards"], js["vues"], cartes):
        py_c, js_c = _sans_vide(vue_py), _sans_vide(vue_js)
        if "legende" not in carte:  # légende par défaut propre à toledo
            py_c.pop("legende", None)
        assert py_c == js_c, carte["id"]
    csp_js = js["entetes"]["Content-Security-Policy"]
    assert anticipation.entetes_maquette()["Content-Security-Policy"] == csp_js
    assert anticipation.entetes_maquette()["X-Frame-Options"] == js["entetes"]["X-Frame-Options"]
