from datetime import date, datetime
from pathlib import Path

import pytest

from conftest import _login, _user
from schulausfall import crypto
from schulausfall.unterricht import auto_zuordnen, fetch_unterricht

FX = Path(__file__).parent / "fixtures"
UEB = (FX / "meinunterricht_07d.html").read_text(encoding="utf-8")
BIO = (FX / "kurs_bio_07d.html").read_text(encoding="utf-8")
T0 = datetime(2026, 12, 10, 8, 0)


def client(ueb=UEB):
    class Fake:
        pages = []
        def __init__(self, *a): pass
        def login(self): pass
        def get_page(self, path):
            Fake.pages.append(path)
            if path == "/meinunterricht.php":
                return ueb
            return BIO if path.endswith("id=6841") else "<html></html>"
        def logout(self): pass
    return Fake


# Stundenplan 07d: BIO (L10), G (L10), M (L14), SPA (L16), PH (L99, nicht in Lanis)
PLAN = [(1, 1, "BIO", "L10"), (2, 1, "G", "L10"), (3, 1, "M", "L14"), (4, 1, "SPA", "L16"), (0, 2, "PH", "L99")]


@pytest.fixture
def u(conn_app, base_data, key_file):
    c = conn_app
    c.execute("update klasse set name='07d', tracking_start='2026-12-01'")
    c.execute("insert into student(id,name,klasse_id,lanis_user,lanis_password_enc) values (1,'Anna',1,'u',?)",
              (crypto.encrypt("pw", key_file),))
    c.execute("insert into student(id,name,klasse_id) values (2,'Ben',1)")
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (1,1,'2026-12-01')")
    c.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs,lehrkraft) values (1,?,?,?,?)", PLAN)
    c.executemany("insert into enrollment values (1,1,?)", [("BIO",), ("G",), ("M",), ("PH",)])
    c.commit()
    return c, key_file


def _map(c):
    return {r["name"] + "/" + r["lehrkraft"]: r["kurs"] for r in c.execute("select * from lanis_kurs where aktiv=1")}


def test_fetch_upserts_and_deactivates(u):
    c, kf = u
    assert fetch_unterricht(c, 1, kf, client(), now=T0) is True
    assert c.execute("select count(*) from lanis_kurs where student_id=1").fetchone()[0] == 11
    assert c.execute("select count(*) from lanis_eintrag").fetchone()[0] == 24
    weniger = UEB.replace("a=sus_view&id=6841", "a=x")
    fetch_unterricht(c, 1, kf, client(weniger), now=datetime(2026, 12, 10, 11, 0))
    assert c.execute("select aktiv from lanis_kurs where lanis_id=6841").fetchone()[0] == 0
    assert c.execute("select count(*) from lanis_eintrag").fetchone()[0] == 24  # Historie bleibt


def test_auto_mapping_by_teacher_and_fach(u):
    c, kf = u
    fetch_unterricht(c, 1, kf, client(), now=T0)
    m = _map(c)
    assert m["Biologie 07d/L10"] == "BIO" and m["Geschichte 07d/L10"] == "G"  # gleiche Lehrkraft, Fach entscheidet
    assert m["Mathematik 07d/L14"] == "M" and m["Spanisch 07d/L16"] == "SPA"
    assert m["Mathematik 07d/"] is None and m["Deutsch 7d/L15"] is None


def test_manual_mapping_kept(u, eltern):
    c, kf = u
    fetch_unterricht(c, 1, kf, client(), now=T0)
    lk = c.execute("select id from lanis_kurs where name='Deutsch 7d'").fetchone()[0]
    eltern.post("/faecher-uebersicht/s1/zuordnung", data={"lanis_kurs_id": lk, "kurs": "PH"})
    auto_zuordnen(c, 1)
    assert tuple(c.execute("select kurs, kurs_manuell from lanis_kurs where id=?", (lk,)).fetchone()) == ("PH", 1)


def test_overview_lists_topics_with_link(u, eltern):
    c, kf = u
    fetch_unterricht(c, 1, kf, client(), now=T0)
    html = eltern.get("/faecher-uebersicht/s1").get_data(as_text=True)
    assert "Early experiments on photosynthesis" in html
    assert "https://start.schulportal.hessen.de/meinunterricht.php?a=sus_view&amp;id=6841#eintrag20261208" in html
    assert "Biologie" in html and "08.12.2026" in html


def test_gegenpruefung(u, eltern):
    c, kf = u
    fetch_unterricht(c, 1, kf, client(), now=T0)
    html = eltern.get("/faecher-uebersicht/s1").get_data(as_text=True)
    teil = html.split('id="gegenpruefung"')[1].split("</section>")[0]
    assert "Mathematik 07d" in teil and "Deutsch 7d" in teil      # in Lanis, nicht zugeordnet
    assert "PH" in teil                                          # belegt, aber kein Lanis-Kurs
    assert "SPA" in teil                                         # in Lanis, aber nicht belegt


def test_belegung_vorschlag_from_lanis(u, eltern):
    c, kf = u
    fetch_unterricht(c, 1, kf, client(), now=T0)
    c.execute("delete from enrollment")
    c.commit()
    html = eltern.get("/belegung/1").get_data(as_text=True)
    assert 'value="SPA" checked' in html and 'value="BIO" checked' in html
    assert 'value="PH" checked' in html  # Pflichtfächer bleiben immer vorausgewählt (Review-Fix)
    assert "aus Lanis" in html


def test_two_hour_throttle(u):
    c, kf = u
    f = client()
    assert fetch_unterricht(c, 1, kf, f, now=T0) is True
    n = len(f.pages)
    assert fetch_unterricht(c, 1, kf, f, now=datetime(2026, 12, 10, 9, 59)) is False
    assert len(f.pages) == n
    assert fetch_unterricht(c, 1, kf, f, now=datetime(2026, 12, 10, 10, 0)) is True


def test_no_credentials_false(u):
    c, kf = u
    assert fetch_unterricht(c, 2, kf, client(), now=T0) is False


def test_schueler_only_own(app, u):
    c, kf = u
    _user(c, "anna", "schueler", 1)
    cl = app.test_client()
    _login(cl, "anna")
    assert cl.get("/faecher-uebersicht/s1").status_code == 200
    assert cl.get("/faecher-uebersicht/s2").status_code == 403
    assert cl.post("/faecher-uebersicht/s1/zuordnung", data={"lanis_kurs_id": 1, "kurs": ""}).status_code == 403


def test_job_window():
    from schulausfall.fetcher import due_jobs
    assert "unterricht" in due_jobs(datetime(2026, 12, 14, 17, 0))          # Mo 17 Uhr, einmal am Tag
    assert "unterricht" not in due_jobs(datetime(2026, 12, 14, 6, 0)) and "unterricht" not in due_jobs(datetime(2026, 12, 12, 17, 0))


def test_handshake_failure_still_stores_entries(u):
    from schulausfall.lanis import LanisError
    c, kf = u
    base = client()

    class NoCrypt(base):
        def enable_decryption(self):
            raise LanisError("abgelehnt")
    assert fetch_unterricht(c, 1, kf, NoCrypt, now=T0) is True
    assert c.execute("select count(*) from lanis_eintrag where anwesenheit is null").fetchone()[0] == 24
    c.execute("update lanis_eintrag set anwesenheit='entschuldigt' where datum='2026-12-01'")
    c.commit()
    fetch_unterricht(c, 1, kf, NoCrypt, now=datetime(2026, 12, 10, 11, 0))
    assert c.execute("select count(*) from lanis_eintrag where anwesenheit='entschuldigt'").fetchone()[0] == 2


def test_belegung_vorschlag_keeps_unmapped_single_courses(u, eltern):
    c, kf = u
    c.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs,lehrkraft) values (1,0,5,'XYZ','')")
    c.commit()
    fetch_unterricht(c, 1, kf, client(), now=T0)
    c.execute("delete from enrollment")
    c.commit()
    html = eltern.get("/belegung/1").get_data(as_text=True)
    assert 'value="XYZ" checked' in html


def test_belegung_vorschlag_picks_lanis_course_in_wahlgruppe(u, eltern):
    c, kf = u
    c.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs,lehrkraft) values (1,4,1,'REV','L17'),(1,4,1,'ETH','L88')")
    c.commit()
    fetch_unterricht(c, 1, kf, client(), now=T0)
    c.execute("delete from enrollment")
    c.commit()
    html = eltern.get("/belegung/1").get_data(as_text=True)
    assert 'value="REV" checked' in html and 'value="ETH" checked' not in html


def _lk(c, lid, name, lehrer, letzte):
    c.execute("insert into lanis_kurs(student_id,lanis_id,name,lehrkraft) values (1,?,?,?)", (lid, name, lehrer))
    kid = c.execute("select id from lanis_kurs where lanis_id=?", (lid,)).fetchone()[0]
    c.execute("insert into lanis_eintrag(lanis_kurs_id,datum,stunde_von,thema) values (?,?,1,'t')", (kid, letzte))
    c.commit()
    return kid


def test_teacher_match_requires_same_fach(u):
    c, kf = u
    c.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs,lehrkraft) values (1,2,8,'WU INformatik 02','L15')")
    c.commit()
    fetch_unterricht(c, 1, kf, client(), now=T0)
    assert _map(c)["Deutsch 7d/L15"] is None  # L15 unterrichtet im Plan nur Informatik


def test_teacher_change_old_course_unmapped(u):
    c, kf = u
    c.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs,lehrkraft) values (1,4,1,'CH','Cyb'),(1,2,8,'WU INformatik 02','Loh')")
    c.commit()
    alt = _lk(c, 1, "Chemie 09a", "Loh", "2026-09-18")
    neu = _lk(c, 2, "Chemie 09a (091CH07-GYM)", "Cyb", "2026-12-04")
    auto_zuordnen(c, 1)
    assert c.execute("select kurs from lanis_kurs where id=?", (alt,)).fetchone()[0] is None
    assert c.execute("select kurs from lanis_kurs where id=?", (neu,)).fetchone()[0] == "CH"
    from schulausfall.unterricht import gegenpruefung
    gp = gegenpruefung(c, 1)
    assert [x["id"] for x in gp["veraltet"]] == [alt]
    assert alt not in [x["id"] for x in gp["ohne"]]


def test_old_course_same_teacher_as_plan_still_unmapped(u):
    c, kf = u
    c.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs,lehrkraft) values (1,4,1,'CH','Loh')")
    c.commit()
    alt = _lk(c, 1, "Chemie 09a", "Loh", "2026-09-18")
    _lk(c, 2, "Chemie 09a (091CH07-GYM)", "Cyb", "2026-12-04")
    auto_zuordnen(c, 1)
    assert c.execute("select kurs from lanis_kurs where id=?", (alt,)).fetchone()[0] is None


def test_wahlunterricht_may_appear_twice(u):
    c, kf = u
    c.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs,lehrkraft) values (1,2,1,'WU Astro','A1'),(1,2,2,'WU Cajon','A2')")
    c.commit()
    a = _lk(c, 1, "WU Astronomie 09a", "A1", "2026-09-18")
    b = _lk(c, 2, "WU Cajon 09a", "A2", "2026-12-04")
    auto_zuordnen(c, 1)
    got = {r[0]: r[1] for r in c.execute("select id, kurs from lanis_kurs")}
    assert got[a] == "WU Astro" and got[b] == "WU Cajon"


def test_nav_hint_when_mapping_open(u, eltern):
    c, kf = u
    html = eltern.get("/").get_data(as_text=True)
    assert 'class="hinweis-rot"' not in html
    fetch_unterricht(c, 1, kf, client(), now=T0)   # SPA in Lanis, nicht belegt; PH ohne Lanis-Kurs
    html = eltern.get("/").get_data(as_text=True)
    assert 'class="hinweis-rot"' in html


def test_reset_to_automatic(u, eltern):
    c, kf = u
    fetch_unterricht(c, 1, kf, client(), now=T0)
    lk = c.execute("select id from lanis_kurs where name='Spanisch 07d'").fetchone()[0]
    eltern.post("/faecher-uebersicht/s1/zuordnung", data={"lanis_kurs_id": lk, "kurs": "PH"})
    eltern.post("/faecher-uebersicht/s1/zuordnung", data={"lanis_kurs_id": lk, "kurs": "__auto__"})
    assert tuple(c.execute("select kurs, kurs_manuell from lanis_kurs where id=?", (lk,)).fetchone()) == ("SPA", 0)


def test_overview_collapsible_and_fach_filter(u, eltern):
    c, kf = u
    fetch_unterricht(c, 1, kf, client(), now=T0)
    html = eltern.get("/faecher-uebersicht/s1").get_data(as_text=True)
    assert "<details" in html and "<details open" in html          # Gegenprüfung hat offene Punkte -> aufgeklappt
    assert '<option value="BIO"' in html
    gef = eltern.get("/faecher-uebersicht/s1?fach=BIO").get_data(as_text=True)
    assert "Early experiments" in gef and "(M)</span>" not in gef and '<option value="BIO" selected' in gef


def test_only_absences_shown(u, eltern):
    c, kf = u
    fetch_unterricht(c, 1, kf, client(), now=T0)
    c.execute("update lanis_eintrag set anwesenheit='99eda14c48dcc77839613007e2b41579 anwesend'")
    c.execute("update lanis_eintrag set anwesenheit='670a4166b2ed0a642faaa0547dfc070f fehlend' where datum='2026-12-01'")
    c.commit()
    html = eltern.get("/faecher-uebersicht/s1").get_data(as_text=True)
    assert "99eda14c" not in html and "670a4166" not in html and ">fehlend<" in html and "anwesend" not in html


def test_overview_schueler_auswahl(u, eltern):
    c, kf = u
    html = eltern.get("/faecher-uebersicht/s1").get_data(as_text=True)
    assert 'name="ziel"' in html and 'value="s1" selected' in html
