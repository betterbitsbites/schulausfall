import json
from datetime import date
from pathlib import Path

import pytest

from schulausfall import crypto
from schulausfall.holidays import is_schulfrei
from schulausfall.schulkalender import klassifiziere, sync_schulkalender, termine
from schulausfall.status import day_lessons

RAW = (Path(__file__).parent / "fixtures" / "kalender.json").read_text(encoding="utf-8")


def client(raw=RAW):
    class Fake:
        def __init__(self, *a): pass
        def login(self): pass
        def get_kalender_json(self, start, end): return raw
        def logout(self): pass
    return Fake


@pytest.fixture
def k(conn, key_file):
    c = conn
    c.execute("insert into school(id,name,lanis_school_id) values (1,'S','1'),(2,'Andere','2')")
    c.execute("insert into klasse(id,school_id,name,tracking_start) values (1,1,'09a','2026-08-01'),(2,2,'05b','2026-08-01')")
    c.execute("insert into student(id,name,klasse_id,lanis_user,lanis_password_enc) values (1,'A',1,'u',?)",
              (crypto.encrypt("pw", key_file),))
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (1,1,'2026-08-01'),(2,2,'2026-08-01')")
    c.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (?,?,1,'M')",
                  [(v, d) for v in (1, 2) for d in range(5)])
    c.commit()
    return c, key_file


def test_klassifiziere():
    ts = {t.titel: t for t in termine(RAW)}
    assert klassifiziere(ts["beweglicher Ferientag der Stadt Musterstadt"]) == "schulfrei"
    assert klassifiziere(ts["Weihnachtsferien"]) == "schulfrei"
    assert klassifiziere(next(t for t in ts.values() if t.titel.startswith("Pädagogischer Tag"))) == "ausfall"
    assert klassifiziere(ts["Gesamtkonferenz"]) is None
    assert klassifiziere(next(t for t in ts.values() if t.titel.startswith("Zeugnisausgabe"))) is None
    assert klassifiziere(next(t for t in ts.values() if t.titel.startswith("Fachkonferenzen"))) is None


def test_ganztaegig_end_exklusiv_und_mehrtaegig():
    ts = {t.titel: t for t in termine(RAW)}
    b = ts["beweglicher Ferientag der Stadt Musterstadt (Rosenmontag)"]
    assert (b.von, b.bis) == (date(2027, 2, 8), date(2027, 2, 8))
    o = ts["Osterferien"]  # Termin mit Uhrzeit über zwei Wochen
    assert (o.von, o.bis) == (date(2027, 3, 20), date(2027, 4, 4))


def test_sync_creates_school_holidays_and_paed_tag(k):
    c, kf = k
    assert sync_schulkalender(c, 1, kf, client()) > 0
    assert is_schulfrei(c, "HE", date(2027, 2, 5), school_id=1) == "beweglicher Ferientag der Stadt Musterstadt"
    assert is_schulfrei(c, "HE", date(2027, 2, 5), school_id=2) is None   # nur diese Schule
    assert is_schulfrei(c, "HE", date(2027, 2, 5)) is None
    assert day_lessons(c, 1, date(2027, 2, 5)) == [] and len(day_lessons(c, 2, date(2027, 2, 5))) == 1
    ls = day_lessons(c, 1, date(2027, 1, 13))
    assert ls and {l.status for l in ls} == {"ausgefallen"} and ls[0].grund.startswith("Pädagogischer Tag")


def test_resync_replaces_lanis_keeps_manual(k):
    c, kf = k
    c.execute("""insert into manual_entry(scope,school_id,datum_von,datum_bis,art,grund)
                 values ('schule',1,'2027-03-01','2027-03-01','ausfall','Konferenz')""")
    c.execute("insert into holiday(bundesland,school_id,datum_von,datum_bis,name,quelle) values ('HE',1,'2027-03-02','2027-03-02','eigener','manuell')")
    c.commit()
    sync_schulkalender(c, 1, kf, client())
    n1 = c.execute("select count(*) from holiday where quelle='lanis'").fetchone()[0]
    weniger = json.dumps([e for e in json.loads(RAW) if "Rosenmontag" not in e["title"]])
    sync_schulkalender(c, 1, kf, client(weniger))
    assert c.execute("select count(*) from holiday where quelle='lanis'").fetchone()[0] == n1 - 1
    assert c.execute("select count(*) from manual_entry where quelle='lanis'").fetchone()[0] == 1
    assert c.execute("select count(*) from manual_entry where grund='Konferenz'").fetchone()[0] == 1
    assert c.execute("select count(*) from holiday where quelle='manuell'").fetchone()[0] == 1


def test_bad_json_keeps_existing(k):
    c, kf = k
    sync_schulkalender(c, 1, kf, client())
    n = c.execute("select count(*) from holiday").fetchone()[0]
    assert sync_schulkalender(c, 1, kf, client("<html>Fehler</html>")) == 0
    assert c.execute("select count(*) from holiday").fetchone()[0] == n


def test_no_credentials(k):
    c, kf = k
    assert sync_schulkalender(c, 2, kf, client()) == 0


def test_job_window():
    from datetime import datetime
    from schulausfall.fetcher import due_jobs
    assert "kalender" in due_jobs(datetime(2026, 12, 14, 5, 10)) and "kalender" not in due_jobs(datetime(2026, 12, 14, 5, 15))




def _t(titel, ganz=True):
    from schulausfall.schulkalender import Termin
    return Termin(titel, date(2027, 2, 5), date(2027, 2, 5), ganz)


@pytest.mark.parametrize("titel", ["Letzter Schultag vor den Ferien", "Erster Schultag nach den Ferien", "Ferienbetreuung",
                                   "Ferienspiele", "Feiertagsgottesdienst", "unterrichtsfrei ab der 4. Stunde",
                                   "Zeugnisausgabe (anschließend unterrichtsfrei)", "Pädagogische Konferenz"])
def test_no_false_positives(titel):
    assert klassifiziere(_t(titel)) is None


@pytest.mark.parametrize("titel", ["Sommerferien 2027", "Winterferien", "beweglicher Ferientag", "Beweglicher Ferientag (Rosenmontag)",
                                   "unterrichtsfreier Tag", "Schulfrei"])
def test_true_positives(titel):
    assert klassifiziere(_t(titel)) == "schulfrei"


def test_empty_list_keeps_existing(k):
    c, kf = k
    sync_schulkalender(c, 1, kf, client())
    n = c.execute("select count(*) from holiday").fetchone()[0]
    assert sync_schulkalender(c, 1, kf, client("[]")) == 0
    assert sync_schulkalender(c, 1, kf, client('{"error": 1}')) == 0
    assert c.execute("select count(*) from holiday").fetchone()[0] == n


def test_previous_year_kept_at_year_change(k):
    c, kf = k
    sync_schulkalender(c, 1, kf, client(), heute=date(2026, 12, 10))
    n = c.execute("select count(*) from holiday where quelle='lanis' and datum_von>='2027-02-01'").fetchone()[0]
    neu = json.dumps([{"title": "Herbstferien", "allDay": "True", "start": "2027-10-04", "end": "2027-10-16"}])
    sync_schulkalender(c, 1, kf, client(neu), heute=date(2027, 8, 15))
    assert n > 0
    assert c.execute("select count(*) from holiday where quelle='lanis' and datum_von>='2027-02-01' and datum_von<'2027-08-01'").fetchone()[0] == n
    assert c.execute("select count(*) from manual_entry where quelle='lanis' and datum_von='2027-01-13'").fetchone()[0] == 1


