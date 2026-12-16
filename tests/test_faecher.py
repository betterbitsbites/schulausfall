import pytest

from schulausfall.faecher import FAECHER, norm_kurs, vorschlag


@pytest.mark.parametrize("kurs,exp", [
    ("091D01", ("deutsch", False)), ("M", ("mathematik", False)), ("E", ("englisch", False)),
    ("BIO_BILI", ("biologie", True)), ("BIO", ("biologie", False)), ("G bili", ("geschichte", True)),
    ("POWI_ BILI", ("powi", True)), ("091RKAacd02", ("religion_kath", False)),
    ("091REVacd02", ("religion_ev", False)), ("091ETHIad02", ("ethik", False)),
    ("WPU Latein", ("latein", False)), ("WPU Chinesisch", ("chinesisch", False)),
    ("WU Cajón", ("wahlunterricht", False)), ("WU INformatik 01", ("informatik", False)),
    ("101WPUTheater01", ("darstellendes_spiel", False)), ("091PH05", ("physik", False)),
    ("CH", ("chemie", False)), ("SPA", ("spanisch", False)), ("SPO", ("sport", False)),
    ("KU", ("kunst", False)), ("XYZ", ("sonstiges", False)),
])
def test_vorschlag(kurs, exp):
    assert vorschlag(kurs) == exp
    assert exp[0] in FAECHER


def test_norm_kurs():
    assert norm_kurs("POWI_ BILI") == norm_kurs("powi_bili") == "powibili"


def test_geo_is_erdkunde():
    from schulausfall.faecher import FAECHER, vorschlag
    assert vorschlag("GEO")[0] == "erdkunde" and vorschlag("091GEO02")[0] == "erdkunde"
    assert vorschlag("G")[0] == "geschichte" and vorschlag("G bili") == ("geschichte", True)
    assert "Geographie" in FAECHER["erdkunde"]


def test_migration_fixes_geo_alias(tmp_path):
    from schulausfall import db
    conn = db.connect(tmp_path / "g.db")
    db.migrate(conn, upto=4)
    conn.execute("insert into school(id,name,lanis_school_id) values (1,'S','1')")
    conn.execute("insert into course_alias values (1,'geo','sonstiges',0)")
    conn.commit()
    db.migrate(conn)
    assert conn.execute("select fach_key from course_alias where kurs_norm='geo'").fetchone()[0] == "erdkunde"


def test_uebersicht_zaehlt_stunden_nicht_ereignisse(eltern, conn_app, monkeypatch):
    """Doppelstunde: 2 von 4 Stunden ausgefallen, nicht „1× ausgefallen“; morgen zählt noch nicht."""
    from datetime import date
    import schulausfall.views_faecher as vf
    c = conn_app
    c.execute("insert into school(id,name,lanis_school_id) values (1,'S','1')")
    c.execute("insert into klasse(id,school_id,name,tracking_start) values (1,1,'09a','2026-12-01')")
    c.execute("insert into student(id,name,klasse_id) values (1,'K',1)")
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab,quelle) values (1,1,'2026-12-01','manuell')")
    c.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,?,?,'E')", [(0, 1), (0, 2), (1, 1), (1, 2)])
    c.execute("insert into enrollment(student_id,plan_version_id,kurs) values (1,1,'E')")
    c.execute("""insert into manual_entry(scope,klasse_id,datum_von,datum_bis,stunde_von,stunde_bis,art,grund)
                 values ('klasse',1,'2026-12-14','2026-12-14',1,2,'ausfall','x'),
                        ('klasse',1,'2026-12-15','2026-12-15',1,2,'ausfall','x')""")
    c.commit()

    class D(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 14)
    monkeypatch.setattr(vf, "date", D)
    html = eltern.get("/faecher-uebersicht/s1").get_data(as_text=True)
    assert "2 von 8 Stunden ausgefallen" in html  # 01., 07., 08., 14.12. je Doppelstunde
