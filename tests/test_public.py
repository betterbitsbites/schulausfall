from datetime import date

import pytest

from conftest import _login, _user
from schulausfall.export import klassen_export

@pytest.fixture(autouse=True)
def _frisch():
    import schulausfall.public as public
    public._zugriffe.clear()
    public._cache.clear()


# Klasse 09a: Mathe Mo–Fr 1. Std., Englisch Mo 2. Std.; "heute" = Do 10.12.2026


@pytest.fixture
def p(conn_app, base_data, monkeypatch):
    c = conn_app
    c.execute("update school set bundesland='HE', schulform='Gymnasium'")
    c.execute("update klasse set tracking_start='2026-12-01', schuljahr='2026/27'")
    c.execute("insert into student(id,name,klasse_id) values (1,'Anna Geheim',1)")
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (1,1,'2026-12-01')")
    c.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,?,?,?)",
                  [(d, 1, "M") for d in range(5)] + [(0, 2, "E")])
    c.executemany("insert into enrollment values (1,1,?)", [("M",), ("E",)])
    rows = {"2026-12-07": [(1, "M", "Entfall", None)], "2026-12-08": [], "2026-12-09": [(1, "M", "Raumänderung", "Xyz")],
            "2026-12-10": [], "2026-12-11": [(1, "M", "Entfall", None)]}
    for fid, (day, rr) in enumerate(rows.items(), 1):
        rel = "morgen" if day == "2026-12-11" else "heute"
        c.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok) values (?,1,?,1)", (fid, "2026-12-10T07:00" if rel == "morgen" else day + "T07:00"))
        c.execute("insert into vp_day(id,fetch_id,day,relative) values (?,?,?,?)", (fid, fid, day, rel))
        for st, fach, art, vertr in rr:
            c.execute("""insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach,lehrkraft,vertretung)
                         values (?,?,?,'09a',?,?,'Abc',?)""", (fid, st, st, art, fach, vertr))
    c.execute("""insert into manual_entry(scope,student_id,datum_von,datum_bis,art,grund)
                 values ('schueler',1,'2026-12-08','2026-12-08','fehlt','krank Grippe')""")
    c.execute("""insert into manual_entry(scope,student_id,datum_von,datum_bis,art,grund)
                 values ('schueler',1,'2026-12-03','2026-12-03','ausfall','privater Arzttermin')""")
    c.execute("""insert into manual_entry(scope,klasse_id,datum_von,datum_bis,art,grund)
                 values ('klasse',1,'2026-12-10','2026-12-10','ausfall','Ausflug zu Familie Muster')""")
    c.commit()
    import schulausfall.public as public
    monkeypatch.setattr(public, "heute", lambda: date(2026, 12, 10))
    return c


def _text(obj) -> str:
    import json
    return json.dumps(obj, ensure_ascii=False)


def test_export_schema_und_klassendaten(p):
    e = klassen_export(p, 1, date(2026, 12, 7), date(2026, 12, 10))
    assert e["schema"] == 1 and e["instanz"] and e["schule"] == {
        "kennung": "4387", "name": "Gym", "bundesland": "HE", "schulform": "Gymnasium"}
    assert e["klasse"] == {"name": "09a", "schuljahr": "2026/27"}
    tage = {t["datum"]: {s["stunde"]: s for s in t["stunden"]} for t in e["tage"]}
    assert tage["2026-12-07"][1] == {"stunde": 1, "kurs": "M", "fach": "mathematik", "status": "ausgefallen", "art": "Entfall"}
    assert tage["2026-12-09"][1]["status"] == "vertretung" and "art" not in tage["2026-12-09"][1]
    assert tage["2026-12-08"][1]["status"] == "stattgefunden"          # Krankheit eines Kindes zählt nicht
    assert tage["2026-12-10"][1]["status"] == "ausgefallen" and "art" not in tage["2026-12-10"][1]
    assert "2026-12-03" not in tage


def test_export_ohne_personendaten(p):
    t = _text(klassen_export(p, 1, date(2026, 12, 1), date(2026, 12, 11)))
    for geheim in ("Anna", "Geheim", "krank", "Grippe", "Arzttermin", "Xyz", "Abc", "Muster", "gefehlt"):
        assert geheim not in t


@pytest.fixture
def link(p):
    p.execute("update klasse set public_token='kt_test123' where id=1")
    p.commit()
    return p


def test_oeffentliche_seite(link, app):
    r = app.test_client().get("/k/kt_test123")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "09a" in html and "Mathematik" in html
    assert "11.12.2026" in html and "Entfall" in html                  # nächster Schultag
    assert "2 von 4" in html and "50 %" in html     # Mathe 7.–10.12.: Entfall 7.12., Klassen-Ausfall 10.12.
    for geheim in ("Anna", "Grippe", "Xyz", "Abc", "Muster", "gefehlt", "Abmelden"):
        assert geheim not in html
    assert r.headers["Referrer-Policy"] == "no-referrer" and "noindex" in r.headers["X-Robots-Tag"]


def test_oeffentliches_json(link, app):
    r = app.test_client().get("/k/kt_test123.json")
    assert r.status_code == 200 and r.get_json()["schema"] == 1 and "Anna" not in r.get_data(as_text=True)


def test_falscher_oder_entfernter_link(link, app):
    c = app.test_client()
    assert c.get("/k/falsch").status_code == 404
    link.execute("update klasse set public_token=null")
    link.commit()
    assert c.get("/k/kt_test123").status_code == 404


def test_rate_limit(link, app):
    c = app.test_client()
    codes = [c.get("/k/falsch").status_code for _ in range(65)]
    assert codes[0] == 404 and codes[-1] == 429


def test_token_maskiert_im_log():
    import logging
    from schulausfall import PanelTokenMaske
    rec = logging.LogRecord("x", logging.INFO, "", 0, "GET /k/kt_geheim HTTP/1.1", (), None)
    PanelTokenMaske().filter(rec)
    assert "kt_geheim" not in rec.getMessage()


def test_verwaltung_erzeugen_neu_entfernen(p, eltern):
    eltern.post("/einstellungen/klassenlinks/1", data={"aktion": "erzeugen"})
    t1 = p.execute("select public_token from klasse where id=1").fetchone()[0]
    assert t1 and t1 in eltern.get("/einstellungen/klassenlinks").get_data(as_text=True)
    eltern.post("/einstellungen/klassenlinks/1", data={"aktion": "erzeugen"})
    t2 = p.execute("select public_token from klasse where id=1").fetchone()[0]
    assert t2 != t1
    eltern.post("/einstellungen/klassenlinks/1", data={"aktion": "entfernen"})
    assert p.execute("select public_token from klasse where id=1").fetchone()[0] is None
    r = eltern.post("/einstellungen/klassenlinks/1", data={"aktion": "erzeugen"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_oeffentliche_adresse(p, eltern):
    eltern.post("/einstellungen/klassenlinks/1", data={"aktion": "erzeugen"})
    eltern.post("/einstellungen/klassenlinks", data={"basis": "https://schule.example.de/"})
    t = p.execute("select public_token from klasse where id=1").fetchone()[0]
    assert f"https://schule.example.de/k/{t}" in eltern.get("/einstellungen/klassenlinks").get_data(as_text=True)


def test_schueler_darf_nicht_verwalten(p, app):
    _user(p, "anna", "schueler", 1)
    c = app.test_client()
    _login(c, "anna")
    assert c.post("/einstellungen/klassenlinks/1", data={"aktion": "erzeugen"}).status_code in (302, 403)
    assert p.execute("select public_token from klasse where id=1").fetchone()[0] is None


def test_api_export(p, app):
    from schulausfall.api import create_token
    _user(p, "mama", "eltern")
    uid = p.execute("select id from app_user where username='mama'").fetchone()[0]
    tok = create_token(p, uid, "tracker")
    kind = create_token(p, uid, "kind", student_id=1)
    c = app.test_client()
    r = c.get("/api/v1/export?klasse=1&von=2026-12-07&bis=2026-12-10", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200 and r.get_json()["schema"] == 1
    assert c.get("/api/v1/export?klasse=1", headers={"Authorization": f"Bearer {kind}"}).status_code == 403


def test_schulkalender_titel_nicht_oeffentlich(p):
    p.execute("""insert into manual_entry(scope,school_id,datum_von,datum_bis,art,grund,quelle)
                 values ('schule',1,'2026-12-04','2026-12-04','ausfall','Fortbildung Hr. Lehrername','lanis')""")
    p.commit()
    e = klassen_export(p, 1, date(2026, 12, 4), date(2026, 12, 4))
    st = e["tage"][0]["stunden"][0]
    assert st["status"] == "ausgefallen" and st["art"] == "Schultermin" and "Lehrername" not in _text(e)


def test_seite_zwischengespeichert(link, app, monkeypatch):
    import schulausfall.public as public
    public._cache.clear()
    n = [0]
    echt = public.lessons_range
    def zaehle(*a, **kw):
        n[0] += 1
        return echt(*a, **kw)
    monkeypatch.setattr(public, "lessons_range", zaehle)
    c = app.test_client()
    assert c.get("/k/kt_test123").status_code == 200 and c.get("/k/kt_test123").status_code == 200
    assert n[0] == 1


def test_404_nicht_cachen(link, app):
    assert app.test_client().get("/k/kt_falsch").headers["Cache-Control"] == "no-store"


def test_api_export_von_nach_bis(p, app):
    from schulausfall.api import create_token
    _user(p, "mama", "eltern")
    tok = create_token(p, p.execute("select id from app_user").fetchone()[0], "t")
    r = app.test_client().get("/api/v1/export?klasse=1&von=2026-12-10&bis=2026-12-01", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 400
