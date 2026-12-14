import pytest

from conftest import _login, _user


@pytest.fixture
def z(conn_app):
    c = conn_app
    c.execute("insert into school(id,name,lanis_school_id,dsb_user) values (1,'Musterschule','9999','u')")
    c.execute("insert into school(id,name,lanis_school_id) values (2,'Zweite Schule','')")
    c.execute("insert into klasse(id,school_id,name) values (1,1,'09a'),(2,2,'05b'),(3,1,'07c')")
    c.execute("insert into student(id,name,klasse_id,lanis_user) values (1,'Anna',1,'anna')")
    c.execute("insert into student(id,name,klasse_id) values (2,'Ben',2)")
    c.execute("insert into vp_fetch(klasse_id,fetched_at,ok,error) values (1,'2026-12-14T07:00',0,'LanisLoginError')")
    c.execute("insert into vp_fetch(klasse_id,fetched_at,ok) values (3,'2026-12-14T07:00',1)")
    c.execute("insert into dsb_abruf(school_id,zeit,ok) values (1,'2026-12-14T07:30',1)")
    c.commit()
    return c


def test_zugaenge_liste(eltern, z):
    html = eltern.get("/einrichten").get_data(as_text=True)
    assert "Anna" in html and "Fehler" in html and "LanisLoginError" in html
    assert "/einrichten/zugang/dsb/1" in html and "/einrichten/zugang/manuell/2" in html
    assert "Zugang hinzufügen" in html and 'href="/einstellungen"' in html


def test_zugang_lanis_seite(eltern, z):
    html = eltern.get("/einrichten/zugang/lanis/1").get_data(as_text=True)
    assert "/plan/1" in html and "/belegung/1" in html and "LanisLoginError" in html
    assert "07c" not in html  # Protokoll nur der eigenen Klasse


def test_zugang_dsb_und_manuell(eltern, z):
    assert "/einstellungen/dsb/zuordnung" in eltern.get("/einrichten/zugang/dsb/1").get_data(as_text=True)
    assert "/plan/2" in eltern.get("/einrichten/zugang/manuell/2").get_data(as_text=True)
    assert eltern.get("/einrichten/zugang/lanis/2").status_code == 404
    assert eltern.get("/einrichten/zugang/quatsch/1").status_code == 404


def test_einstellungen_hub(eltern, z):
    html = eltern.get("/einstellungen").get_data(as_text=True)
    for url in ("/einstellungen/abrufe", "/einstellungen/arten", "/setup/konten", "/einstellungen/tracker",
                "/einstellungen/tokens", "/einstellungen/benachrichtigung", "/einstellungen/klassenlinks"):
        assert url in html


def test_kind_kein_einrichten(app, conn_app, z):
    _user(conn_app, "kind", "schueler", 1)
    c = app.test_client()
    _login(c, "kind")
    for url in ("/einrichten", "/einstellungen", "/einrichten/zugang/lanis/1"):
        assert c.get(url).status_code in (302, 403)
