"""Manuelle Erfassung: Stundenplan von Hand, Ausfall per Tipp auf das Fach, nicht Gemeldetes = stattgefunden."""
from datetime import date

import pytest

from schulausfall import meldung_plan
from schulausfall.status import day_lessons

DO = date(2026, 12, 10)


@pytest.fixture
def m(conn_app, base_data):
    c = conn_app
    c.execute("update school set schulform='Gymnasium', kreis='06999'")
    c.execute("update klasse set tracking_start='2026-12-01'")
    c.execute("insert into student(id,name,klasse_id) values (1,'Kind',1)")
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab,quelle) values (1,1,'2026-12-01','manuell')")
    c.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,?,?,?)",
                  [(d, s, k) for d in range(5) for s, k in ((1, "M"), (3, "REV"), (3, "ETHI"))])
    c.commit()
    return c


def st(ls):
    return {(l.stunde, l.kurs): l.status for l in ls}


def test_nicht_gemeldet_gilt_als_stattgefunden(m):
    ls = day_lessons(m, 1, DO)
    assert set(st(ls).values()) == {"stattgefunden"} and all(l.ungemeldet for l in ls)


def test_tippen_markiert_nur_den_kurs_und_zurueck(eltern, m):
    r = eltern.post("/tag/k1/2026-12-10/tippen", data={"stunde": "3", "kurs": "REV"})
    assert r.status_code == 302
    s = st(day_lessons(m, 1, DO))
    assert s[(3, "REV")] == "ausgefallen" and s[(3, "ETHI")] == "stattgefunden" and s[(1, "M")] == "stattgefunden"
    eltern.post("/tag/k1/2026-12-10/tippen", data={"stunde": "3", "kurs": "REV"})
    assert set(st(day_lessons(m, 1, DO)).values()) == {"stattgefunden"}


def test_tippen_auch_aus_schuelersicht_gilt_fuer_klasse(eltern, m):
    eltern.post("/tag/s1/2026-12-10/tippen", data={"stunde": "1", "kurs": "M"})
    assert st(day_lessons(m, 1, DO))[(1, "M")] == "ausgefallen"


def test_tippen_unbekannter_kurs_400(eltern, m):
    assert eltern.post("/tag/k1/2026-12-10/tippen", data={"stunde": "2", "kurs": "M"}).status_code == 400


def test_tagesansicht_hat_tippknoepfe(eltern, m):
    html = eltern.get("/tag/k1/2026-12-10").get_data(as_text=True)
    assert 'action="/tag/k1/2026-12-10/tippen"' in html and "nicht gemeldet" in html


def test_lanis_klasse_bleibt_unbekannt_ohne_abruf(m):
    m.execute("insert into vp_fetch(klasse_id,fetched_at,ok) values (1,'2026-12-09T07:00',1)")
    m.commit()
    assert set(st(day_lessons(m, 1, DO)).values()) == {"unbekannt"}


def test_kind_mit_lanis_zugang_macht_keine_manuelle_klasse(m):
    m.execute("update student set lanis_user='k'")
    m.commit()
    assert set(st(day_lessons(m, 1, DO)).values()) == {"unbekannt"}


def test_start_ohne_tracking_ab_ist_anlage_des_plans(m):
    m.execute("update klasse set tracking_start=null")
    m.execute("update plan_version set created_at='2026-12-09T18:00:00'")
    m.commit()
    assert day_lessons(m, 1, date(2026, 12, 8)) == []
    assert day_lessons(m, 1, DO)


def test_meldung_manuell(eltern, m):
    eltern.post("/tag/k1/2026-12-10/tippen", data={"stunde": "3", "kurs": "REV"})
    plan = meldung_plan.meldung(m, 1, DO, DO, erfassung="plan")
    man = meldung_plan.meldung(m, 1, DO, DO, erfassung="manuell")
    assert plan["klassen"] == [] and man["erfassung"] == "manuell"
    assert {(s["stunde"], s["fach"], s["status"]) for s in man["klassen"][0]["tage"][0]["stunden"]} == {
        (1, "mathematik", "stattgefunden"), (3, "religion", "ausfall"), (3, "ethik", "stattgefunden")}


def test_plan_von_hand_anlegen(eltern, conn_app, base_data):
    r = eltern.post("/plan/1/neu", data={"gueltig_ab": "2026-12-01"})
    vid = conn_app.execute("select id from plan_version where klasse_id=1 and quelle='manuell'").fetchone()[0]
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/plan/version/{vid}")
    assert "von Hand anlegen" in eltern.get("/plan/1").get_data(as_text=True)


def test_klasse_ohne_kind_meldet_nichts(m):
    m.execute("delete from student")
    m.commit()
    assert set(st(day_lessons(m, 1, DO)).values()) == {"unbekannt"}
    assert meldung_plan.meldung(m, 1, DO, DO, erfassung="manuell")["klassen"] == []


def test_anderes_schuljahr_nicht_stattgefunden(m):
    m.execute("update klasse set schuljahr='2025/26'")
    m.commit()
    assert set(st(day_lessons(m, 1, DO)).values()) == {"unbekannt"}


def test_zukunft_nicht_stattgefunden(m):
    from datetime import timedelta
    tag = date.today() + timedelta(days=7)
    while tag.weekday() > 4:
        tag += timedelta(days=1)
    m.execute("update klasse set schuljahr=?", (f"{tag.year if tag.month >= 8 else tag.year - 1}/{(tag.year + (1 if tag.month >= 8 else 0)) % 100:02d}",))
    m.commit()
    assert set(st(day_lessons(m, 1, tag)).values()) == {"unbekannt"}


def test_plan_anlegen_ueberschreibt_vorhandenen_nicht(eltern, m):
    r = eltern.post("/plan/1/neu", data={"gueltig_ab": "2026-12-01"})
    assert r.headers["Location"].endswith("/plan/version/1")
    assert m.execute("select count(*) from plan_entry where plan_version_id=1").fetchone()[0] == 15


# --- #7: schulfrei in der Tagesansicht ---

def test_schulfrei_eintragen_und_zuruecknehmen(eltern, m):
    html = eltern.get("/tag/k1/2026-12-10").get_data(as_text=True)
    assert "Als schulfrei eintragen" in html
    r = eltern.post("/tag/k1/2026-12-10/schulfrei", data={"name": "Beweglicher Ferientag"})
    assert r.status_code == 302
    h = m.execute("select school_id, datum_von, datum_bis, name, quelle from holiday").fetchone()
    assert tuple(h) == (1, "2026-12-10", "2026-12-10", "Beweglicher Ferientag", "manuell")
    assert day_lessons(m, 1, DO) == []
    html = eltern.get("/tag/k1/2026-12-10").get_data(as_text=True)
    assert "Schulfrei an der" in html and "zurücknehmen" in html and "Als schulfrei eintragen" not in html
    # doppelt eintragen legt keinen zweiten an
    eltern.post("/tag/k1/2026-12-10/schulfrei", data={"name": "x"})
    assert m.execute("select count(*) from holiday").fetchone()[0] == 1
    eltern.post("/tag/k1/2026-12-10/schulfrei", data={"aktion": "zuruecknehmen"})
    assert m.execute("select count(*) from holiday").fetchone()[0] == 0
    assert len(day_lessons(m, 1, DO)) == 3


def test_schulfrei_zaehlt_nicht_in_der_meldung(eltern, m):
    eltern.post("/tag/k1/2026-12-10/schulfrei", data={"name": "Pädagogischer Tag"})
    m_ = meldung_plan.meldung(m, 1, date(2026, 12, 9), date(2026, 12, 11), erfassung="manuell")
    tage = {t["datum"] for k in m_["klassen"] for t in k["tage"]}
    assert "2026-12-10" not in tage and "2026-12-09" in tage


def test_schulfrei_nur_fuer_eigene_schule_und_eltern(app, eltern, m):
    m.execute("insert into school(id,name,lanis_school_id) values (2,'Andere','8888')")
    m.execute("insert into klasse(id,school_id,name) values (2,2,'05a')")
    m.commit()
    eltern.post("/tag/k1/2026-12-10/schulfrei", data={})
    assert m.execute("select name, school_id from holiday").fetchone()[:] == ("Schulfrei", 1)
    from schulausfall.holidays import is_schulfrei
    assert is_schulfrei(m, "HE", DO, 2) is None
    name = m.execute("select name from school where id=1").fetchone()[0]
    assert f"nur {name}" in eltern.get("/ferien").get_data(as_text=True)
    assert app.test_client().post("/tag/k1/2026-12-11/schulfrei").status_code in (302, 401, 403)
    assert m.execute("select count(*) from holiday").fetchone()[0] == 1
