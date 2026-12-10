from datetime import datetime

import pytest

from schulausfall.fetcher import ABRUF_DEFAULTS, abrufzeiten, due_jobs
from schulausfall.schedule import parse_windows


def test_wochentage_ueber_wochenende():
    w = parse_windows("so-do 19:00-19:00/5")[0]
    assert w.days == frozenset({6, 0, 1, 2, 3})


def test_defaults_wenig_abrufe():
    pro_woche = 0
    for name, spec in ABRUF_DEFAULTS.items():
        for w in parse_windows(spec):
            pro_woche += len(w.days) * ((w.end - w.start) // w.step + 1)
    assert pro_woche <= 120          # vorher über 600 Abrufe pro Woche


def test_einstellung_ueberschreibt(conn):
    conn.execute("insert into setting(key,value) values ('abruf_unterricht','mo 12:00-12:00/5')")
    conn.commit()
    z = abrufzeiten(conn)
    assert z["unterricht"] == "mo 12:00-12:00/5" and z["vp"] == ABRUF_DEFAULTS["vp"]
    assert "unterricht" in due_jobs(datetime(2026, 12, 7, 12, 0), conn=conn)
    assert "unterricht" not in due_jobs(datetime(2026, 12, 8, 12, 0), conn=conn)


def test_seite_speichert_und_prueft(eltern, conn_app):
    html = eltern.get("/einstellungen/abrufe").get_data(as_text=True)
    assert ABRUF_DEFAULTS["vp"] in html
    r = eltern.post("/einstellungen/abrufe", data={"vp": "kaputt", "plan": ABRUF_DEFAULTS["plan"]})
    assert "Ungültig" in r.get_data(as_text=True)
    assert conn_app.execute("select count(*) from setting where key like 'abruf_%'").fetchone()[0] == 0
    eltern.post("/einstellungen/abrufe", data={"vp": "mo-fr 07:00-07:00/5"})
    assert conn_app.execute("select value from setting where key='abruf_vp'").fetchone()[0] == "mo-fr 07:00-07:00/5"
    eltern.post("/einstellungen/abrufe", data={"vp": ""})   # leer = Standard
    assert conn_app.execute("select count(*) from setting where key='abruf_vp'").fetchone()[0] == 0


def test_fremde_herkunft_abgewiesen(eltern, conn_app):
    r = eltern.post("/einstellungen/abrufe", data={"vp": "mo 07:00-07:00/5"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    assert conn_app.execute("select count(*) from setting where key='abruf_vp'").fetchone()[0] == 0


def test_felder_mit_gueltigem_wert_gefuellt(eltern, conn_app):
    conn_app.execute("insert into setting(key,value) values ('abruf_plan','mo 06:00-06:00/5')")
    conn_app.commit()
    html = eltern.get("/einstellungen/abrufe").get_data(as_text=True)
    assert f'value="{ABRUF_DEFAULTS["vp"]}"' in html and 'value="mo 06:00-06:00/5"' in html
