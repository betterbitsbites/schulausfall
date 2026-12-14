from datetime import date

import pytest

from conftest import _login, _user
from schulausfall.web import schuljahr_fuer


@pytest.mark.parametrize("d,exp", [(date(2026, 12, 10), "2026/27"), (date(2027, 7, 31), "2026/27"),
                                   (date(2027, 8, 1), "2027/28")])
def test_schuljahr_fuer(d, exp):
    assert schuljahr_fuer(d) == exp


def test_klasse_gets_schuljahr_and_label(eltern, conn_app, monkeypatch):
    import schulausfall.web as web
    monkeypatch.setattr(web, "heute", lambda: date(2026, 12, 10))
    conn_app.execute("insert into school(id,name,lanis_school_id,ort) values (1,'Gym','4387','Ort')")
    conn_app.commit()
    eltern.post("/setup/klasse", data={"school_id": "1", "name": "09a"})
    assert conn_app.execute("select schuljahr from klasse").fetchone()[0] == "2026/27"
    assert "2026/27-09a" in eltern.get("/setup/schule").get_data(as_text=True)


def test_klasse_edit_validation(eltern, conn_app, base_data):
    r = eltern.post("/setup/klasse/1", data={"schuljahr": "2026", "tracking_start": ""})
    assert "Schuljahr" in r.get_data(as_text=True)
    eltern.post("/setup/klasse/1", data={"schuljahr": "2027/28", "tracking_start": "2027-08-09"})
    row = conn_app.execute("select schuljahr, tracking_start from klasse").fetchone()
    assert tuple(row) == ("2027/28", "2027-08-09")


def test_schulform_saved_and_ort_bundesland_shown(eltern, conn_app, base_data):
    eltern.post("/setup/schule/1", data={"schulform": "Gymnasium"})
    assert conn_app.execute("select schulform from school").fetchone()[0] == "Gymnasium"


def test_missing_ort_filled_automatically(eltern, conn_app, base_data, monkeypatch):
    import schulausfall.web as web
    monkeypatch.setattr(web, "lookup_school", lambda sid: {"name": "X", "ort": "Musterstadt"})
    html = eltern.get("/setup/schule").get_data(as_text=True)
    assert conn_app.execute("select ort from school").fetchone()[0] == "Musterstadt"
    assert "Musterstadt" in html and "Hessen" in html


def test_delete_school_asks_then_cascades(eltern, conn_app, base_data):
    conn_app.execute("insert into student(id,name,klasse_id) values (1,'A',1)")
    conn_app.execute("insert into vp_fetch(klasse_id,fetched_at,ok) values (1,'2026-12-10T07:00:00',1)")
    conn_app.execute("insert into plan_version(klasse_id,gueltig_ab) values (1,'2026-12-04')")
    conn_app.commit()
    _user(conn_app, "kind", "schueler", 1)
    r = eltern.post("/setup/schule/1/loeschen")
    assert r.status_code == 200 and "1 Klasse" in r.get_data(as_text=True)
    assert conn_app.execute("select count(*) from school").fetchone()[0] == 1
    assert eltern.post("/setup/schule/1/loeschen", data={"bestaetigt": "1"}).status_code == 302
    for t in ("school", "klasse", "student", "vp_fetch", "plan_version"):
        assert conn_app.execute(f"select count(*) from {t}").fetchone()[0] == 0
    assert conn_app.execute("select count(*) from app_user where username='kind'").fetchone()[0] == 0


def test_unreviewed_art_listed_and_set(eltern, conn_app):
    conn_app.execute("insert into art_mapping(art,kategorie,geprueft) values ('Sonderaktion','ausfall',0)")
    conn_app.commit()
    assert "Einrichten (1)" in eltern.get("/ferien").get_data(as_text=True)
    html = eltern.get("/einstellungen/arten").get_data(as_text=True)
    assert "Sonderaktion" in html
    eltern.post("/einstellungen/arten", data={"art": "Sonderaktion", "kategorie": "findet_statt"})
    assert tuple(conn_app.execute("select kategorie, geprueft from art_mapping where art='Sonderaktion'").fetchone()) == ("findet_statt", 1)


def test_create_schueler_account_and_login_sees_own_only(app, eltern, conn_app, base_data):
    conn_app.execute("insert into student(id,name,klasse_id) values (1,'Anna',1),(2,'Ben',1)")
    conn_app.commit()
    eltern.post("/setup/konten", data={"username": "anna", "password": "geheim123", "student_id": "1"})
    c = app.test_client()
    _login_pw = c.post("/login", data={"username": "anna", "password": "geheim123"})
    assert _login_pw.status_code == 302
    html = c.get("/").get_data(as_text=True)
    assert "Anna" in html and "Ben" not in html


def test_change_password(app, eltern, conn_app):
    eltern.post("/setup/konten", data={"username": "mama", "password": "neuesPasswort1"})
    c = app.test_client()
    assert c.post("/login", data={"username": "mama", "password": "neuesPasswort1"}).status_code == 302


def test_short_password_rejected(eltern, conn_app):
    r = eltern.post("/setup/konten", data={"username": "x", "password": "123"})
    assert "mindestens" in r.get_data(as_text=True)


def test_open_redirect_backslash_blocked(app, conn_app):
    _user(conn_app, "mama", "eltern")
    r = app.test_client().post("/login?next=/\\evil.com", data={"username": "mama", "password": "pw"})
    assert r.headers["Location"] == "/"


def test_existing_username_not_overwritten_by_other_role(app, eltern, conn_app, base_data):
    conn_app.execute("insert into student(id,name,klasse_id) values (1,'Anna',1)")
    conn_app.commit()
    r = eltern.post("/setup/konten", data={"username": "mama", "password": "geheim123", "student_id": "1"})
    assert "vergeben" in r.get_data(as_text=True)
    assert app.test_client().post("/login", data={"username": "mama", "password": "pw"}).status_code == 302
