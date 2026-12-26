"""Un identifiant en double rend le second élément muet : `$("x")` ne trouve que le premier (bouton « Pages… »)."""
import re
from collections import Counter
from pathlib import Path

PAGE = Path(__file__).resolve().parents[2] / "frontend" / "index.html"


def test_aucun_identifiant_en_double():
    comptes = Counter(re.findall(r'\sid="([^"]+)"', PAGE.read_text(encoding="utf-8")))
    assert [i for i, n in comptes.items() if n > 1] == []
