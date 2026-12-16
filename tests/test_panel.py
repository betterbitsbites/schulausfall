from pathlib import Path

import pytest

from conftest import _user
from schulausfall.api import create_token


@pytest.fixture
def tok(conn_app, base_data, monkeypatch):
    from datetime import date
    import schulausfall.api as api
    monkeypatch.setattr(api, "heute", lambda: date(2026, 12, 10))
    c = conn_app
    c.execute("update klasse set tracking_start='2026-12-01'")
    c.execute("insert into student(id,name,klasse_id) values (1,'Anna',1)")
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (1,1,'2026-12-01')")
    c.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,4,1,'M')")
    c.execute("insert into enrollment values (1,1,'M')")
    c.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok) values (1,1,'2026-12-10T07:00',1)")
    c.execute("insert into vp_day(id,fetch_id,day,relative) values (1,1,'2026-12-11','morgen')")
    c.execute("insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach) values (1,1,1,'09a','Entfall','M')")
    c.commit()
    _user(c, "mama", "eltern")
    uid = c.execute("select id from app_user where username='mama'").fetchone()[0]
    return create_token(c, uid, "HA")


def test_panel_with_token(app, tok):
    r = app.test_client().get(f"/panel/{tok}")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Anna" in html and "Mathematik" in html and "Entfall" in html
    assert "<nav" not in html and 'http-equiv="refresh"' in html
    assert "X-Frame-Options" not in r.headers


def test_panel_invalid_token_401(app, tok):
    assert app.test_client().get("/panel/sa_falsch").status_code == 401


def test_panel_no_cookie_needed(app, tok):
    r = app.test_client().get(f"/panel/{tok}")
    assert "Set-Cookie" not in r.headers


def test_no_access_log_in_service():
    svc = (Path(__file__).parents[1] / "install" / "schulausfall.service").read_text()
    assert "--access-logfile" not in svc  # Panel-Token steht in der URL


def test_panel_error_does_not_log_token(app, tok, caplog, monkeypatch):
    import schulausfall.api as api

    def boom(*a):
        raise RuntimeError("kaputt")
    monkeypatch.setattr(api, "status_payload", boom)
    app.config["PROPAGATE_EXCEPTIONS"] = False
    r = app.test_client().get(f"/panel/{tok}")
    assert r.status_code == 500
    assert tok not in caplog.text and "/panel/***" in caplog.text


def test_panel_after_revoke_401(app, tok, conn_app):
    conn_app.execute("delete from api_token")
    conn_app.commit()
    assert app.test_client().get(f"/panel/{tok}").status_code == 401


def test_panel_zeilen_fasst_doppelstunden_zusammen():
    from schulausfall.api import panel_zeilen
    st = [{"stunde": 1, "fach": "Deutsch", "status": "stattgefunden", "grund": None},
          {"stunde": 3, "fach": "Mathematik", "status": "ausgefallen", "grund": "Entfall"},
          {"stunde": 4, "fach": "Mathematik", "status": "ausgefallen", "grund": "Entfall"},
          {"stunde": 5, "fach": "Mathematik", "status": "vertretung", "grund": "Vertretung"},
          {"stunde": 6, "fach": "Biologie", "status": "unbekannt", "grund": None}]
    assert panel_zeilen(st) == [
        {"stunden": "3.–4.", "fach": "Mathematik", "status": "ausgefallen", "text": "fällt aus", "grund": "Entfall"},
        {"stunden": "5.", "fach": "Mathematik", "status": "vertretung", "text": "Vertretung", "grund": "Vertretung"}]


def test_panel_kompakt(app, tok, conn_app):
    conn_app.execute("insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach) values (1,2,2,'09a','Entfall','M')")
    conn_app.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,4,2,'M')")
    conn_app.commit()
    html = app.test_client().get(f"/panel/{tok}").get_data(as_text=True)
    assert "<table" not in html                       # keine Tabellen, die auf dem Handy umbrechen
    assert "1.–2." in html and "2 Stunden fallen aus" in html   # Doppelstunde eine Zeile, Zählung in Stunden
    assert "Morgen" in html and "Fr 11.12." in html and "Heute" in html
    assert "2026/27" not in html                      # nur der Klassenname
    assert "prefers-color-scheme: dark" in html
