import hashlib

import pytest

from conftest import _login, _user
from schulausfall.api import create_token, user_for_token


@pytest.fixture
def a(conn_app, base_data):
    c = conn_app
    c.execute("update klasse set tracking_start='2026-12-01'")
    c.execute("insert into student(id,name,klasse_id) values (1,'Anna',1),(2,'Ben',1)")
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (1,1,'2026-12-01')")
    c.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,?,1,'M')", [(d,) for d in range(5)])
    c.executemany("insert into enrollment values (?,1,'M')", [(1,), (2,)])
    c.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok) values (1,1,'2026-12-10T07:00',1)")
    c.execute("insert into vp_day(id,fetch_id,day,relative) values (1,1,'2026-12-10','heute'),(2,1,'2026-12-11','morgen')")
    c.execute("insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach) values (2,1,1,'09a','Entfall','M')")
    c.commit()
    return c


@pytest.fixture(autouse=True)
def _heute(monkeypatch):
    from datetime import date
    import schulausfall.api as api
    monkeypatch.setattr(api, "heute", lambda: date(2026, 12, 10))


def _uid(c, name):
    return c.execute("select id from app_user where username=?", (name,)).fetchone()[0]


def test_token_shown_once_stored_hashed(a):
    _user(a, "mama", "eltern")
    tok = create_token(a, _uid(a, "mama"), "HA")
    assert tok.startswith("sa_") and len(tok) > 30
    row = a.execute("select * from api_token").fetchone()
    assert row["token_hash"] == hashlib.sha256(tok.encode()).hexdigest() and tok not in tuple(row)
    assert user_for_token(a, tok)["username"] == "mama"
    assert user_for_token(a, "sa_falsch") is None


def test_api_requires_token(app, a):
    cl = app.test_client()
    assert cl.get("/api/v1/schueler/1").status_code == 401
    assert cl.get("/api/v1/schueler/1", headers={"Authorization": "Bearer sa_x"}).status_code == 401


def test_api_status_payload(app, a):
    _user(a, "mama", "eltern")
    tok = create_token(a, _uid(a, "mama"), "HA")
    r = app.test_client().get("/api/v1/schueler/1", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200
    j = r.get_json()
    assert j["schueler"] == "Anna" and j["klasse"].endswith("09a")
    heute, morgen = j["tage"]
    assert (heute["relativ"], heute["ausfaelle"]) == ("heute", 0)
    assert (morgen["datum"], morgen["relativ"], morgen["ausfaelle"], morgen["vorab"]) == ("2026-12-11", "morgen", 1, True)
    assert morgen["stunden"][0] == {"stunde": 1, "kurs": "M", "fach": "Mathematik", "status": "ausgefallen", "grund": "Entfall"}
    alle = app.test_client().get("/api/v1/schueler", headers={"Authorization": f"Bearer {tok}"}).get_json()
    assert [x["schueler"] for x in alle] == ["Anna", "Ben"]


def test_schueler_token_only_own(app, a):
    _user(a, "anna", "schueler", 1)
    tok = create_token(a, _uid(a, "anna"), "Handy")
    h = {"Authorization": f"Bearer {tok}"}
    cl = app.test_client()
    assert cl.get("/api/v1/schueler/1", headers=h).status_code == 200
    assert cl.get("/api/v1/schueler/2", headers=h).status_code == 403
    assert [x["schueler"] for x in cl.get("/api/v1/schueler", headers=h).get_json()] == ["Anna"]


def test_token_page_and_revoke(app, a, eltern):
    r = eltern.post("/einstellungen/tokens/neu", data={"name": "Home Assistant"})
    html = r.get_data(as_text=True)
    tok = html.split('id="neuer-token">')[1].split("<")[0]
    assert tok.startswith("sa_")
    assert tok not in eltern.get("/einstellungen/tokens").get_data(as_text=True)
    tid = a.execute("select id from api_token").fetchone()[0]
    eltern.post(f"/einstellungen/tokens/{tid}/loeschen")
    assert app.test_client().get("/api/v1/schueler/1", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_cannot_revoke_foreign_token(app, a, eltern):
    _user(a, "anna", "schueler", 1)
    create_token(a, _uid(a, "anna"), "x")
    tid = a.execute("select id from api_token").fetchone()[0]
    cl = app.test_client()
    _login(cl, "anna")
    cl.post(f"/einstellungen/tokens/{tid}/loeschen")  # eigenes: erlaubt
    assert a.execute("select count(*) from api_token").fetchone()[0] == 0
    create_token(a, _uid(a, "mama"), "y")
    tid = a.execute("select id from api_token").fetchone()[0]
    cl.post(f"/einstellungen/tokens/{tid}/loeschen")
    assert a.execute("select count(*) from api_token").fetchone()[0] == 1


def test_webhook_url_rejects_foreign_origin(a, eltern):
    r = eltern.post("/einstellungen/benachrichtigung", data={"url": "http://evil/x"},
                    headers={"Origin": "http://192.0.2.5:8123"})
    assert r.status_code == 403
    assert a.execute("select 1 from setting where key='ha_webhook_url'").fetchone() is None
    ok = eltern.post("/einstellungen/benachrichtigung", data={"url": "http://ha/x"}, headers={"Origin": "http://localhost"})
    assert ok.status_code == 302


def test_new_token_redirect_free_no_store(a, eltern):
    r = eltern.post("/einstellungen/tokens/neu", data={"name": "x"})
    assert "no-store" in r.headers.get("Cache-Control", "")


def test_token_nur_fuer_ein_kind(a, app):
    _user(a, "mama", "eltern")
    tok = create_token(a, _uid(a, "mama"), "Ben", student_id=2)
    c = app.test_client()
    daten = c.get("/api/v1/schueler", headers={"Authorization": f"Bearer {tok}"}).get_json()
    assert [d["schueler"] for d in daten] == ["Ben"]
    assert c.get("/api/v1/schueler/1", headers={"Authorization": f"Bearer {tok}"}).status_code == 403
    assert "Anna" not in c.get(f"/panel/{tok}").get_data(as_text=True)


def test_token_form_kind_waehlen(a, eltern):
    html = eltern.get("/einstellungen/tokens").get_data(as_text=True)
    assert 'name="student_id"' in html and ">Ben<" in html
    eltern.post("/einstellungen/tokens/neu", data={"name": "HA Ben", "student_id": "2"})
    assert a.execute("select student_id from api_token where name='HA Ben'").fetchone()[0] == 2
    assert ">Ben<" in eltern.get("/einstellungen/tokens").get_data(as_text=True)
