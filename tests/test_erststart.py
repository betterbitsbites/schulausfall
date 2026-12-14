"""Erster Start: E-Mail + Passwort, sofort leerer Stundenplan zum Antippen, Angaben zur Schule erst danach."""
import pytest

from conftest import _login, _user


@pytest.fixture
def neu(app):
    return app.test_client()


def _konto(c):
    return c.post("/willkommen", data={"email": "eltern@example.org", "passwort": "geheim123",
                                       "passwort2": "geheim123"})


def test_login_ohne_konto_fuehrt_zur_willkommensseite(neu):
    assert neu.get("/login").headers["Location"].endswith("/willkommen")


def test_willkommen_legt_konto_an_und_startet(neu, conn_app):
    r = _konto(neu)
    assert r.status_code == 302 and r.headers["Location"].endswith("/start")
    assert conn_app.execute("select username, role from app_user").fetchone()[:] == ("eltern@example.org", "eltern")
    assert neu.get("/start").status_code == 200


@pytest.mark.parametrize("daten", [
    {"email": "keine-mail", "passwort": "geheim123", "passwort2": "geheim123"},
    {"email": "a@example.org", "passwort": "kurz", "passwort2": "kurz"},
    {"email": "a@example.org", "passwort": "geheim123", "passwort2": "anders123"}])
def test_willkommen_prueft_eingaben(neu, conn_app, daten):
    assert neu.post("/willkommen", data=daten).status_code == 400
    assert conn_app.execute("select count(*) from app_user").fetchone()[0] == 0


def test_willkommen_nur_einmal_und_nur_aus_dem_heimnetz(neu, conn_app):
    assert neu.get("/willkommen", environ_base={"REMOTE_ADDR": "198.51.100.7"}).status_code == 404
    assert neu.get("/willkommen", headers={"CF-Connecting-IP": "198.51.100.7"}).status_code == 404
    assert neu.get("/willkommen", headers={"X-Forwarded-For": "198.51.100.7"}).status_code == 404
    _user(conn_app, "mama", "eltern")
    assert neu.get("/willkommen").status_code == 404
    assert neu.get("/login").status_code == 200


@pytest.fixture
def gestartet(neu, conn_app):
    _konto(neu)
    neu.get("/start")
    return neu


def test_start_legt_platzhalter_einmal_an(gestartet, conn_app):
    gestartet.get("/start")
    for t in ("school", "klasse", "student", "plan_version"):
        assert conn_app.execute(f"select count(*) from {t}").fetchone()[0] == 1
    html = gestartet.get("/start").get_data(as_text=True)
    assert "/start/fach?wt=0&amp;st=1" in html and "Lanis" in html and "DSBmobile" in html


def test_fach_setzen_ersetzen_loeschen(gestartet, conn_app):
    assert "Mathematik" in gestartet.get("/start/fach?wt=0&st=1").get_data(as_text=True)
    gestartet.post("/start/fach", data={"wt": "0", "st": "1", "fach": "mathematik"})
    gestartet.post("/start/fach", data={"wt": "0", "st": "1", "fach": "mathematik"})
    rows = conn_app.execute("select wochentag, stunde, kurs from plan_entry").fetchall()
    assert [tuple(r) for r in rows] == [(0, 1, "Mathematik")]
    gestartet.post("/start/fach", data={"wt": "0", "st": "1", "fach": "englisch"})
    assert conn_app.execute("select kurs from plan_entry").fetchone()[0] == "Englisch"
    from schulausfall.status import day_lessons
    from datetime import date, timedelta
    montag = date.today() + timedelta(days=7 - date.today().weekday())
    conn_app.execute("update klasse set tracking_start=?", ((montag - timedelta(days=7)).isoformat(),))
    conn_app.execute("update plan_version set gueltig_ab=?", ((montag - timedelta(days=7)).isoformat(),))
    conn_app.commit()
    assert [l.fach_key for l in day_lessons(conn_app, 1, montag - timedelta(days=7))] == ["englisch"]
    gestartet.post("/start/fach", data={"wt": "0", "st": "1", "fach": ""})
    assert conn_app.execute("select count(*) from plan_entry").fetchone()[0] == 0
    assert gestartet.post("/start/fach", data={"wt": "0", "st": "1", "fach": "quatsch"}).status_code == 400
    assert gestartet.post("/start/fach", data={"wt": "7", "st": "1", "fach": "englisch"}).status_code == 400


def test_angaben(gestartet, conn_app):
    assert "Noch ein paar Angaben" in gestartet.get("/").get_data(as_text=True) or \
        "/start/angaben" in gestartet.get("/").get_data(as_text=True)
    r = gestartet.post("/start/angaben", data={"kind": "Kim", "klasse": "07b", "schule": "Musterschule",
                                               "schulform": "Gymnasium", "schulnummer": "9999"})
    assert r.status_code == 302
    s = conn_app.execute("select name, schulform, lanis_school_id from school").fetchone()
    assert tuple(s) == ("Musterschule", "Gymnasium", "9999")
    assert conn_app.execute("select name from klasse").fetchone()[0] == "07b"
    assert conn_app.execute("select name from student").fetchone()[0] == "Kim"
    assert "/start/angaben" not in gestartet.get("/?schule=1&art=manuell").get_data(as_text=True)


def test_angaben_bestehende_schule_waehlen(gestartet, conn_app):
    conn_app.execute("insert into school(id,name,lanis_school_id) values (9,'Andere Schule','1234')")
    conn_app.commit()
    gestartet.post("/start/angaben", data={"kind": "Kim", "klasse": "07b", "schule_id": "9"})
    assert conn_app.execute("select school_id from klasse").fetchone()[0] == 9
    assert conn_app.execute("select count(*) from school").fetchone()[0] == 1


def test_weiterer_zugang_von_hand(gestartet, conn_app):
    gestartet.post("/start/neu")
    assert conn_app.execute("select count(*) from klasse").fetchone()[0] == 2


def test_login_ohne_gross_klein(neu, conn_app):
    _konto(neu)
    c = neu.application.test_client()
    r = c.post("/login", data={"username": "Eltern@Example.org", "password": "geheim123"})
    assert r.status_code == 302


def test_neu_nur_per_post(gestartet, conn_app):
    gestartet.get("/start?neu=1")
    assert conn_app.execute("select count(*) from klasse").fetchone()[0] == 1


def test_umzug_behaelt_faecherzuordnung(gestartet, conn_app):
    gestartet.post("/start/fach", data={"wt": "0", "st": "1", "fach": "englisch"})
    conn_app.execute("insert into school(id,name,lanis_school_id) values (9,'Andere Schule','1234')")
    conn_app.commit()
    gestartet.post("/start/angaben", data={"schule_id": "9"})
    assert conn_app.execute("select fach_key from course_alias where school_id=9 and kurs_norm='englisch'").fetchone()[0] == "englisch"


def test_hinweis_nur_fuer_aktuellen_platzhalter(gestartet, conn_app):
    gestartet.post("/start/neu")
    gestartet.post("/start/angaben", data={"schule": "Musterschule"})
    html = gestartet.get("/start/angaben").get_data(as_text=True)
    assert 'value="Musterschule"' in html  # bearbeitet den aktuellen, nicht den alten Platzhalter
    assert "/start/angaben" not in gestartet.get("/?schule=2&art=manuell").get_data(as_text=True)


def test_bestehende_schule_ohne_kind_fuehrt_zu_einrichten(eltern, conn_app):
    conn_app.execute("insert into school(id,name,lanis_school_id) values (1,'Musterschule','9999')")
    conn_app.commit()
    assert eltern.get("/").headers["Location"].endswith("/einrichten")
    assert conn_app.execute("select count(*) from school").fetchone()[0] == 1


def test_willkommen_legt_hoechstens_ein_konto_an(app, conn_app):
    from schulausfall.views_einrichten import konto_anlegen
    from schulausfall import db
    with app.app_context():
        c = db.connect(app.config["DB_PATH"])
        assert konto_anlegen(c, "a@example.org", "geheim123") is not None
        assert konto_anlegen(c, "b@example.org", "geheim123") is None
    assert conn_app.execute("select count(*) from app_user").fetchone()[0] == 1
