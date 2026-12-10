from datetime import date
from pathlib import Path

import pytest

from schulausfall.plan_parser import PlanParseError, parse_klassenplan

P = parse_klassenplan((Path(__file__).parent / "fixtures" / "klassenplan_09a.html").read_text(encoding="utf-8"))


def kurse(tag, stunde):
    return sorted(e.kurs for e in P.entries if e.wochentag == tag and e.stunde == stunde)


def find(tag, stunde, kurs):
    return next(e for e in P.entries if e.wochentag == tag and e.stunde == stunde and e.kurs == kurs)


def test_zeiten():
    assert P.zeiten[1] == ("08:00", "08:45") and P.zeiten[9] == ("15:00", "15:45")


def test_gueltig_ab():
    assert P.gueltig_ab == date(2026, 12, 4)


def test_montag_3_und_45():
    assert kurse(0, 3) == ["E"]
    assert kurse(0, 4) == kurse(0, 5) == ["091D01"]
    assert kurse(0, 6) == []


def test_rowspan_doppelstunde():
    assert kurse(1, 3) == kurse(1, 4) == ["091PH05"]
    assert kurse(0, 1) == kurse(0, 2) == ["SPA"]


def test_mittwoch_1_viele_wahlkurse():
    assert "WU Cajón" in kurse(2, 1) and "WPU Latein" in kurse(2, 2) and len(kurse(2, 1)) == 11


def test_donnerstag_3_bili_und_normal():
    assert kurse(3, 3) == ["BIO", "BIO_BILI"]


def test_lerngruppe_und_raum():
    e = find(4, 1, "CH")
    assert (e.raum, e.lerngruppe, e.lehrkraft.startswith("T")) == ("F101", "091CHa01", True)


def test_freitag_8_leer_montag_8_wpu():
    assert kurse(4, 8) == []
    assert kurse(0, 8) == ["WPU Chinesisch", "WPU Latein"]


def test_garbage():
    with pytest.raises(PlanParseError):
        parse_klassenplan("<html></html>")
