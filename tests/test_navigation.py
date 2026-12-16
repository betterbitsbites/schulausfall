import pytest

from conftest import _login, _user
from schulausfall import navigation


@pytest.fixture
def n(conn_app):
    c = conn_app
    c.execute("insert into school(id,name,lanis_school_id,dsb_user) values (1,'Musterschule','9999','u')")
    c.execute("insert into school(id,name,lanis_school_id) values (2,'Zweite Schule','')")
    c.execute("insert into klasse(id,school_id,name) values (1,1,'09a'),(2,2,'05b')")
    c.execute("insert into student(id,name,klasse_id,lanis_user) values (1,'Anna',1,'anna')")
    c.execute("insert into student(id,name,klasse_id) values (2,'Ben',2)")
    c.commit()
    return c


def titel(menue):
    return [(e["titel"], e["art"]) for e in menue]


def test_menue_eltern(app, n):
    with app.test_request_context():
        m = navigation.menue(n, {"role": "eltern", "student_id": None})
    assert titel(m) == [("Musterschule", "lanis"), ("Musterschule", "dsb"), ("Zweite Schule", "manuell")]
    lanis = m[0]
    assert [t for t, _ in lanis["links"]] == ["Heute/Morgen", "Stundenplan 09a", "Fächer", "Statistik"]
    assert lanis["links"][1][1] == "/plan/1"
    assert lanis["links"][0][1] == "/?schule=1&art=lanis"
    assert [t for t, _ in m[1]["links"]] == ["Schule"]


def test_menue_kind_nur_eigenes(app, n):
    with app.test_request_context():
        m = navigation.menue(n, {"role": "schueler", "student_id": 2})
    assert titel(m) == [("Zweite Schule", "manuell")]


def test_kind_sieht_kein_einrichten(app, conn_app, n):
    _user(conn_app, "kind", "schueler", 1)
    c = app.test_client()
    _login(c, "kind")
    html = c.get("/").get_data(as_text=True)
    assert "Einrichten" not in html and "Zweite Schule" not in html and "Musterschule" in html


def test_menue_im_kopf(eltern, n):
    html = eltern.get("/?schule=1&art=lanis").get_data(as_text=True)
    assert "menue-schalter" in html and 'class="menu"' in html and "Einrichten" in html and "Zweite Schule" in html


def test_startseite_filtert_nach_schule(eltern, n):
    html = eltern.get("/?schule=2&art=manuell").get_data(as_text=True)
    assert "Ben" in html and "Anna" not in html


def test_statistik_und_faecher_mit_schule(eltern, n):
    assert eltern.get("/statistik?schule=2&art=manuell").headers["Location"].endswith("/statistik/s2")
    assert eltern.get("/faecher-uebersicht?schule=1&art=lanis").headers["Location"].endswith("/faecher-uebersicht/s1")


def test_einrichten_hinweis_bei_fehlgeschlagenem_abruf(n):
    assert navigation.einrichten_hinweis(n) is False
    n.execute("insert into dsb_abruf(school_id,zeit,ok,fehler) values (1,'2026-12-14T07:00',0,'x')")
    n.commit()
    assert navigation.einrichten_hinweis(n) is True


def test_startseite_ohne_zugang_zum_erststart(eltern):
    r = eltern.get("/")
    assert r.status_code == 302 and r.headers["Location"].endswith("/start")


def test_startseite_mehrere_eintraege_kacheln(eltern, n):
    html = eltern.get("/").get_data(as_text=True)
    assert 'class="kachel' in html and "/?schule=2&amp;art=manuell" in html and "Anna" not in html


def test_startseite_ein_eintrag_direkt(eltern, n):
    n.execute("delete from student where id=2")
    n.execute("update school set dsb_user=null")
    n.commit()
    html = eltern.get("/").get_data(as_text=True)
    assert "Anna" in html and 'class="kachel' not in html


def test_startseite_nur_dsb(eltern, n):
    n.execute("delete from student")
    n.commit()
    assert eltern.get("/").headers["Location"].endswith("/schule/1")
