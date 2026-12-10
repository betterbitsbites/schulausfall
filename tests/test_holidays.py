from datetime import date

import pytest
import responses

from conftest import _login, _user
from schulausfall import holidays
from schulausfall.status import day_lessons

API = "https://openholidaysapi.org"


def _mock(school=None, public=None):
    responses.add(responses.GET, f"{API}/SchoolHolidays", json=school or [
        {"startDate": "2026-12-23", "endDate": "2027-01-12", "name": [{"language": "DE", "text": "Weihnachtsferien"}]}])
    responses.add(responses.GET, f"{API}/PublicHolidays", json=public or [
        {"startDate": "2027-05-27", "endDate": "2027-05-27", "nationwide": False,
         "subdivisions": [{"code": "DE-HE"}, {"code": "DE-BY"}], "name": [{"language": "DE", "text": "Fronleichnam"}]},
        {"startDate": "2027-08-15", "endDate": "2027-08-15", "nationwide": False,
         "subdivisions": [{"code": "DE-BY"}], "name": [{"language": "DE", "text": "Mariä Himmelfahrt"}]},
        {"startDate": "2026-10-03", "endDate": "2026-10-03", "nationwide": True,
         "name": [{"language": "DE", "text": "Tag der Deutschen Einheit"}]}])


@responses.activate
def test_fetch_filters_subdivision():
    _mock()
    got = holidays.fetch_holidays("HE", date(2026, 8, 1), date(2027, 7, 31))
    names = {n for _, _, n in got}
    assert names == {"Weihnachtsferien", "Fronleichnam", "Tag der Deutschen Einheit"}
    assert (date(2026, 12, 23), date(2027, 1, 12), "Weihnachtsferien") in got
    assert "subdivisionCode=DE-HE" in responses.calls[0].request.url


@responses.activate
def test_fetch_error_returns_empty():
    responses.add(responses.GET, f"{API}/SchoolHolidays", status=500)
    assert holidays.fetch_holidays("HE", date(2026, 8, 1), date(2027, 7, 31)) == []


@responses.activate
def test_sync_replaces_api_keeps_manual(conn):
    conn.execute("""insert into holiday(bundesland,datum_von,datum_bis,name,quelle) values
                    ('HE','2026-12-01','2026-12-01','alt','api'),('HE','2027-02-15','2027-02-15','Fasching','manuell')""")
    conn.commit()
    _mock()
    holidays.sync_holidays(conn, "HE", date(2026, 8, 1))
    names = {r[0] for r in conn.execute("select name from holiday")}
    assert "alt" not in names and {"Fasching", "Weihnachtsferien", "Fronleichnam"} <= names
    assert holidays.is_schulfrei(conn, "HE", date(2027, 1, 5)) == "Weihnachtsferien"
    assert holidays.is_schulfrei(conn, "HE", date(2027, 2, 15)) == "Fasching"
    assert holidays.is_schulfrei(conn, "HE", date(2027, 1, 13)) is None
    assert holidays.is_schulfrei(conn, "BY", date(2027, 1, 5)) is None


@responses.activate
def test_sync_failure_keeps_existing(conn):
    conn.execute("insert into holiday(bundesland,datum_von,datum_bis,name,quelle) values ('HE','2026-12-23','2027-01-12','W','api')")
    conn.commit()
    responses.add(responses.GET, f"{API}/SchoolHolidays", status=500)
    holidays.sync_holidays(conn, "HE", date(2026, 8, 1))
    assert conn.execute("select count(*) from holiday").fetchone()[0] == 1


def test_holiday_day_has_no_lessons_even_with_vp(conn):
    conn.execute("insert into school(id,name,lanis_school_id) values (1,'S','1')")
    conn.execute("insert into klasse(id,school_id,name,tracking_start) values (1,1,'09a','2026-12-01')")
    conn.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (1,1,'2026-12-01')")
    conn.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,2,1,'M')")
    conn.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok) values (1,1,'2026-12-23T07:00',1)")
    conn.execute("insert into vp_day(id,fetch_id,day,relative) values (1,1,'2026-12-23','heute')")
    conn.execute("insert into holiday(bundesland,datum_von,datum_bis,name,quelle) values ('HE','2026-12-23','2027-01-12','W','api')")
    conn.commit()
    assert day_lessons(conn, 1, date(2026, 12, 23)) == []
    assert len(day_lessons(conn, 1, date(2026, 12, 16))) == 1


def test_ferien_page_manual_entry(eltern, conn_app, base_data):
    r = eltern.post("/ferien", data={"datum_von": "2027-02-15", "datum_bis": "2027-02-16", "name": "Fasching"})
    assert r.status_code == 302
    row = conn_app.execute("select * from holiday").fetchone()
    assert (row["bundesland"], row["quelle"], row["name"]) == ("HE", "manuell", "Fasching")
    assert "Fasching" in eltern.get("/ferien").get_data(as_text=True)
    assert eltern.post("/ferien", data={"datum_von": "2027-02-16", "datum_bis": "2027-02-15", "name": "x"}).status_code == 400
    eltern.post(f"/ferien/{row['id']}/loeschen")
    assert conn_app.execute("select count(*) from holiday").fetchone()[0] == 0


def test_ferien_api_entry_not_deletable(eltern, conn_app, base_data):
    conn_app.execute("insert into holiday(id,bundesland,datum_von,datum_bis,name,quelle) values (5,'HE','2026-12-23','2027-01-12','W','api')")
    conn_app.commit()
    eltern.post("/ferien/5/loeschen")
    assert conn_app.execute("select count(*) from holiday").fetchone()[0] == 1


def test_due_jobs():
    from datetime import datetime
    from schulausfall.fetcher import due_jobs
    assert "ferien" in due_jobs(datetime(2026, 12, 14, 5, 0))
    assert "ferien" not in due_jobs(datetime(2026, 12, 14, 5, 5))
