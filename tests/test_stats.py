from datetime import date

import pytest

from conftest import _login, _user
from schulausfall.stats import stats

# Woche 7.–11.12.2026, Mathe Mo–Fr Stunde 1, Englisch Mo Stunde 2


@pytest.fixture
def s(conn_app, base_data):
    c = conn_app
    c.execute("update klasse set tracking_start='2026-12-01'")
    c.execute("insert into student(id,name,klasse_id) values (1,'Anna',1),(2,'Ben',1)")
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (1,1,'2026-12-01')")
    c.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,?,?,?)",
                  [(d, 1, "M") for d in range(5)] + [(0, 2, "E")])
    c.executemany("insert into enrollment values (?,1,?)", [(1, "M"), (1, "E"), (2, "M")])
    rows = {"2026-12-07": [(1, "M", "Entfall")], "2026-12-08": [(1, "M", "Betreuung")],
            "2026-12-09": [(1, "M", "Vertretung")], "2026-12-10": []}
    for fid, (day, rr) in enumerate(rows.items(), 1):
        c.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok) values (?,1,?,1)", (fid, day + "T07:00"))
        c.execute("insert into vp_day(id,fetch_id,day,relative) values (?,?,?,'heute')", (fid, fid, day))
        for st, fach, art in rr:
            c.execute("insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach) values (?,?,?,'09a',?,?)",
                      (fid, st, st, art, fach))
    c.execute("""insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach) values (4,3,3,'09a','Entfall','PH')""")
    c.commit()
    return c


W = (date(2026, 12, 7), date(2026, 12, 11))


def _fach(lst, key):
    return next(f for f in lst if f.fach_key == key)


def test_stats_counts_and_quote(s):
    m = _fach(stats(s, 1, *W, student_id=1), "mathematik")
    assert (m.geplant, m.ausgefallen, m.vertretung, m.stattgefunden, m.unbekannt) == (5, 2, 1, 1, 1)
    assert m.quote == pytest.approx(2 / 4)
    e = _fach(stats(s, 1, *W, student_id=1), "englisch")
    assert (e.geplant, e.stattgefunden) == (1, 1)


def test_term_boundary(s):
    s.execute("insert into term(school_id,schuljahr,name,datum_von,datum_bis) values (1,'2026/27','A','2026-12-01','2026-12-08')")
    s.commit()
    m = _fach(stats(s, 1, date(2026, 12, 1), date(2026, 12, 8), student_id=1), "mathematik")
    assert (m.geplant, m.ausgefallen) == (6, 2)  # 1.–8.12. = 6 Schultage
    n = _fach(stats(s, 1, date(2026, 12, 9), date(2026, 12, 11), student_id=1), "mathematik")
    assert (n.geplant, n.ausgefallen) == (3, 0)


def test_grund_filter(s):
    m = _fach(stats(s, 1, *W, student_id=1, grund="Betreuung"), "mathematik")
    assert m.ausgefallen == 1 and m.geplant == 5


def test_class_stats_never_count_gefehlt(s):
    s.execute("""insert into manual_entry(scope,student_id,datum_von,datum_bis,art,grund)
                 values ('schueler',1,'2026-12-10','2026-12-10','fehlt','Krank')""")
    s.commit()
    assert _fach(stats(s, 1, *W, student_id=1), "mathematik").gefehlt == 1
    k = _fach(stats(s, 1, *W), "mathematik")
    assert k.gefehlt == 0 and k.stattgefunden == 1


def test_statistik_page_and_csv(eltern, s):
    html = eltern.get("/statistik/s1?zeitraum=2026-12-07..2026-12-11").get_data(as_text=True)
    assert "Mathematik" in html and "50" in html and "Betreuung" in html
    csv = eltern.get("/statistik/s1.csv?zeitraum=2026-12-07..2026-12-11")
    assert csv.mimetype == "text/csv"
    lines = csv.get_data(as_text=True).splitlines()
    assert lines[0] == "Fach;geplant;stattgefunden;Vertretung;ausgefallen;gefehlt;unbekannt;Ausfallquote"
    assert "Mathematik;5;1;1;2;0;1;50,0" in lines


def test_statistik_default_term(eltern, s):
    from schulausfall.terms import ensure_terms
    ensure_terms(s, 1, "2026/27")
    html = eltern.get("/statistik/k1").get_data(as_text=True)
    assert "2026/27 1. HJ" in html


def test_schueler_only_own_stats(app, s):
    _user(s, "anna", "schueler", 1)
    cl = app.test_client()
    _login(cl, "anna")
    assert cl.get("/statistik/s1?zeitraum=2026-12-07..2026-12-11").status_code == 200
    assert cl.get("/statistik/s2").status_code == 403
    assert cl.get("/statistik/k1").status_code == 403


def test_bad_zeitraum_falls_back(eltern, s):
    assert eltern.get("/statistik/s1?zeitraum=kaputt").status_code == 200


def test_unmatched_rows_listed(eltern, s):
    html = eltern.get("/abrufe/nicht-zugeordnet?bis=2026-12-11").get_data(as_text=True)
    assert "PH" in html and "10.12.2026" in html
    assert ">M<" not in html


def test_vertretung_als_ausfall(s):
    m = _fach(stats(s, 1, *W, student_id=1, vertretung_als_ausfall=True), "mathematik")
    assert (m.ausgefallen, m.vertretung) == (2, 1)        # Spalten bleiben getrennt
    assert m.quote == pytest.approx(3 / 4)


def test_umschalter_auf_der_seite_und_gemerkt(eltern, s):
    url = "/statistik/s1?zeitraum=2026-12-07..2026-12-11"
    html = eltern.get(url).get_data(as_text=True)
    assert "Vertretung zählt als" in html and "vertretung=ausfall" in html and "50,0 %" in html.replace(".", ",")
    html = eltern.get(url + "&vertretung=ausfall").get_data(as_text=True)
    assert "75,0 %" in html.replace(".", ",")
    assert "75,0 %" in eltern.get(url).get_data(as_text=True).replace(".", ",")   # gemerkt
    csv = eltern.get("/statistik/s1.csv?zeitraum=2026-12-07..2026-12-11").get_data(as_text=True)
    assert "Mathematik;5;1;1;2;0;1;75,0" in csv
    assert "50,0 %" in eltern.get(url + "&vertretung=stattgefunden").get_data(as_text=True).replace(".", ",")


def test_zeitraum_feste_filter(conn_app, base_data, monkeypatch):
    from datetime import date
    from schulausfall import web
    from schulausfall.views_stats import zeitraum
    monkeypatch.setattr(web, "heute", lambda: date(2026, 12, 16))  # Mittwoch
    assert zeitraum(conn_app, 1, "w:1") == (date(2026, 12, 14), date(2026, 12, 16), "diese Woche")
    assert zeitraum(conn_app, 1, "w:2")[0] == date(2026, 12, 7)
    von, bis, label = zeitraum(conn_app, 1, "m:3")
    assert (von, bis, label) == (date(2026, 9, 16), date(2026, 12, 16), "letzte 3 Monate")
    assert zeitraum(conn_app, 1, "m:1")[2] == "letzter Monat"


def test_zeitraum_ferien_zaehlen_nicht(conn_app, base_data, monkeypatch):
    from datetime import date
    from schulausfall import web
    from schulausfall.views_stats import zeitraum
    conn_app.execute("""insert into holiday(bundesland,school_id,datum_von,datum_bis,name,quelle)
                        values ((select bundesland from school where id=1),1,'2027-01-04','2027-01-08','Ferien','manuell')""")
    conn_app.commit()
    monkeypatch.setattr(web, "heute", lambda: date(2027, 1, 13))  # Mittwoch nach einer Ferienwoche
    assert zeitraum(conn_app, 1, "w:2")[0] == date(2026, 12, 28)  # Ferienwoche übersprungen
    monkeypatch.setattr(web, "heute", lambda: date(2027, 1, 6))  # mitten in den Ferien
    assert zeitraum(conn_app, 1, "w:1")[0] == date(2026, 12, 28)  # letzte Woche mit Schule
    von = zeitraum(conn_app, 1, "m:1")[0]
    assert von == date(2026, 12, 2)  # 3 Ferientage im Fenster: 3 Schultage weiter zurück


def test_statistik_endet_heute(s, monkeypatch):
    from datetime import date
    import schulausfall.views_stats as vs
    from schulausfall import web
    monkeypatch.setattr(web, "heute", lambda: date(2026, 12, 16))
    assert vs.statistik_bis(date(2027, 1, 31)) == date(2026, 12, 16)


def test_statistik_eigener_zeitraum_aus_datumsfeldern(eltern, conn_app, base_data):
    conn_app.execute("insert into student(id,name,klasse_id) values (1,'Kind',1)")
    conn_app.commit()
    html = eltern.get("/statistik/s1?zeitraum=eigen&von=2026-11-02&bis=2026-11-20").get_data(as_text=True)
    assert "02.11.2026 – 20.11.2026" in html and 'type="date" name="von" value="2026-11-02"' in html
    assert 'value="m:2"' in html


def test_wechsel_fuer_behaelt_zeitraum(eltern, s):
    html = eltern.get("/statistik/s1?zeitraum=m:1").get_data(as_text=True)
    assert "location='/statistik/'+this.value+location.search" in html


def test_eigener_zeitraum_vorschlag_vier_wochen(conn_app, base_data, monkeypatch):
    from datetime import date
    from schulausfall import web
    from schulausfall.views_stats import zeitraum
    monkeypatch.setattr(web, "heute", lambda: date(2026, 12, 16))
    assert zeitraum(conn_app, 1, "eigen")[:2] == (date(2026, 11, 18), date(2026, 12, 16))


def test_statistik_kacheln_und_balken(eltern, s):
    html = eltern.get("/statistik/s1?zeitraum=2026-12-07..2026-12-11").get_data(as_text=True)
    assert 'class="kacheln-stat"' in html and 'class="fachbalken"' in html
    assert "der Stunden ausgefallen" in html and "von 4 Stunden ausgefallen" in html


def test_statistik_fach_ohne_quote_bricht_nicht(eltern, s, conn_app):
    # nur unbekannte Stunden in einem Zeitraum ohne Daten: Quote None neben Fächern mit Quote
    r = eltern.get("/statistik/s1?zeitraum=2026-12-07..2026-12-31")
    assert r.status_code == 200
