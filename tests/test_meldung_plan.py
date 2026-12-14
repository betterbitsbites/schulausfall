from datetime import date

import pytest

from schulausfall import meldung_plan

MI, DO, FR, SA = date(2026, 12, 9), date(2026, 12, 10), date(2026, 12, 11), date(2026, 12, 12)


@pytest.fixture
def c(conn):
    conn.execute("insert into school(id,name,lanis_school_id,schulform,kreis) values (1,'Musterschule','9999','Gymnasium','06999')")
    conn.execute("insert into klasse(id,school_id,name,tracking_start) values (1,1,'09a','2026-12-01')")
    conn.execute("insert into student(id,name,klasse_id,lanis_user) values (1,'Kind',1,'k')")
    conn.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (1,1,'2026-12-01')")
    conn.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,?,?,?)",
                     [(3, 3, "BIO_BILI"), (3, 3, "BIO"), (3, 4, "M"), (3, 5, "E"), (3, 6, "D"), (4, 1, "CH")])
    conn.commit()
    return conn


def vp(conn, day, rows=(), relative="heute", klasse_id=1):
    fid = conn.execute("insert into vp_fetch(klasse_id,fetched_at,ok) values (?,?,1)",
                       (klasse_id, f"{day.isoformat()}T07:00:00")).lastrowid
    did = conn.execute("insert into vp_day(fetch_id,day,relative) values (?,?,?)",
                       (fid, day.isoformat(), relative)).lastrowid
    for von, bis, fach, art, *lehrer in rows:
        conn.execute("""insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach,vertretung,lehrkraft)
                        values (?,?,?,'09a',?,?,?,?)""", (did, von, bis, art, fach, *(lehrer or [None, None])))
    conn.commit()


def stunden(m, klasse="09a"):
    k = next(k for k in m["klassen"] if k["name"] == klasse)
    return {t["datum"]: {(s["stunde"], s["fach"], s["status"]) for s in t["stunden"]} for t in k["tage"]}


def test_status_je_stunde(c):
    vp(c, DO, [(3, 3, "BIO_BILI", "Entfall"), (4, 4, "M", "Vertretung"), (5, 5, "E", "Betreuung"),
               (6, 6, "D", "Raumänderung")])
    m = meldung_plan.meldung(c, 1, DO, DO)
    assert stunden(m)[DO.isoformat()] == {
        (3, "biologie", "ausfall"), (3, "biologie", "stattgefunden"), (4, "mathematik", "ausfall_vertretung"),
        (5, "englisch", "ausfall_betreuung"), (6, "deutsch", "stattgefunden")}


def test_raumaenderung_mit_anderer_lehrkraft_ist_vertretung(c):
    vp(c, DO, [(6, 6, "D", "Raumänderung", "XY", "AB")])
    assert (6, "deutsch", "ausfall_vertretung") in stunden(meldung_plan.meldung(c, 1, DO, DO))[DO.isoformat()]


def test_unbekannte_art_ist_unklar(c):
    vp(c, DO, [(4, 4, "M", "Sonderaktion")])
    assert (4, "mathematik", "unklar") in stunden(meldung_plan.meldung(c, 1, DO, DO))[DO.isoformat()]


def test_nur_tage_mit_daten(c):
    vp(c, FR)
    m = meldung_plan.meldung(c, 1, MI, SA)
    assert stunden(m) == {FR.isoformat(): {(1, "chemie", "stattgefunden")}}


def test_kopf_und_klasse(c):
    vp(c, FR)
    m = meldung_plan.meldung(c, 1, FR, FR)
    assert m["schema"] == 2 and m["erfassung"] == "plan" and "klassenverzeichnis" not in m
    assert m["schule"]["kennung"] == "9999"
    k = m["klassen"][0]
    assert (k["name"], k["stufe"], k["schuljahr"]) == ("09a", 9, "2026/27")


def test_klasse_ohne_daten_fehlt(c):
    assert meldung_plan.meldung(c, 1, MI, SA)["klassen"] == []


def test_paedagogischer_tag_ohne_vp_ist_ausfall(c):
    c.execute("insert into manual_entry(scope,school_id,datum_von,datum_bis,art,grund) "
              "values ('schule',1,?,?,'ausfall','Pädagogischer Tag')", (FR.isoformat(), FR.isoformat()))
    c.commit()
    assert stunden(meldung_plan.meldung(c, 1, FR, FR)) == {FR.isoformat(): {(1, "chemie", "ausfall")}}


def test_faecher_im_format_v2(c):
    from schulausfall.dsb import FAECHER
    c.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,4,?,?)",
                  [(2, "REV"), (3, "RKA"), (4, "POWI"), (5, "CHIN"), (6, "WU")])
    c.execute("insert into course_alias(school_id,kurs_norm,fach_key) values (1,'chin','chinesisch')")
    c.execute("insert into course_alias(school_id,kurs_norm,fach_key) values (1,'wu','wahlunterricht')")
    c.commit()
    vp(c, FR)
    faecher = {s[1] for s in stunden(meldung_plan.meldung(c, 1, FR, FR))[FR.isoformat()]}
    assert faecher == {"chemie", "religion", "politik_wirtschaft", "weitere_sprache", "wahlpflicht"}
    assert faecher <= set(FAECHER)


def test_vorlaeufiger_plan_fuer_vergangenen_tag_fehlt(c):
    vp(c, DO, relative="morgen")
    vp(c, FR, relative="morgen")
    assert list(stunden(meldung_plan.meldung(c, 1, DO, FR))) == [FR.isoformat()]


def test_kategorie_unabhaengig_von_anzeige_einstellung(c):
    """„Vertretung zählt als Ausfall“ in den Vertretungsarten ändert nur die Anzeige, nicht die Meldung."""
    c.execute("update art_mapping set kategorie='ausfall' where art='Vertretung'")
    c.execute("update art_mapping set kategorie='ausfall' where art='Raumänderung'")
    c.execute("update art_mapping set kategorie='vertretung' where art='Entfall'")
    c.commit()
    vp(c, DO, [(3, 3, "BIO_BILI", "Entfall"), (4, 4, "M", "Vertretung"), (6, 6, "D", "Raumänderung")])
    s = stunden(meldung_plan.meldung(c, 1, DO, DO))[DO.isoformat()]
    assert {(3, "biologie", "ausfall"), (4, "mathematik", "ausfall_vertretung"), (6, "deutsch", "stattgefunden")} <= s
