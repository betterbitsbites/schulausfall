from datetime import date, datetime
from pathlib import Path

import pytest

from schulausfall import crypto
from schulausfall.plan_parser import PlanEntryData
from schulausfall.views_plan import import_klassenplan, save_version

HTML = (Path(__file__).parent / "fixtures" / "klassenplan_09a.html").read_text(encoding="utf-8")


def raum_aendern(html):
    i = html.index('id="all"')
    return html[:i] + html[i:].replace("B203", "X999", 2)  # title + Text der ersten Stunde


def client(html=HTML):
    class Fake:
        calls = 0
        def __init__(self, *a): pass
        def login(self): pass
        def get_klassenplan_html(self, klasse):
            Fake.calls += 1
            return html
        def logout(self): pass
    return Fake


@pytest.fixture
def k(conn, key_file):
    conn.execute("insert into school(id,name,lanis_school_id) values (1,'S','1')")
    conn.execute("insert into klasse(id,school_id,name) values (1,1,'09a')")
    conn.execute("insert into student(id,name,klasse_id,lanis_user,lanis_password_enc) values (1,'A',1,'u',?)",
                 (crypto.encrypt("pw", key_file),))
    conn.commit()
    return conn, key_file


def test_first_import_creates_version_and_times(k):
    conn, kf = k
    vid = import_klassenplan(conn, 1, kf, client())
    v = conn.execute("select * from plan_version where id=?", (vid,)).fetchone()
    assert (v["gueltig_ab"], v["quelle"]) == ("2026-12-04", "lanis")
    assert conn.execute("select count(*) from plan_entry where plan_version_id=?", (vid,)).fetchone()[0] == 64
    assert conn.execute("select count(*) from period_time where school_id=1").fetchone()[0] > 0


def test_unchanged_plan_no_new_version(k):
    conn, kf = k
    import_klassenplan(conn, 1, kf, client())
    created = conn.execute("select created_at from plan_version").fetchone()[0]
    assert import_klassenplan(conn, 1, kf, client()) is None
    assert conn.execute("select count(*), max(created_at) from plan_version").fetchone()[:] == (1, created)


def test_changed_plan_same_date_replaces_keeps_enrollment(k):
    conn, kf = k
    vid = import_klassenplan(conn, 1, kf, client())
    conn.execute("insert into enrollment values (1,?,'SPA')", (vid,))
    conn.commit()
    changed = raum_aendern(HTML)
    assert import_klassenplan(conn, 1, kf, client(changed)) == vid
    assert conn.execute("select count(*) from plan_version").fetchone()[0] == 1
    assert conn.execute("select count(*) from plan_entry where raum='X999'").fetchone()[0] == 2  # Doppelstunde
    assert conn.execute("select kurs from enrollment").fetchall()[0][0] == "SPA"


def test_new_date_creates_version(k):
    conn, kf = k
    import_klassenplan(conn, 1, kf, client())
    neu = raum_aendern(HTML.replace("04.12.2026", "11.01.2027"))
    vid = import_klassenplan(conn, 1, kf, client(neu))
    assert conn.execute("select gueltig_ab from plan_version where id=?", (vid,)).fetchone()[0] == "2027-01-11"
    assert conn.execute("select count(*) from plan_version").fetchone()[0] == 2


def test_manual_version_not_overwritten(k):
    conn, kf = k
    save_version(conn, 1, date(2026, 12, 4), [PlanEntryData(0, 1, "SPA", "B203", "", "")], "manuell")
    assert import_klassenplan(conn, 1, kf, client()) is None
    assert conn.execute("select count(*) from plan_entry").fetchone()[0] == 1


def test_edit_marks_version_manual(eltern, conn_app, base_data):
    vid = save_version(conn_app, 1, date(2026, 12, 4), [PlanEntryData(0, 1, "SPA", "B203", "", "")], "lanis")
    eltern.post(f"/plan/version/{vid}", data={"aktion": "hinzufuegen", "wochentag": "1", "stunde": "2", "kurs": "M"})
    assert conn_app.execute("select quelle from plan_version where id=?", (vid,)).fetchone()[0] == "manuell"


def test_no_credentials_returns_none(conn, key_file):
    conn.execute("insert into school(id,name,lanis_school_id) values (1,'S','1')")
    conn.execute("insert into klasse(id,school_id,name) values (1,1,'09a')")
    conn.commit()
    assert import_klassenplan(conn, 1, key_file, client()) is None


def test_job_windows():
    from schulausfall.fetcher import due_jobs
    due = lambda h, m, d=10: "plan" in due_jobs(datetime(2026, 12, d, h, m))
    assert due(6, 0) and due(7, 0) and due(8, 0) and due(13, 0)
    assert not due(6, 5) and not due(9, 0) and not due(12, 0) and not due(7, 0, d=12)


def test_teacher_change_updates_version(k):
    conn, kf = k
    import_klassenplan(conn, 1, kf, client())
    alt = conn.execute("select lehrkraft from plan_entry where kurs='SPA' limit 1").fetchone()[0]
    i = HTML.index('id="all"')
    neu = HTML[:i] + HTML[i:].replace(alt, "TNEU")
    assert import_klassenplan(conn, 1, kf, client(neu)) is not None
    assert conn.execute("select count(*) from plan_entry where lehrkraft='TNEU'").fetchone()[0] > 0


def test_manual_latest_not_replaced_when_lanis_has_no_date(k):
    conn, kf = k
    save_version(conn, 1, date(2026, 12, 1), [PlanEntryData(0, 1, "SPA", "B203", "", "")], "manuell")
    ohne_datum = HTML.replace("04.12.2026", "")
    assert import_klassenplan(conn, 1, kf, client(ohne_datum)) is None
    assert conn.execute("select count(*) from plan_version").fetchone()[0] == 1
