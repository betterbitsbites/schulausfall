"""Handy-Ansicht, Startseite mit Tag vor/zurück, Herkunft der Angaben, Stundenplan-Link."""
from datetime import date

import pytest

from schulausfall import web
from schulausfall.status import Lesson, herkunft


@pytest.fixture
def kind(conn_app, base_data):
    c = conn_app
    c.execute("update klasse set tracking_start='2026-11-01' where id=1")
    c.execute("insert into student(id,name,klasse_id,lanis_user) values (1,'Kind',1,'k')")
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (1,1,'2026-11-01')")
    c.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,?,?,?)",
                  [(wt, 1, k) for wt, k in enumerate(["SPA", "G", "WPU Latein", "BIO", "CH"])])
    c.executemany("insert into enrollment(student_id,plan_version_id,kurs) values (1,1,?)",
                  [("SPA",), ("G",), ("WPU Latein",), ("BIO",), ("CH",)])
    c.commit()
    return c


def test_keine_spalte_global_ausgeblendet():
    css = open("schulausfall/static/style.css").read()
    assert "td:nth-child(4) { display:none" not in css.replace("table.stunden td:nth-child(4)", "")


def test_herkunft():
    l = Lesson(date(2026, 12, 16), 1, "M", "M", "ausgefallen", quelle="vp")
    assert herkunft(l) == "Lanis"
    assert herkunft(Lesson(date(2026, 12, 16), 1, "M", "M", "ausgefallen", quelle="manuell")) == "Eintrag"
    assert herkunft(Lesson(date(2026, 12, 16), 1, "M", "M", "ausgefallen", quelle="lanis_kalender")) == "Lanis-Kalender"
    assert herkunft(Lesson(date(2026, 12, 16), 1, "M", "M", "gefehlt", quelle="lanis")) == "Lanis-Anwesenheit"
    assert herkunft(Lesson(date(2026, 12, 16), 1, "M", "M", "stattgefunden")) == "Lanis"
    assert herkunft(Lesson(date(2026, 12, 16), 1, "M", "M", "stattgefunden", vorab=True)) == "Lanis, Vorabstand"
    assert herkunft(Lesson(date(2026, 12, 16), 1, "M", "M", "stattgefunden", ungemeldet=True)) == "nichts gemeldet"
    assert herkunft(Lesson(date(2026, 12, 16), 1, "M", "M", "unbekannt")) == ""


def test_startseite_tag_vor_und_zurueck(eltern, kind, monkeypatch):
    monkeypatch.setattr(web, "heute", lambda: date(2026, 12, 16))
    html = eltern.get("/?tag=2026-12-14").get_data(as_text=True)
    assert "14.12.2026" in html and "15.12.2026" in html and 'class="badge">heute' not in html
    assert 'href="/?tag=2026-12-11"' in html  # Freitag davor
    assert 'href="/?tag=2026-12-15"' in html and 'href="/"' in html


def test_startseite_navigation_behaelt_schule(eltern, kind, monkeypatch):
    monkeypatch.setattr(web, "heute", lambda: date(2026, 12, 16))
    html = eltern.get("/?schule=1&art=lanis").get_data(as_text=True)
    assert "/?schule=1&amp;art=lanis&amp;tag=2026-12-15" in html


def test_startseite_ungueltiger_tag(eltern, kind):
    assert eltern.get("/?tag=kaputt").status_code == 400


def test_startseite_link_stundenplan(eltern, kind):
    assert 'href="/plan/1"' in eltern.get("/").get_data(as_text=True)


def test_raster_reiter_fuer_handy(eltern, kind):
    html = eltern.get("/plan/1?vid=1").get_data(as_text=True)
    if "wochentabs" not in html:
        html = eltern.get("/plan/version/1").get_data(as_text=True)
    assert html.count('class="tafel"') == 5
    assert "WPU Latein" in html.split('class="wochentabs')[1]


def test_startseite_fach_antippen_auch_bei_lanis(eltern, kind, monkeypatch):
    monkeypatch.setattr(web, "heute", lambda: date(2026, 12, 16))
    kind.execute("update student set lanis_user='k' where id=1")
    kind.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok) values (1,1,'2026-12-16T07:00:00',1)")
    kind.execute("insert into vp_day(id,fetch_id,day,relative) values (1,1,'2026-12-16','heute')")
    kind.commit()
    html = eltern.get("/?tag=2026-12-16").get_data(as_text=True)
    assert 'action="/tag/s1/2026-12-16/tippen"' in html and 'class="tipp' in html
    r = eltern.post("/tag/s1/2026-12-16/tippen", data={"stunde": "1", "kurs": "WPU Latein", "zurueck": "/?tag=2026-12-16"})
    assert r.headers["Location"].endswith("/?tag=2026-12-16")
    assert "ausgefallen" in eltern.get("/?tag=2026-12-16").get_data(as_text=True)


def test_tippen_zurueck_nur_lokal(eltern, kind):
    r = eltern.post("/tag/s1/2026-12-16/tippen", data={"stunde": "1", "kurs": "WPU Latein", "zurueck": "//boese.example"})
    assert "boese" not in r.headers["Location"]


def test_breite_tabellen_bleiben_wischbar():
    css = open("schulausfall/static/style.css").read()
    assert "main > .scroll { overflow-x:auto" in css
