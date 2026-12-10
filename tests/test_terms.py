from datetime import date

from schulausfall.terms import ensure_terms, term_for, terms_for


def _school(c):
    c.execute("insert into school(id,name,lanis_school_id) values (1,'S','1')")
    c.commit()


def test_ensure_terms_creates_two_halves_once(conn):
    _school(conn)
    ensure_terms(conn, 1, "2026/27")
    ensure_terms(conn, 1, "2026/27")
    ts = [(t["name"], t["datum_von"], t["datum_bis"]) for t in terms_for(conn, 1)]
    assert ts == [("2026/27 2. HJ", "2027-02-01", "2027-07-31"), ("2026/27 1. HJ", "2026-08-01", "2027-01-31")]
    assert term_for(conn, 1, date(2027, 1, 31))["name"] == "2026/27 1. HJ"
    assert term_for(conn, 1, date(2027, 2, 1))["name"] == "2026/27 2. HJ"


def test_edit_term_dates(eltern, conn_app, base_data):
    ensure_terms(conn_app, 1, "2026/27")
    t = conn_app.execute("select id from term where name='2026/27 1. HJ'").fetchone()[0]
    r = eltern.post("/zeitabschnitte/1", data={"id": t, "name": "2026/27 1. HJ",
                                                "datum_von": "2026-08-10", "datum_bis": "2027-01-29"})
    assert r.status_code == 302
    assert tuple(conn_app.execute("select datum_von, datum_bis from term where id=?", (t,)).fetchone()) == \
        ("2026-08-10", "2027-01-29")
    html = eltern.get("/zeitabschnitte/1").get_data(as_text=True)
    assert "2026/27 1. HJ" in html and "29.01.2027" in html


def test_new_and_delete_term(eltern, conn_app, base_data):
    eltern.post("/zeitabschnitte/1", data={"name": "Projektwoche", "datum_von": "2027-03-01", "datum_bis": "2027-03-05"})
    t = conn_app.execute("select * from term where name='Projektwoche'").fetchone()
    assert t["schuljahr"] == "2026/27"
    eltern.post(f"/zeitabschnitte/1/{t['id']}/loeschen")
    assert conn_app.execute("select count(*) from term where name='Projektwoche'").fetchone()[0] == 0


def test_invalid_range_rejected(eltern, conn_app, base_data):
    r = eltern.post("/zeitabschnitte/1", data={"name": "x", "datum_von": "2027-03-05", "datum_bis": "2027-03-01"})
    assert r.status_code == 400
    assert eltern.post("/zeitabschnitte/1", data={"name": "x", "datum_von": "kaputt"}).status_code == 400


def test_new_klasse_creates_terms(eltern, conn_app, base_data):
    eltern.post("/setup/klasse", data={"school_id": "1", "name": "07d"})
    assert conn_app.execute("select count(*) from term where school_id=1").fetchone()[0] == 2


def test_deleted_default_term_stays_deleted(eltern, conn_app, base_data):
    from schulausfall.web import heute, schuljahr_fuer
    sj = schuljahr_fuer(heute())
    ensure_terms(conn_app, 1, sj)
    t = conn_app.execute("select id from term where name=?", (f"{sj} 1. HJ",)).fetchone()[0]
    eltern.post(f"/zeitabschnitte/1/{t}/loeschen")
    eltern.get("/zeitabschnitte/1")
    eltern.get("/statistik/k1")
    assert conn_app.execute("select count(*) from term where name=?", (f"{sj} 1. HJ",)).fetchone()[0] == 0
