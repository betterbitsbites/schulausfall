from datetime import date, datetime
from pathlib import Path

from schulausfall.dsb_parser import Zeile, parse_seite

FIX = Path(__file__).parent / "fixtures" / "dsb" / "subst_001.htm"


def _seite():
    return parse_seite(FIX.read_bytes())


def test_kopf():
    s = _seite()
    assert s.datum == date(2026, 12, 11)
    assert s.stand == datetime(2026, 12, 10, 16, 3)
    assert s.betroffene == ["05a", "07d", "08a", "08e", "AG", "Q1"]


def test_doppelstunde_wird_aufgeteilt_und_fach_ist_das_geplante():
    z = _seite().zeilen
    assert Zeile("05a", 5, "Vertretung", "E") in z and Zeile("05a", 6, "Vertretung", "E") in z
    assert Zeile("05a", 1, "Vertretung", "M") in z          # <s>M</s>?D -> geplantes Fach M
    assert Zeile("07d", 1, "Eigenverantwortliches Arbeiten", "SPA") in z


def test_farbige_zeilen_und_parallele_kurse():
    z = [x for x in _seite().zeilen if x.klasse == "08a"]
    assert Zeile("08a", 3, "Vertretung", "REV") in z and Zeile("08a", 3, "Vertretung", "ETHI") in z
    assert Zeile("08a", 5, "Betreuung", "SPO") in z
    assert Zeile("08a", 6, "Raum-Vtr.", "L") in z


def test_keine_lehrer_raeume_oder_texte():
    s = _seite()
    flach = repr(s)
    for geheim in ("Aaa", "bbb", "Fff", "B005", "SPH2", "Andacht", "Abi-Bedingungen", "Musterschule"):
        assert geheim not in flach


def test_kaputte_seite():
    import pytest
    with pytest.raises(ValueError):
        parse_seite(b"<html><body>Login</body></html>")


def _html(kopf: str, zeilen: str, titel="11.12.2026 Freitag", charset="iso-8859-1") -> str:
    return (f'<html><head><meta http-equiv="Content-Type" content="text/html; charset={charset}"></head><body>'
            f'<div class="mon_title">{titel}</div><table class="mon_list"><tr class="list">{kopf}</tr>{zeilen}</table>'
            '</body></html>')


def test_spalten_aus_kopfzeile_mit_klassenspalte_und_altem_fach():
    from schulausfall.dsb_parser import parse_seiten
    kopf = "".join(f'<th class="list">{t}</th>' for t in ("Stunde", "Klasse(n)", "Fach", "(Fach)", "Art", "Raum"))
    zeile = "<tr class='list odd'>" + "".join(f'<td class="list">{t}</td>' for t in
                                             ("3 - 4", "05a, 05b", "D", "M", "Vertretung", "A1")) + "</tr>"
    (s,) = parse_seiten(_html(kopf, zeile))
    assert set(s.zeilen) == {Zeile(k, h, "Vertretung", "M") for k in ("05a", "05b") for h in (3, 4)}


def test_ohne_pflichtspalten_fehler():
    import pytest
    kopf = '<th class="list">Stunde</th><th class="list">Raum</th>'
    with pytest.raises(ValueError):
        parse_seite(_html(kopf, ""))


def test_mehrere_tage_in_einer_datei():
    from schulausfall.dsb_parser import parse_seiten
    kopf = "".join(f'<th class="list">{t}</th>' for t in ("Klasse(n)", "Art", "Stunde", "Fach"))
    z = lambda k: "<tr class='list'>" + "".join(f'<td class="list">{t}</td>' for t in (k, "Entfall", "1", "M")) + "</tr>"
    html = (f'<html><body><div class="mon_title">10.12.2026 Donnerstag</div><table class="mon_list"><tr>{kopf}</tr>{z("05a")}</table>'
            f'<div class="mon_title">11.12.2026 Freitag</div><table class="mon_list"><tr>{kopf}</tr>{z("06b")}</table></body></html>')
    seiten = parse_seiten(html.encode("latin-1"))
    assert [(s.datum.day, s.zeilen[0].klasse) for s in seiten] == [(10, "05a"), (11, "06b")]


def test_utf8_seite():
    kopf = "".join(f'<th class="list">{t}</th>' for t in ("Klasse(n)", "Art", "Stunde", "Fach"))
    zeile = "<tr class='list'>" + "".join(f'<td class="list">{t}</td>' for t in ("05a", "Raumänderung", "1", "M")) + "</tr>"
    s = parse_seite(_html(kopf, zeile, charset="utf-8").encode("utf-8"))
    assert s.zeilen[0].art == "Raumänderung"
