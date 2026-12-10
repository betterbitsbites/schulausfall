import pytest

from conftest import _login, _user


@pytest.fixture
def k(conn_app, base_data):
    c = conn_app
    c.execute("update klasse set tracking_start='2026-12-01'")
    c.execute("insert into student(id,name,klasse_id) values (1,'Anna',1),(2,'Ben',1)")
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (1,1,'2026-12-01')")
    c.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,?,?,?)",
                  [(d, s, "M") for d in range(5) for s in (1, 2)])
    c.executemany("insert into enrollment values (?,1,'M')", [(1,), (2,)])
    c.execute("insert into period_time values (1,1,'08:00','08:45'),(1,2,'08:50','09:35')")
    # Abruf für Do 10.12. mit Ausfall Stunde 1, Mi 9.12. ohne Ausfall; Di 8.12. ohne Abruf
    for fid, day, rows in ((1, "2026-12-10", [(1, 1)]), (2, "2026-12-09", [])):
        c.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok) values (?,1,?,1)", (fid, day + "T07:00:00"))
        c.execute("insert into vp_day(id,fetch_id,day,relative) values (?,?,?,'heute')", (fid, fid, day))
        for von, bis in rows:
            c.execute("""insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach)
                         values (?,?,?,'09a','Entfall','M')""", (fid, von, bis))
    c.commit()
    return c


def test_month_colors(eltern, k):
    html = eltern.get("/kalender/s1?monat=2026-12").get_data(as_text=True)
    assert 'class="tag rot"' in html and 'href="/tag/s1/2026-12-10"' in html
    assert 'class="tag grau"' in html and 'class="tag gruen"' in html


def test_tag_lists_lessons_with_status(eltern, k):
    html = eltern.get("/tag/s1/2026-12-10").get_data(as_text=True)
    assert "ausgefallen" in html and "stattgefunden" in html and "08:00" in html and "Mathematik" in html


def test_ganzer_tag_ausgefallen_creates_entry(eltern, k):
    r = eltern.post("/eintrag/neu", data={"ziel": "s1", "scope": "klasse", "art": "ausfall", "grund": "Klassenausflug",
                                          "datum_von": "2026-12-09", "datum_bis": "2026-12-09"})
    assert r.status_code == 302
    e = k.execute("select * from manual_entry").fetchone()
    assert (e["scope"], e["klasse_id"], e["stunde_von"]) == ("klasse", 1, None)
    html = eltern.get("/tag/s2/2026-12-09").get_data(as_text=True)
    assert html.count("Klassenausflug") >= 2 and "stattgefunden" not in html


def test_paedagogischer_tag_scope_schule(eltern, k):
    eltern.post("/eintrag/neu", data={"ziel": "k1", "scope": "schule", "art": "ausfall", "grund": "Pädagogischer Tag",
                                      "datum_von": "2027-01-13", "datum_bis": "2027-01-13", "notiz": "Elternbrief"})
    e = k.execute("select * from manual_entry").fetchone()
    assert (e["scope"], e["school_id"], e["notiz"]) == ("schule", 1, "Elternbrief")


def test_einzelstunde_gefehlt(eltern, k):
    eltern.post("/eintrag/neu", data={"ziel": "s1", "scope": "schueler", "art": "fehlt", "grund": "Krank",
                                      "datum_von": "2026-12-09", "datum_bis": "2026-12-09",
                                      "stunde_von": "2", "stunde_bis": "2"})
    html = eltern.get("/tag/s1/2026-12-09").get_data(as_text=True)
    assert "gefehlt" in html and "stattgefunden" in html


def test_krank_only_for_schueler_scope(eltern, k):
    r = eltern.post("/eintrag/neu", data={"ziel": "s1", "scope": "klasse", "art": "fehlt", "grund": "Krank",
                                          "datum_von": "2026-12-09", "datum_bis": "2026-12-09"})
    assert r.status_code == 400


def test_freitext_grund(eltern, k):
    eltern.post("/eintrag/neu", data={"ziel": "s1", "scope": "klasse", "art": "ausfall", "grund": "Sonstiges",
                                      "grund_text": "Wasserschaden", "datum_von": "2026-12-09", "datum_bis": "2026-12-09"})
    assert k.execute("select grund from manual_entry").fetchone()[0] == "Wasserschaden"


def test_delete_entry(eltern, k):
    eltern.post("/eintrag/neu", data={"ziel": "s1", "scope": "klasse", "art": "ausfall", "grund": "Sonstiges",
                                      "datum_von": "2026-12-09", "datum_bis": "2026-12-09"})
    eid = k.execute("select id from manual_entry").fetchone()[0]
    eltern.post(f"/eintrag/{eid}/loeschen", data={"zurueck": "/tag/s1/2026-12-09"})
    assert k.execute("select count(*) from manual_entry").fetchone()[0] == 0


def test_eintrag_form_prefill(eltern, k):
    html = eltern.get("/eintrag/neu?ziel=s1&datum=2026-12-09&stunde=2").get_data(as_text=True)
    assert 'value="2026-12-09"' in html and 'name="stunde_von" type="number" min="1" max="12" value="2"' in html


def test_schueler_sees_only_own(app, conn_app, k):
    _user(conn_app, "anna", "schueler", 1)
    c = app.test_client()
    _login(c, "anna")
    assert c.get("/kalender/s1?monat=2026-12").status_code == 200
    assert c.get("/kalender/s2?monat=2026-12").status_code == 403
    assert c.get("/kalender/k1?monat=2026-12").status_code == 403
    assert c.get("/tag/s2/2026-12-10").status_code == 403
    assert c.post("/eintrag/neu", data={"ziel": "s1", "scope": "schueler", "art": "fehlt", "grund": "Krank",
                                        "datum_von": "2026-12-09", "datum_bis": "2026-12-09"}).status_code == 403
    assert "Ganzer Tag ausgefallen" not in c.get("/tag/s1/2026-12-10").get_data(as_text=True)


def test_index_shows_student_status(eltern, k, monkeypatch):
    import schulausfall.web as web
    from datetime import date
    monkeypatch.setattr(web, "heute", lambda: date(2026, 12, 10))
    html = eltern.get("/").get_data(as_text=True)
    assert "Anna" in html and "Ben" in html and "ausgefallen" in html and "11.12.2026" in html


def test_kalender_fach_filter(eltern, k):
    k.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,?,3,'E')", [(d,) for d in range(5)])
    k.executemany("insert into enrollment values (?,1,'E')", [(1,), (2,)])
    k.execute("""insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach) values (2,3,3,'09a','Entfall','E')""")
    k.commit()
    alle = eltern.get("/kalender/s1?monat=2026-12").get_data(as_text=True)
    assert 'class="tag rot" href="/tag/s1/2026-12-09' in alle
    m = eltern.get("/kalender/s1?monat=2026-12&fach=mathematik").get_data(as_text=True)
    assert 'class="tag gruen" href="/tag/s1/2026-12-09' in m and 'class="tag rot" href="/tag/s1/2026-12-10' in m
    assert '<option value="englisch"' in m and '<option value="mathematik" selected' in m


def test_kalender_ziel_select(eltern, k):
    html = eltern.get("/kalender/s1?monat=2026-12").get_data(as_text=True)
    assert '<option value="s2"' in html and '<option value="k1"' in html


def test_kalender_blau_for_vertretung(eltern, k):
    k.execute("""insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach) values (2,1,1,'09a','Vertretung','M')""")
    k.commit()
    html = eltern.get("/kalender/s1?monat=2026-12").get_data(as_text=True)
    assert 'class="tag blau" href="/tag/s1/2026-12-09' in html
    assert "mit Vertretung" in eltern.get("/tag/s1/2026-12-09").get_data(as_text=True)


def test_lanis_entry_marked_and_not_deletable(eltern, k):
    k.execute("""insert into manual_entry(id,scope,school_id,datum_von,datum_bis,art,grund,quelle)
                 values (9,'schule',1,'2026-12-09','2026-12-09','ausfall','Pädagogischer Tag','lanis')""")
    k.commit()
    html = eltern.get("/tag/s1/2026-12-09").get_data(as_text=True)
    assert "(Lanis-Kalender)" in html and "(Eintrag)" not in html
    eltern.post("/eintrag/9/loeschen", data={"zurueck": "/"})
    assert k.execute("select count(*) from manual_entry where id=9").fetchone()[0] == 1
