"""Wechsel „Von Hand“ ↔ Lanis: frühere Tage behalten ihre Erfassungsart."""
from datetime import date

import pytest

from schulausfall import crypto, fetcher, web
from schulausfall.status import day_lessons, ist_manuell
from schulausfall.meldung_plan import meldung
from schulausfall.views_plan import import_klassenplan
from test_plan_autoimport import client

AUFRUFE: list = []
VORHER, NACHHER, WECHSEL = date(2026, 12, 7), date(2026, 12, 15), date(2026, 12, 14)


@pytest.fixture
def m(conn_app, monkeypatch):
    c = conn_app
    c.execute("insert into school(id,name,lanis_school_id) values (1,'Meine Schule','')")
    c.execute("insert into klasse(id,school_id,name,tracking_start,schuljahr) values (1,1,'Meine Klasse','2026-11-01','2026/27')")
    c.execute("insert into student(id,name,klasse_id) values (1,'Kind',1)")
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab,quelle) values (1,1,'2026-11-01','manuell')")
    c.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,?,1,'M')", [(w,) for w in range(5)])
    c.execute("insert into enrollment(student_id,plan_version_id,kurs) values (1,1,'M')")
    c.commit()
    monkeypatch.setattr(web, "erstabruf_im_hintergrund", lambda app, **kw: AUFRUFE.append(kw))
    import schulausfall.views_einrichten as ve
    monkeypatch.setattr(ve, "erstabruf_im_hintergrund", lambda app, **kw: AUFRUFE.append(kw), raising=False)
    monkeypatch.setattr(ve, "lookup_school", lambda nr: {"name": "Musterschule", "ort": "Musterstadt"}, raising=False)
    AUFRUFE[:] = []
    return c


def _zu_lanis(eltern, ab=WECHSEL, nr="4387"):
    return eltern.post("/einrichten/zugang/manuell/1/lanis", data={
        "schulnummer": nr, "klasse": "09a", "lanis_user": "kind.x", "lanis_password": "geheim", "ab": ab.isoformat()})


def test_wechsel_zu_lanis(eltern, m):
    assert day_lessons(m, 1, VORHER, 1)[0].ungemeldet
    r = _zu_lanis(eltern)
    assert r.status_code == 302
    st = m.execute("select * from student where id=1").fetchone()
    assert st["lanis_user"] == "kind.x" and st["fetch_enabled"] == 1 and st["lanis_password_enc"]
    s = m.execute("select * from school where id=1").fetchone()
    assert (s["lanis_school_id"], s["name"]) == ("4387", "Musterschule")
    assert m.execute("select name from klasse where id=1").fetchone()[0] == "09a"
    assert not ist_manuell(m, 1)
    vorher = day_lessons(m, 1, VORHER, 1)[0]
    assert vorher.status == "stattgefunden" and vorher.ungemeldet  # bleibt von Hand erfasst
    assert day_lessons(m, 1, NACHHER, 1)[0].status == "unbekannt"  # ab Wechsel zählt Lanis
    assert AUFRUFE == [{"student_id": 1}]


def test_wechsel_ohne_passwort_abgelehnt(eltern, m):
    r = eltern.post("/einrichten/zugang/manuell/1/lanis", data={"schulnummer": "4387", "klasse": "09a",
                                                               "lanis_user": "x", "lanis_password": "", "ab": "2026-12-14"})
    assert r.status_code == 400
    assert ist_manuell(m, 1)


def test_wechsel_fuehrt_schule_zusammen(eltern, m):
    m.execute("insert into school(id,name,lanis_school_id) values (2,'Musterschule','4387')")
    m.execute("insert into course_alias(school_id,kurs_norm,fach_key) values (1,'M','M')")
    m.commit()
    _zu_lanis(eltern)
    assert m.execute("select school_id from klasse where id=1").fetchone()[0] == 2
    assert m.execute("select count(*) from school where id=1").fetchone()[0] == 0
    assert m.execute("select fach_key from course_alias where school_id=2 and kurs_norm='M'").fetchone()[0] == "M"


def test_zurueck_zu_von_hand(eltern, m):
    _zu_lanis(eltern)
    r = eltern.post("/einrichten/zugang/lanis/1/von-hand", data={"ab": "2026-12-16"})
    assert r.status_code == 302
    st = m.execute("select * from student where id=1").fetchone()
    assert st["lanis_user"] is None and st["lanis_password_enc"] is None
    assert ist_manuell(m, 1)
    assert day_lessons(m, 1, VORHER, 1)[0].ungemeldet  # erste Von-Hand-Zeit
    assert day_lessons(m, 1, NACHHER, 1)[0].status == "unbekannt"  # Lanis-Zeit bleibt Lanis


def test_lanis_daten_im_formular_beendet_von_hand(eltern, m, monkeypatch):
    monkeypatch.setattr(web, "heute", lambda: WECHSEL)
    eltern.post("/setup/schueler/1", data={"name": "Kind", "klasse_id": "1", "lanis_user": "kind.x",
                                           "lanis_password": "geheim", "fetch_enabled": "1"})
    assert day_lessons(m, 1, VORHER, 1)[0].ungemeldet
    assert m.execute("select ab, art from erfassung_wechsel order by ab desc").fetchall()[0][:] == ("2026-12-14", "lanis")


def test_import_ersetzt_von_hand_erst_ab_wechsel(eltern, m, app):
    _zu_lanis(eltern)
    vid = import_klassenplan(m, 1, app.config["KEY_FILE"], client())
    assert m.execute("select gueltig_ab from plan_version where id=?", (vid,)).fetchone()[0] == "2026-12-14"
    assert m.execute("select quelle from plan_version where id=1").fetchone()[0] == "manuell"


def test_meldung_trennt_erfassung_nach_wechsel(eltern, m):
    _zu_lanis(eltern)
    hand = meldung(m, 1, date(2026, 12, 1), date(2026, 12, 15), erfassung="manuell")
    tage = [t["datum"] for k in hand["klassen"] for t in k["tage"]]
    assert "2026-12-07" in tage and "2026-12-11" in tage and "2026-12-14" not in tage


def test_zugangsseiten_zeigen_wechsel(eltern, m):
    assert "Zu Lanis wechseln" in eltern.get("/einrichten/zugang/manuell/1").get_data(as_text=True)
    _zu_lanis(eltern)
    assert "Wieder von Hand erfassen" in eltern.get("/einrichten/zugang/lanis/1").get_data(as_text=True)


def test_umzug_nimmt_schulweite_eintraege_und_schliesstage_mit(eltern, m):
    m.execute("insert into school(id,name,lanis_school_id) values (2,'Musterschule','4387')")
    m.execute("""insert into manual_entry(scope,school_id,datum_von,datum_bis,art,grund)
                 values ('schule',1,'2026-12-08','2026-12-08','ausfall','Streik')""")
    m.execute("""insert into holiday(bundesland,school_id,datum_von,datum_bis,name,quelle)
                 values ('HE',1,'2026-12-09','2026-12-09','Studientag','manuell')""")
    m.commit()
    _zu_lanis(eltern)
    assert m.execute("select scope, klasse_id from manual_entry where grund='Streik'").fetchone()[:] == ("klasse", 1)
    assert m.execute("select school_id from holiday where name='Studientag'").fetchone()[0] == 2
    assert day_lessons(m, 1, date(2026, 12, 8), 1)[0].status == "ausgefallen"
    assert day_lessons(m, 1, date(2026, 12, 9), 1) == []


def test_lanis_plan_ersetzt_von_hand_plan_am_wechseltag(eltern, m, app):
    m.execute("update plan_version set gueltig_ab='2026-12-14' where id=1")
    m.commit()
    _zu_lanis(eltern)
    vid = import_klassenplan(m, 1, app.config["KEY_FILE"], client())
    assert vid is not None
    v = m.execute("select gueltig_ab, quelle from plan_version where klasse_id=1").fetchall()
    assert [tuple(r) for r in v] == [("2026-12-14", "lanis")]


def test_rueckwechsel_vor_erstem_wechsel_behaelt_anfang(eltern, m):
    _zu_lanis(eltern)  # Lanis ab 14.12.
    eltern.post("/einrichten/zugang/lanis/1/von-hand", data={"ab": "2026-12-10"})
    assert day_lessons(m, 1, VORHER, 1)[0].ungemeldet  # vor allen Wechseln: weiter von Hand


def test_wechseltag_nicht_in_der_zukunft(eltern, m, monkeypatch):
    monkeypatch.setattr(web, "heute", lambda: date(2026, 12, 16))
    _zu_lanis(eltern, ab=date(2027, 1, 10))
    assert m.execute("select max(ab) from erfassung_wechsel").fetchone()[0] == "2026-12-16"


def test_kind_ohne_von_hand_plan_loest_keinen_wechsel_aus(eltern, m, monkeypatch):
    m.execute("update plan_version set quelle='lanis'")
    m.commit()
    eltern.post("/setup/schueler/1", data={"name": "Kind", "klasse_id": "1", "lanis_user": "kind.x",
                                           "lanis_password": "geheim", "fetch_enabled": "1"})
    assert m.execute("select count(*) from erfassung_wechsel").fetchone()[0] == 0


# --- #13: Klasse ohne Zugang nach Klassenwechsel des Lanis-Kindes ---

def _klassenwechsel(eltern, m):
    _zu_lanis(eltern)
    m.execute("insert into klasse(id,school_id,name,tracking_start,schuljahr) values (2,1,'10a','2026-11-01','2026/27')")
    m.commit()
    r = eltern.post("/setup/schueler/1", data={"name": "Kind", "klasse_id": "2", "lanis_user": "kind.x",
                                                 "fetch_enabled": "1"})
    assert r.status_code == 302


def test_alte_klasse_bleibt_unter_einrichten_erreichbar(eltern, m):
    from schulausfall.views_einrichten import zugaenge
    _klassenwechsel(eltern, m)
    z = {(x["art"], x["id"]) for x in zugaenge(m)}
    assert ("lanis", 1) in z  # das Kind, jetzt in 10a
    assert ("ohne", 1) in z  # die alte Klasse 09a
    html = eltern.get("/einrichten").get_data(as_text=True)
    assert "/einrichten/zugang/ohne/1" in html and "Ohne Zugang" in html
    seite = eltern.get("/einrichten/zugang/ohne/1").get_data(as_text=True)
    assert "Klasse 09a" in seite and "/kalender/k1" in seite


def test_klasse_ohne_zugang_von_hand_weiterfuehren(eltern, m):
    from schulausfall.views_einrichten import zugaenge
    _klassenwechsel(eltern, m)
    m.execute("insert into student(id,name,klasse_id) values (2,'Geschwister',1)")
    m.commit()
    r = eltern.post("/einrichten/zugang/ohne/1/von-hand", data={"ab": "2026-12-16"})
    assert r.status_code == 302 and "/einrichten/zugang/manuell/1" in r.headers["Location"]
    assert ist_manuell(m, 1)
    assert ("manuell", 1) in {(x["art"], x["id"]) for x in zugaenge(m)}


def test_von_hand_ohne_kind_nicht_moeglich(eltern, m):
    _klassenwechsel(eltern, m)
    assert eltern.post("/einrichten/zugang/ohne/1/von-hand", data={"ab": "2026-12-16"}).status_code == 400
    assert "Kind zuordnen" in eltern.get("/einrichten/zugang/ohne/1").get_data(as_text=True)


def test_klasse_mit_lanis_kind_ist_nicht_ohne_zugang(eltern, m):
    from schulausfall.views_einrichten import zugaenge
    _zu_lanis(eltern)
    assert not [x for x in zugaenge(m) if x["art"] == "ohne"]
    assert eltern.get("/einrichten/zugang/ohne/1").status_code == 404
