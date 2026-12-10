import logging
from pathlib import Path

import pytest

from schulausfall import crypto
from schulausfall.fetcher import run_all, run_fetch
from schulausfall.lanis import LanisLoginError

PW = "SuperGeheim1"
VP = (Path(__file__).parent / "fixtures" / "vp_2026-12-10.html").read_text(encoding="utf-8")


def make_client(html=VP, login_exc=None, get_exc=None):
    class Fake:
        def __init__(self, school_id, user, password):
            assert password == PW
        def login(self):
            if login_exc: raise login_exc
        def get_vertretungsplan_html(self):
            if get_exc: raise get_exc
            return html
        def logout(self): pass
    return Fake


@pytest.fixture
def setup(conn, key_file):
    conn.execute("insert into school(id,name,lanis_school_id) values (1,'S','4387')")
    conn.execute("insert into klasse(id,school_id,name) values (1,1,'09a')")
    conn.execute("insert into student(name,klasse_id,lanis_user,lanis_password_enc) values (?,?,?,?)",
                 ("A", 1, "a.b", crypto.encrypt(PW, key_file)))
    conn.commit()
    return conn, key_file


def _fetch(conn, fid):
    return conn.execute("select * from vp_fetch where id=?", (fid,)).fetchone()


def test_fetch_success_stores_days_and_rows(setup):
    conn, kf = setup
    fid = run_fetch(conn, 1, kf, client_factory=make_client())
    assert _fetch(conn, fid)["ok"] == 1
    days = conn.execute("select * from vp_day where fetch_id=? order by day", (fid,)).fetchall()
    assert [(d["day"], d["relative"]) for d in days] == [("2026-12-10", "heute"), ("2026-12-11", "morgen")]
    assert days[0]["last_updated"] == "2026-12-10T07:57:48"
    rows = conn.execute("select * from vp_row where vp_day_id=? order by stunde_von", (days[0]["id"],)).fetchall()
    assert len(rows) == 4 and rows[0]["klassen"] == "09a,09b,09e" and rows[1]["fach"] == "BIO_BILI"


def test_fetch_login_error_recorded(setup):
    conn, kf = setup
    fid = run_fetch(conn, 1, kf, client_factory=make_client(login_exc=LanisLoginError("Login fehlgeschlagen")))
    row = _fetch(conn, fid)
    assert row["ok"] == 0 and "Login" in row["error"]


def test_password_never_in_error_or_log(setup, caplog):
    conn, kf = setup
    caplog.set_level(logging.DEBUG)
    fid = run_fetch(conn, 1, kf, client_factory=make_client(get_exc=RuntimeError(f"boom {PW}")))
    err = _fetch(conn, fid)["error"]
    assert PW not in err and "***" in err and PW not in caplog.text


def test_parse_error_keeps_raw_html(setup):
    conn, kf = setup
    fid = run_fetch(conn, 1, kf, client_factory=make_client(html="<html>Wartung</html>"))
    row = _fetch(conn, fid)
    assert row["ok"] == 0 and "Wartung" in row["raw_html"]


def test_klasse_without_credentials_recorded_as_error(conn, key_file):
    conn.execute("insert into school(id,name,lanis_school_id) values (1,'S','4387')")
    conn.execute("insert into klasse(id,school_id,name) values (1,1,'09a')")
    fid = run_fetch(conn, 1, key_file, client_factory=make_client())
    assert _fetch(conn, fid)["ok"] == 0


def test_run_all_one_fetch_per_klasse(setup):
    conn, kf = setup
    conn.execute("insert into student(name,klasse_id,lanis_user,lanis_password_enc) values (?,?,?,?)",
                 ("B", 1, "c.d", crypto.encrypt(PW, kf)))
    conn.commit()
    assert len(run_all(conn, kf, client_factory=make_client())) == 1


def test_scheduler_runs_every_five_minutes(app):
    from schulausfall.fetcher import start_scheduler
    sched = start_scheduler(app)
    try:
        jobs = sched.get_jobs()
        assert len(jobs) == 1 and "minute='*/5'" in str(jobs[0].trigger)
    finally:
        sched.shutdown(wait=False)


def test_fetch_now_cli(app, monkeypatch):
    import schulausfall.cli as cli
    monkeypatch.setattr(cli, "run_all", lambda conn, kf: [1, 2])
    res = app.test_cli_runner().invoke(args=["fetch-now"])
    assert res.exit_code == 0 and "2 Abruf" in res.output


def test_unchanged_content_is_not_stored_twice(setup):
    conn, kf = setup
    f1 = run_fetch(conn, 1, kf, client_factory=make_client())
    f2 = run_fetch(conn, 1, kf, client_factory=make_client())
    row = _fetch(conn, f2)
    assert row["ok"] == 1 and row["same_as_fetch_id"] == f1 and row["raw_html"] is None
    assert conn.execute("select count(*) from vp_day").fetchone()[0] == 2


def test_changed_content_is_stored(setup):
    conn, kf = setup
    run_fetch(conn, 1, kf, client_factory=make_client())
    f2 = run_fetch(conn, 1, kf, client_factory=make_client(html=VP.replace("BIO_BILI", "CH")))
    assert _fetch(conn, f2)["same_as_fetch_id"] is None
    assert conn.execute("select count(*) from vp_day").fetchone()[0] == 4
