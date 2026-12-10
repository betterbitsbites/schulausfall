from datetime import date
from pathlib import Path

from schulausfall.unterricht_parser import fach_aus_name, parse_kurs, parse_uebersicht

FX = Path(__file__).parent / "fixtures"


def test_uebersicht_11_kurse():
    kurse = parse_uebersicht((FX / "meinunterricht_07d.html").read_text(encoding="utf-8"))
    assert len(kurse) == 11
    bio = kurse[0]
    assert (bio.lanis_id, bio.name) == (6841, "Biologie 07d") and bio.lehrkraft.startswith("L")
    mathe = [k for k in kurse if k.name == "Mathematik 07d"]
    assert len(mathe) == 2 and sorted(bool(k.lehrkraft) for k in mathe) == [False, True]


def test_kurs_history():
    es = parse_kurs((FX / "kurs_bio_07d.html").read_text(encoding="utf-8"))
    assert len(es) == 24
    e = es[0]
    assert (e.datum, e.stunde_von, e.stunde_bis, e.anker) == (date(2026, 12, 8), 1, 2, "eintrag20261208")
    assert e.thema.startswith("Early experiments on photosynthesis")
    assert e.anwesenheit is None
    einzel = next(x for x in es if x.datum == date(2026, 11, 18))
    assert (einzel.stunde_von, einzel.stunde_bis) == (5, 5)


def test_parse_kurs_tolerates_garbage():
    assert parse_kurs("<html><body>nix</body></html>") == []
    assert parse_uebersicht("") == []


def test_fach_aus_name():
    assert fach_aus_name("Biologie 07d") == "biologie"
    assert fach_aus_name("Deutsch 7d") == "deutsch"
    assert fach_aus_name("Geographie 07d") == "erdkunde"
    assert fach_aus_name("Religion - evangelisch 7") == "religion_ev"
    assert fach_aus_name("Religion - katholisch 9") == "religion_kath"
    assert fach_aus_name("SPO 07d") == "sport"
    assert fach_aus_name("Chemie 09a (091CH07-GYM)") == "chemie"
    assert fach_aus_name("Politik und Wirtschaft 09a") == "powi"
    assert fach_aus_name("Spanisch 07d") == "spanisch"
    assert fach_aus_name("Mathematik 07d") == "mathematik"


def test_anwesenheit_text_strips_lanis_id():
    from schulausfall.unterricht_parser import anwesenheit_text
    assert anwesenheit_text("99eda14c48dcc77839613007e2b41579 anwesend") == "anwesend"
    assert anwesenheit_text(" 670a4166b2ed0a642faaa0547dfc070f   fehlend ") == "fehlend"
    assert anwesenheit_text("f1e6730378cc23a809cb159ce7891072 nicht erfasst") == "nicht erfasst"
    assert anwesenheit_text("") is None and anwesenheit_text(None) is None
