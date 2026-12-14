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


def _zwei(conn):
    conn.execute("insert into school(id,name,lanis_school_id,dsb_user,dsb_password_enc) values (1,'S','1','u','x')")
    conn.execute("insert into klasse(id,school_id,name) values (1,1,'09a'),(2,1,'05b')")
    conn.execute("insert into student(id,name,klasse_id,lanis_user,lanis_password_enc) values (1,'A',1,'a','x'),(2,'B',2,'b','x')")
    conn.execute("insert into setting(key,value) values ('abruf_vp@student:1','mo-fr 09:00-09:00/5')")
    conn.commit()
    return conn


@pytest.fixture
def zwei(conn):
    return _zwei(conn)


def test_eigene_zeiten_je_zugang(zwei):
    from schulausfall.fetcher import faellige
    mo_0900, mo_0630 = datetime(2026, 12, 14, 9, 0), datetime(2026, 12, 14, 6, 30)
    assert faellige(zwei, "vp", mo_0900) == [1]
    assert faellige(zwei, "vp", mo_0630) == [2]
    assert "vp" in due_jobs(mo_0900, conn=zwei)
    assert faellige(zwei, "dsb", datetime(2026, 12, 14, 7, 30)) == [1]


def test_zugang_abrufzeiten_speichern(eltern, conn_app):
    _zwei(conn_app)
    url = "/einrichten/zugang/lanis/1/abrufzeiten"
    r = eltern.post(url, data={"vp": "quatsch", "plan": "", "unterricht": ""})
    assert r.status_code == 400
    assert conn_app.execute("select value from setting where key='abruf_vp@student:1'").fetchone()[0] == "mo-fr 09:00-09:00/5"
    eltern.post(url, data={"vp": "", "plan": "mo 06:00-06:00/5", "unterricht": ""})
    keys = dict(conn_app.execute("select key, value from setting where key like 'abruf_%@student:1'").fetchall())
    assert keys == {"abruf_plan@student:1": "mo 06:00-06:00/5"}
    assert 'name="plan" value="mo 06:00-06:00/5"' in eltern.get("/einrichten/zugang/lanis/1").get_data(as_text=True)


def test_faellige_beachtet_env_abrufzeiten(zwei):
    from schulausfall.fetcher import faellige
    assert faellige(zwei, "vp", datetime(2026, 12, 14, 7, 15), env_vp="mo-fr 07:15-07:15/5") == [2]


def test_jetzt_abrufen_je_zugang(eltern, conn_app, monkeypatch):
    _zwei(conn_app)
    aufrufe = []
    monkeypatch.setattr("schulausfall.dsb.abrufen", lambda c, sid, key: aufrufe.append(("dsb", sid)))
    monkeypatch.setattr("schulausfall.fetcher.run_fetch", lambda c, kid, key, *a: aufrufe.append(("lanis", kid)))
    r = eltern.post("/einrichten/zugang/dsb/1/abrufen")
    assert r.headers["Location"].endswith("/einrichten/zugang/dsb/1")
    eltern.post("/einrichten/zugang/lanis/2/abrufen")
    assert aufrufe == [("dsb", 1), ("lanis", 2)]
