from datetime import date

import pytest

from schulausfall.status import day_lessons, final_vp, lessons_range, plan_version_for

DO, FR, MI = date(2026, 12, 10), date(2026, 12, 11), date(2026, 12, 9)
_fid = [0]


@pytest.fixture
def c(conn):
    conn.execute("insert into school(id,name,lanis_school_id) values (1,'S','1')")
    conn.execute("insert into klasse(id,school_id,name,tracking_start) values (1,1,'09a','2026-12-01')")
    conn.execute("insert into student(id,name,klasse_id,lanis_user) values (1,'A',1,'a')")
    conn.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (1,1,'2026-12-04')")
    entries = [(3, 3, "BIO_BILI"), (3, 4, "BIO_BILI"), (3, 3, "BIO"), (3, 4, "BIO"), (2, 5, "POWI_ BILI"), (4, 1, "CH")]
    conn.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,?,?,?)", entries)
    conn.executemany("insert into enrollment(student_id,plan_version_id,kurs) values (1,1,?)",
                     [("BIO_BILI",), ("POWI_ BILI",), ("CH",)])
    conn.commit()
    return conn


def vp(conn, day, relative, rows=(), at="2026-12-10T07:00:00", same_as=None):
    fid = conn.execute("insert into vp_fetch(klasse_id,fetched_at,ok,same_as_fetch_id) values (1,?,1,?)",
                       (at, same_as)).lastrowid
    if same_as:
        conn.commit()
        return fid
    did = conn.execute("insert into vp_day(fetch_id,day,relative) values (?,?,?)",
                       (fid, day.isoformat(), relative)).lastrowid
    for von, bis, fach, art in rows:
        conn.execute("""insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach)
                        values (?,?,?,'09a,09b',?,?)""", (did, von, bis, art, fach))
    conn.commit()
    return fid


def entry(conn, scope, art, grund, von, bis=None, sv=None, sb=None):
    ids = {"schule": ("school_id", 1), "klasse": ("klasse_id", 1), "schueler": ("student_id", 1)}[scope]
    conn.execute(f"""insert into manual_entry(scope,{ids[0]},datum_von,datum_bis,stunde_von,stunde_bis,art,grund)
                     values (?,?,?,?,?,?,?,?)""",
                 (scope, ids[1], von.isoformat(), (bis or von).isoformat(), sv, sb, art, grund))
    conn.commit()


def st(lessons):
    return {(l.stunde, l.kurs): l.status for l in lessons}


def test_vp_ausfall_doppelstunde(c):
    vp(c, DO, "heute", [(3, 4, "BIO_BILI", "Eigenverantwortliches Arbeiten")])
    ls = day_lessons(c, 1, DO, student_id=1)
    assert st(ls) == {(3, "BIO_BILI"): "ausgefallen", (4, "BIO_BILI"): "ausgefallen"}
    assert ls[0].grund == "Eigenverantwortliches Arbeiten" and ls[0].quelle == "vp"
    assert ls[0].fach_key == "biologie"


def test_vertretung_status(c):
    vp(c, DO, "heute", [(3, 4, "BIO_BILI", "Vertretung"), (5, 5, "POWI_ BILI", "Betreuung")])
    ls = day_lessons(c, 1, DO, 1)
    assert set(st(ls).values()) == {"vertretung"}
    assert ls[0].grund == "Vertretung" and ls[0].quelle == "vp"
    c.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,3,5,'POWI_ BILI')")
    c.commit()
    assert st(day_lessons(c, 1, DO, 1))[(5, "POWI_ BILI")] == "ausgefallen"


def test_unknown_art_counts_as_ausfall_and_is_flagged(c):
    vp(c, DO, "heute", [(3, 3, "BIO_BILI", "Sonderaktion")])
    l = [x for x in day_lessons(c, 1, DO, 1) if x.stunde == 3][0]
    assert l.status == "ausgefallen" and l.art_ungeprueft
    assert tuple(c.execute("select kategorie, geprueft from art_mapping where art='Sonderaktion'").fetchone()) == ("ausfall", 0)


def test_kurs_schreibweise(c):
    vp(c, MI, "heute", [(5, 5, "POWI_BILI", "Entfall")])
    assert st(day_lessons(c, 1, MI, 1)) == {(5, "POWI_ BILI"): "ausgefallen"}


def test_not_enrolled_course_absent_for_student_present_for_class(c):
    vp(c, DO, "heute", [(3, 4, "BIO", "Entfall")])
    assert all(l.kurs != "BIO" for l in day_lessons(c, 1, DO, 1))
    klasse = st(day_lessons(c, 1, DO))
    assert klasse[(3, "BIO")] == "ausgefallen" and klasse[(3, "BIO_BILI")] == "stattgefunden"


def test_no_fetch_is_unbekannt(c):
    assert set(st(day_lessons(c, 1, DO, 1)).values()) == {"unbekannt"}


def test_only_morgen_fetch_is_vorab(c):
    vp(c, FR, "morgen", [(1, 1, "CH", "Entfall")])
    l = day_lessons(c, 1, FR, 1)[0]
    assert l.status == "ausgefallen" and l.vorab


def test_heute_beats_morgen(c):
    vp(c, FR, "morgen", [(1, 1, "CH", "Entfall")], at="2026-12-10T20:00:00")
    vp(c, FR, "heute", [], at="2026-12-11T07:00:00")
    l = day_lessons(c, 1, FR, 1)[0]
    assert l.status == "stattgefunden" and not l.vorab


def test_same_as_fetch_resolved(c):
    f1 = vp(c, DO, "heute", [(3, 4, "BIO_BILI", "Entfall")], at="2026-12-10T07:00:00")
    vp(c, DO, "heute", at="2026-12-10T07:05:00", same_as=f1)
    rows, rel = final_vp(c, 1, DO)
    assert rel == "heute" and len(rows) == 1


def test_krank_whole_day_is_gefehlt(c):
    vp(c, DO, "heute", [])
    entry(c, "schueler", "fehlt", "Krank", DO)
    ls = day_lessons(c, 1, DO, 1)
    assert set(st(ls).values()) == {"gefehlt"} and ls[0].grund == "Krank"


def test_vp_ausfall_wins_over_krank(c):
    vp(c, DO, "heute", [(3, 3, "BIO_BILI", "Entfall")])
    entry(c, "schueler", "fehlt", "Krank", DO)
    assert st(day_lessons(c, 1, DO, 1)) == {(3, "BIO_BILI"): "ausgefallen", (4, "BIO_BILI"): "gefehlt"}


def test_paedagogischer_tag_scope_schule(c):
    entry(c, "schule", "ausfall", "Pädagogischer Tag", DO)
    for sid in (1, None):
        ls = day_lessons(c, 1, DO, sid)
        assert set(st(ls).values()) == {"ausgefallen"} and ls[0].grund == "Pädagogischer Tag"
        assert ls[0].quelle == "manuell"


def test_klassenausflug_scope_klasse_stundenbereich(c):
    vp(c, DO, "heute", [])
    entry(c, "klasse", "ausfall", "Klassenausflug", DO, sv=4, sb=9)
    assert st(day_lessons(c, 1, DO, 1)) == {(3, "BIO_BILI"): "stattgefunden", (4, "BIO_BILI"): "ausgefallen"}


def test_schueler_entry_not_in_class_view(c):
    vp(c, DO, "heute", [])
    entry(c, "schueler", "fehlt", "Krank", DO)
    assert "gefehlt" not in st(day_lessons(c, 1, DO)).values()


def test_plan_version_switch(c):
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (2,1,'2026-12-11')")
    c.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (2,4,2,'M')")
    c.commit()
    assert plan_version_for(c, 1, DO)["id"] == 1 and plan_version_for(c, 1, FR)["id"] == 2
    assert [l.kurs for l in day_lessons(c, 1, FR)] == ["M"]
    assert [l.kurs for l in day_lessons(c, 1, date(2026, 12, 4))] == ["CH"]


def test_weekend_empty(c):
    assert day_lessons(c, 1, date(2026, 12, 12), 1) == []


def test_before_tracking_start_empty(c):
    assert day_lessons(c, 1, date(2026, 11, 27)) == []


def test_tracking_start_null_uses_first_fetch(c):
    c.execute("update klasse set tracking_start=null")
    vp(c, DO, "heute", [], at="2026-12-10T07:00:00")
    assert day_lessons(c, 1, MI, 1) == [] and day_lessons(c, 1, DO, 1)


def test_lessons_range(c):
    entry(c, "schule", "ausfall", "Pädagogischer Tag", MI, DO)
    ls = lessons_range(c, 1, MI, FR, 1)
    assert [l.datum for l in ls].count(DO) == 2 and {l.datum for l in ls} == {MI, DO, FR}


def test_ausfall_row_wins_over_vertretung_row(c):
    vp(c, DO, "heute", [(3, 3, "BIO_BILI", "Vertretung"), (3, 3, "BIO_BILI", "Entfall")])
    assert st(day_lessons(c, 1, DO, 1))[(3, "BIO_BILI")] == "ausgefallen"


def _lanis(c, datum, von, bis, anw, kurs="BIO_BILI"):
    c.execute("insert or ignore into lanis_kurs(id,student_id,lanis_id,name,lehrkraft,kurs) values (1,1,9,'Bio','X',?)", (kurs,))
    c.execute("insert into lanis_eintrag(lanis_kurs_id,datum,stunde_von,stunde_bis,thema,anwesenheit) values (1,?,?,?,'t',?)",
              (datum.isoformat(), von, bis, anw))
    c.commit()


def test_lanis_absence_marks_gefehlt(c):
    vp(c, DO, "heute", [])
    _lanis(c, DO, 3, 4, "entschuldigt")
    ls = day_lessons(c, 1, DO, 1)
    assert st(ls)[(3, "BIO_BILI")] == "gefehlt" and st(ls)[(4, "BIO_BILI")] == "gefehlt"
    bio = next(l for l in ls if l.kurs == "BIO_BILI")
    assert (bio.grund, bio.quelle) == ("entschuldigt", "lanis")


def test_lanis_present_or_unknown_text_ignored(c):
    vp(c, DO, "heute", [])
    _lanis(c, DO, 3, 4, "anwesend")
    assert st(day_lessons(c, 1, DO, 1))[(3, "BIO_BILI")] == "stattgefunden"


def test_manual_and_vp_win_over_lanis(c):
    vp(c, DO, "heute", [(3, 3, "BIO_BILI", "Entfall")])
    _lanis(c, DO, 3, 4, "entschuldigt")
    entry(c, "schueler", "fehlt", "Krank", DO, sv=4, sb=4)
    ls = {(l.stunde, l.kurs): l for l in day_lessons(c, 1, DO, 1)}
    assert ls[(3, "BIO_BILI")].status == "ausgefallen"
    assert (ls[(4, "BIO_BILI")].status, ls[(4, "BIO_BILI")].quelle) == ("gefehlt", "manuell")


def test_class_view_ignores_lanis_absence(c):
    vp(c, DO, "heute", [])
    _lanis(c, DO, 3, 4, "entschuldigt")
    assert "gefehlt" not in set(st(day_lessons(c, 1, DO)).values())


def _vp_teacher(c, art, vertreter, lehrer):
    fid = vp(c, DO, "heute", [])
    did = c.execute("select id from vp_day where fetch_id=?", (fid,)).fetchone()[0]
    c.execute("""insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach,vertretung,lehrkraft)
                 values (?,3,4,'09a',?,'BIO_BILI',?,?)""", (did, art, vertreter, lehrer))
    c.commit()


def test_raumaenderung_same_teacher_findet_statt(c):
    _vp_teacher(c, "Raumänderung", "T01", "T01")
    assert st(day_lessons(c, 1, DO, 1))[(3, "BIO_BILI")] == "stattgefunden"


def test_raumaenderung_other_teacher_is_vertretung(c):
    _vp_teacher(c, "Raumänderung", "T02", "T01")
    ls = {(l.stunde, l.kurs): l for l in day_lessons(c, 1, DO, 1)}
    assert (ls[(3, "BIO_BILI")].status, ls[(3, "BIO_BILI")].grund) == ("vertretung", "Raumänderung (Vertreter T02)")


def test_raumaenderung_without_teacher_info_findet_statt(c):
    _vp_teacher(c, "Raumänderung", "", "")
    assert st(day_lessons(c, 1, DO, 1))[(3, "BIO_BILI")] == "stattgefunden"


def test_vp_kurzname_passt_ueber_fach(c):
    # VP schreibt "E", der Stundenplan "071E04": gleiches Fach in derselben Stunde -> zuordnen
    c.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,3,5,'071E04')")
    c.execute("insert into enrollment(student_id,plan_version_id,kurs) values (1,1,'071E04')")
    c.commit()
    vp(c, DO, "heute", [(5, 5, "E", "Entfall")])
    assert st(day_lessons(c, 1, DO, student_id=1))[(5, "071E04")] == "ausgefallen"
    from schulausfall.status import unmatched_rows
    assert unmatched_rows(c, 1, DO, DO) == []


def test_vp_kurzname_mehrdeutig_nicht_zuordnen(c):
    # zwei Ethik-Gruppen in derselben Stunde: "ETHI" ist nicht eindeutig
    c.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,3,6,?)",
                  [("071ETHId/f03",), ("071ETHId/g02",)])
    c.execute("insert into enrollment(student_id,plan_version_id,kurs) values (1,1,'071ETHId/f03')")
    c.commit()
    vp(c, DO, "heute", [(6, 6, "ETHI", "Entfall")])
    assert st(day_lessons(c, 1, DO, student_id=1))[(6, "071ETHId/f03")] == "stattgefunden"
