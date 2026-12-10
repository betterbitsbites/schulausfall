import re
from datetime import date, datetime
from pathlib import Path

import pytest

from schulausfall.vp_parser import VpParseError, parse_stunde, parse_vp

FIX = Path(__file__).parent / "fixtures"


def read_fixture(name):
    return (FIX / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("s,exp", [("8", (8, 8)), ("1 - 2", (1, 2)), ("3-4", (3, 4)), (" 9 ", (9, 9))])
def test_parse_stunde(s, exp):
    assert parse_stunde(s) == exp


def test_fixture_has_two_days():
    days = parse_vp(read_fixture("vp_2026-12-10.html"))
    assert [d.relative for d in days] == ["heute", "morgen"]
    assert [d.day for d in days] == [date(2026, 12, 10), date(2026, 12, 11)]
    assert days[0].last_updated == datetime(2026, 12, 10, 7, 57, 48)


def test_fixture_rows_match_browser():
    rows = parse_vp(read_fixture("vp_2026-12-10.html"))[0].rows
    assert len(rows) == 4
    r = rows[0]
    assert (r.stunde_von, r.stunde_bis) == (1, 2)
    assert r.klassen == ["09a", "09b", "09e"]
    assert r.art == "Eigenverantwortliches Arbeiten"
    assert r.fach == "091RKAacd02"
    assert r.hinweis == "Eigenverantwortliches Arbeiten; Adventsandacht für angemeldete SuS"
    assert r.vertretung == "" and r.lehrkraft == "" and r.raum == ""
    assert [(x.stunde_von, x.fach) for x in rows[1:]] == [(3, "BIO_BILI"), (8, "G bili"), (9, "G bili")]


def test_morgen_row():
    rows = parse_vp(read_fixture("vp_2026-12-10.html"))[1].rows
    assert [(r.stunde_von, r.stunde_bis, r.fach) for r in rows] == [(5, 6, "M")]


def test_day_without_entries_returns_empty_rows():
    html = read_fixture("vp_2026-12-10.html")
    html = re.sub(r'(<table[^>]*id="vtable11_12_2026".*?<tbody>).*?(</tbody>)',
                  r'\1<tr><td colspan="9">Keine Einträge!</td></tr>\2', html, flags=re.S)
    days = parse_vp(html)
    assert days[1].rows == [] and len(days[0].rows) == 4


def test_garbage_raises():
    with pytest.raises(VpParseError):
        parse_vp("<html><body>Wartung</body></html>")


def test_plan_without_day_panels_is_empty_not_error():
    html = '<html><body><h1>Mein Vertretungsplan</h1><div class="alert">Keine Einträge</div></body></html>'
    assert parse_vp(html) == []


def test_odd_stunde_row_is_skipped_not_fatal():
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(read_fixture("vp_2026-12-10.html"), "lxml")
    soup.select("#vtable10_12_2026 tbody tr")[2].find("td").string = "8 - 9 - 10"
    rows = parse_vp(str(soup))[0].rows
    assert len(rows) == 3 and 8 not in [r.stunde_von for r in rows]
