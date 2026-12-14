import json
from pathlib import Path

import pytest

from conftest import _login, _user
from schulausfall import crypto

FIX = (Path(__file__).parent / "fixtures" / "klassenplan_09a.html").read_text(encoding="utf-8")


class FakeLanis:
    def __init__(self, *a): pass
    def login(self): pass
    def get_klassenplan_html(self, klasse): return FIX
    def logout(self): pass


@pytest.fixture
def ready(app, conn_app, base_data, monkeypatch):
    import schulausfall.views_plan as vp
    monkeypatch.setattr(vp, "LanisClient", FakeLanis)
    conn_app.execute("insert into student(id,name,klasse_id,lanis_user,lanis_password_enc) values (1,'A',1,'u',?)",
                     (crypto.encrypt("pw", app.config["KEY_FILE"]),))
    conn_app.commit()
    return conn_app


def _import(eltern, gueltig="2026-12-04"):
    r = eltern.post("/plan/1/import")
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    draft = html.split('name="draft" value="')[1].split('"')[0]
    import html as h
    return eltern.post("/plan/1/import/speichern", data={"gueltig_ab": gueltig, "draft": h.unescape(draft)})


def test_import_shows_draft(eltern, ready):
    html = eltern.post("/plan/1/import").get_data(as_text=True)
    assert "WU Cajón" in html and 'value="2026-12-04"' in html


def test_save_creates_version_entries_times_aliases(eltern, ready):
    assert _import(eltern).status_code == 302
    c = ready
    v = c.execute("select * from plan_version").fetchone()
    assert v["gueltig_ab"] == "2026-12-04" and v["quelle"] == "lanis"
    assert c.execute("select count(*) from plan_entry where plan_version_id=?", (v["id"],)).fetchone()[0] > 40
    assert tuple(c.execute("select von, bis from period_time where school_id=1 and stunde=3").fetchone()) == ("09:55", "10:40")
    assert c.execute("select fach_key from course_alias where kurs_norm='biobili'").fetchone()[0] == "biologie"


def test_save_same_date_replaces_and_keeps_enrollment(eltern, ready):
    _import(eltern)
    vid = ready.execute("select id from plan_version").fetchone()[0]
    ready.execute("insert into enrollment values (1,?,'BIO_BILI')", (vid,))
    ready.commit()
    _import(eltern)
    assert ready.execute("select count(*) from plan_version").fetchone()[0] == 1
    assert ready.execute("select kurs from enrollment").fetchall()[0][0] == "BIO_BILI"


def test_new_version_carries_enrollment(eltern, ready):
    _import(eltern)
    vid = ready.execute("select id from plan_version").fetchone()[0]
    ready.execute("insert into enrollment values (1,?,'BIO_BILI')", (vid,))
    ready.commit()
    _import(eltern, "2027-02-01")
    v2 = ready.execute("select id from plan_version where gueltig_ab='2027-02-01'").fetchone()[0]
    assert ready.execute("select kurs from enrollment where plan_version_id=?", (v2,)).fetchone()[0] == "BIO_BILI"


def test_add_copy_and_delete_entry(eltern, ready):
    _import(eltern)
    vid = ready.execute("select id from plan_version").fetchone()[0]
    eltern.post(f"/plan/version/{vid}", data={"aktion": "hinzufuegen", "wochentag": "4", "stunde": "9", "kurs": "AG Robotik", "raum": "C1"})
    eid = ready.execute("select id from plan_entry where kurs='AG Robotik'").fetchone()[0]
    eltern.post(f"/plan/version/{vid}", data={"aktion": "loeschen", "entry_id": str(eid)})
    assert ready.execute("select count(*) from plan_entry where kurs='AG Robotik'").fetchone()[0] == 0
    r = eltern.post(f"/plan/version/{vid}", data={"aktion": "kopieren", "neu_ab": "2027-01-11"})
    assert r.status_code == 302
    assert ready.execute("select count(*) from plan_version").fetchone()[0] == 2


def test_plan_page_shows_raster(eltern, ready):
    _import(eltern)
    html = eltern.get("/plan/1").get_data(as_text=True)
    assert "091PH05" in html and "04.12.2026" in html


def test_faecher_update(eltern, ready):
    _import(eltern)
    eltern.post("/faecher/1", data={"fach__biobili": "chemie", "bili__biobili": "1"})
    row = ready.execute("select fach_key, bilingual from course_alias where kurs_norm='biobili'").fetchone()
    assert tuple(row) == ("chemie", 1)
    assert "Biologie" in eltern.get("/faecher/1").get_data(as_text=True)


def test_schueler_forbidden(app, conn_app, ready):
    _user(conn_app, "kind", "schueler", 1)
    c = app.test_client()
    _login(c, "kind")
    assert c.get("/plan/1").status_code == 403
    assert c.post("/plan/1/import").status_code == 403


@pytest.fixture
def plan(ready):
    from datetime import date
    from schulausfall.plan_parser import parse_klassenplan
    from schulausfall.views_plan import save_version
    return save_version(ready, 1, date(2026, 12, 4), parse_klassenplan(FIX).entries, "lanis")


def _kurse(conn, vid):
    return {r[0] for r in conn.execute("select kurs from enrollment where student_id=1 and plan_version_id=?", (vid,))}


def _group_name(html, kurs):
    return html.split(f'value="{kurs}"')[0].rsplit('name="', 1)[1].split('"')[0]


def test_single_course_slots_preselected(eltern, ready, plan):
    html = eltern.get("/belegung/1").get_data(as_text=True)
    assert 'value="SPA" checked' in html and "noch keine Belegung" in html


def test_choose_one_of_many_and_applies_everywhere(eltern, ready, plan):
    html = eltern.get("/belegung/1").get_data(as_text=True)
    data = {"einzel": ["SPA", "M", "E", "091D01"],
            _group_name(html, "WU Cajón"): "WU Cajón",
            _group_name(html, "BIO_BILI"): "BIO_BILI"}
    # WPU Latein liegt in zwei Wahlfenstern (Mi 1-2 mit vielen, Mo 8 mit Chinesisch) – nur eins wählen
    data[_group_name(html, "WPU Chinesisch")] = ""
    assert eltern.post("/belegung/1", data=data).status_code == 302
    k = _kurse(ready, plan)
    assert {"WU Cajón", "BIO_BILI", "SPA"} <= k and "BIO" not in k and "WU Astronomie" not in k


def test_save_replaces(eltern, ready, plan):
    eltern.post("/belegung/1", data={"einzel": ["SPA"]})
    eltern.post("/belegung/1", data={"einzel": ["M"]})
    assert _kurse(ready, plan) == {"M"}
    assert 'value="M" checked' in eltern.get("/belegung/1").get_data(as_text=True)


def test_enrollment_drives_student_lessons(eltern, ready, plan):
    from datetime import date
    from schulausfall.status import day_lessons
    ready.execute("update klasse set tracking_start='2026-12-01'")
    ready.commit()
    html = eltern.get("/belegung/1").get_data(as_text=True)
    eltern.post("/belegung/1", data={_group_name(html, "WU Cajón"): "WPU Latein"})
    montag = day_lessons(ready, 1, date(2026, 12, 7), 1)
    assert [(l.stunde, l.kurs) for l in montag] == [(8, "WPU Latein")]


def test_new_course_in_new_version_is_flagged(eltern, ready, plan):
    from datetime import date
    from schulausfall.plan_parser import PlanEntryData
    from schulausfall.views_plan import save_version
    eltern.post("/belegung/1", data={"einzel": ["SPA", "M"]})
    rows = ready.execute("select * from plan_entry where plan_version_id=?", (plan,)).fetchall()
    entries = [PlanEntryData(r["wochentag"], r["stunde"], r["kurs"]) for r in rows] + [PlanEntryData(4, 9, "AG Robotik")]
    v2 = save_version(ready, 1, date(2027, 2, 1), entries, "manuell")
    html = eltern.get(f"/belegung/1/{v2}").get_data(as_text=True)
    assert "neu" in html and 'value="AG Robotik" checked' in html and 'value="E" checked' not in html
    eltern.post(f"/belegung/1/{v2}", data={"einzel": ["SPA", "M"]})
    assert "neu:" not in eltern.get(f"/belegung/1/{v2}").get_data(as_text=True)


def test_index_hints_unreviewed_enrollment(eltern, ready, plan):
    assert "Belegung prüfen" in eltern.get("/").get_data(as_text=True)
    eltern.post("/belegung/1", data={"einzel": ["SPA"]})
    assert "Belegung prüfen" not in eltern.get("/").get_data(as_text=True)


def test_plan_page_links_belegung(eltern, conn_app, base_data):
    conn_app.execute("insert into student(id,name,klasse_id) values (7,'Zora',1)")
    conn_app.commit()
    html = eltern.get("/plan/1").get_data(as_text=True)
    assert 'href="/belegung/7"' in html and "Belegung Zora" in html


def test_belegung_shows_teacher_codes(eltern, conn_app, base_data):
    from datetime import date
    from schulausfall.plan_parser import PlanEntryData
    from schulausfall.views_plan import save_version
    conn_app.execute("insert into student(id,name,klasse_id) values (9,'Y',1)")
    conn_app.commit()
    save_version(conn_app, 1, date(2026, 12, 4), [PlanEntryData(3, 3, "BIO_BILI", "E104", "Ber", ""),
                                                  PlanEntryData(3, 3, "BIO", "F105", "Wil", ""),
                                                  PlanEntryData(0, 1, "M", "B203", "Saf", "")], "lanis")
    html = eltern.get("/belegung/9").get_data(as_text=True)
    assert "BIO_BILI <span class=\"muted\">(Ber)</span>" in html and "M <span class=\"muted\">(Saf)</span>" in html


def test_zelle_antippen_ohne_neue_version(eltern, ready):
    _import(eltern)
    vid = ready.execute("select id from plan_version").fetchone()[0]
    html = eltern.get(f"/plan/version/{vid}").get_data(as_text=True)
    assert f"/plan/version/{vid}/zelle?wt=0&amp;st=1" in html
    assert "Mathematik" in eltern.get(f"/plan/version/{vid}/zelle?wt=0&st=1").get_data(as_text=True)
    r = eltern.post(f"/plan/version/{vid}/zelle", data={"wt": "0", "st": "1", "fach": "musik"})
    assert r.headers["Location"].endswith(f"/plan/version/{vid}")
    rows = ready.execute("select kurs from plan_entry where plan_version_id=? and wochentag=0 and stunde=1", (vid,)).fetchall()
    assert [r[0] for r in rows] == ["Musik"]
    assert ready.execute("select quelle from plan_version").fetchone()[0] == "manuell"
    assert ready.execute("select count(*) from plan_version").fetchone()[0] == 1
    eltern.post(f"/plan/version/{vid}/zelle", data={"wt": "0", "st": "1", "kurs": "WPU Theater"})
    assert ready.execute("select count(*) from plan_entry where plan_version_id=? and wochentag=0 and stunde=1",
                         (vid,)).fetchone()[0] == 2
    eltern.post(f"/plan/version/{vid}/zelle", data={"wt": "0", "st": "1", "fach": ""})
    assert ready.execute("select count(*) from plan_entry where plan_version_id=? and wochentag=0 and stunde=1",
                         (vid,)).fetchone()[0] == 0
    assert eltern.post(f"/plan/version/{vid}/zelle", data={"wt": "5", "st": "1", "fach": "musik"}).status_code == 400
    assert eltern.post(f"/plan/version/{vid}/zelle", data={"wt": "0", "st": "1", "fach": "quatsch"}).status_code == 400
