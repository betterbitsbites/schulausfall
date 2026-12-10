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
