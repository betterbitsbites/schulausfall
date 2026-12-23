import json
from datetime import date

import pytest
import requests
import responses

from schulausfall import crypto, tracker

URL = "http://192.0.2.10:8090"
HEUTE = date(2026, 12, 11)
TOKEN = "geheimes-token-123"


@pytest.fixture
def schule(conn, key_file):
    conn.execute("insert into school(id,name,lanis_school_id,schulform,kreis,dsb_user,dsb_password_enc) "
                 "values (1,'Musterschule','9999','Gymnasium','06999','u',?)", (crypto.encrypt("pw", key_file),))
    conn.execute("insert into setting(key,value) values ('tracker_url', ?)", (URL,))
    conn.commit()
    return 1


def angemeldet(conn, key_file, zustimmung=True, plan=None):
    plan = zustimmung if plan is None else plan
    conn.execute("update school set tracker_instanz='tr-1', tracker_token_enc=?, tracker_status='frei', "
                 "tracker_zustimmung=?, tracker_zustimmung_plan=?, tracker_url=? where id=1",
                 (crypto.encrypt(TOKEN, key_file), "2026-12-11T10:00:00" if zustimmung else None,
                  "2026-12-11T10:00:00" if plan else None, URL))
    conn.commit()


def test_schule_v2_und_schulform(conn, schule):
    row = conn.execute("select * from school where id=1").fetchone()
    assert tracker.schule_v2(row) == {"kennung": "9999", "name": "Musterschule", "bundesland": "DE-HE",
                                      "kreis": "06999", "schulform": "gymnasium"}
    conn.execute("update school set schulform='Kooperative Gesamtschule mit Oberstufe' where id=1")
    assert tracker.schule_v2(conn.execute("select * from school where id=1").fetchone())["schulform"] == "sonstige"
    conn.execute("update school set schulform='Integrierte Gesamtschule' where id=1")
    assert tracker.schule_v2(conn.execute("select * from school where id=1").fetchone())["schulform"] == "gesamtschule"


def test_pflichtangaben(conn, schule):
    assert tracker.pflichtangaben_fehlen(conn.execute("select * from school where id=1").fetchone()) == []
    conn.execute("update school set kreis=null, schulform=null where id=1")
    fehlt = tracker.pflichtangaben_fehlen(conn.execute("select * from school where id=1").fetchone())
    assert fehlt == ["Kreis", "Schulform"]


@responses.activate
def test_anmelden_speichert_verschluesseltes_token(conn, schule, key_file):
    responses.post(f"{URL}/api/v2/anmeldung", status=201,
                   json={"instanz": "tr-1", "token": TOKEN, "status": "wartend"})
    conn.execute("insert into setting(key,value) values ('tracker_kontakt','k@example.org')")
    tracker.anmelden(conn, 1, key_file)
    body = json.loads(responses.calls[0].request.body)
    assert body == {"schule": tracker.schule_v2(conn.execute("select * from school where id=1").fetchone()),
                    "kontakt": "k@example.org"}
    s = conn.execute("select * from school where id=1").fetchone()
    assert s["tracker_instanz"] == "tr-1" and s["tracker_status"] == "wartend"
    assert TOKEN not in s["tracker_token_enc"]
    assert crypto.decrypt(s["tracker_token_enc"], key_file) == TOKEN


@responses.activate
def test_anmelden_fehler(conn, schule, key_file):
    responses.post(f"{URL}/api/v2/anmeldung", status=400, json={"fehler": ["schule.kreis ungültig"]})
    with pytest.raises(tracker.TrackerFehler, match="kreis"):
        tracker.anmelden(conn, 1, key_file)
    conn.execute("delete from setting where key='tracker_url'")
    with pytest.raises(tracker.TrackerFehler, match="Adresse"):
        tracker.anmelden(conn, 1, key_file)


def test_anmelden_ohne_pflichtangaben(conn, schule, key_file):
    conn.execute("update school set kreis=null where id=1")
    with pytest.raises(tracker.TrackerFehler, match="Kreis"):
        tracker.anmelden(conn, 1, key_file)


@responses.activate
def test_status_abfragen(conn, schule, key_file):
    angemeldet(conn, key_file)
    responses.get(f"{URL}/api/v2/status", json={"instanz": "tr-1", "status": "wartend"})
    assert tracker.status_abfragen(conn, 1, key_file) == "wartend"
    assert responses.calls[0].request.headers["Authorization"] == f"Bearer {TOKEN}"
    responses.replace(responses.GET, f"{URL}/api/v2/status", status=403, json={"fehler": "gesperrt"})
    assert tracker.status_abfragen(conn, 1, key_file) == "gesperrt"


def _dsb_tag(conn, datum, klasse="07a", eintraege=()):
    conn.execute("insert or ignore into dsb_tag(school_id, datum, stand, abgerufen_am, am_tag) values (1,?,?,?,1)",
                 (datum, datum, datum))
    conn.execute("insert or ignore into dsb_klasse(school_id, schuljahr, name, stufe, ergaenzt) values (1,'2026/27',?,7,0)",
                 (klasse,))
    for stunde, art, fach in eintraege:
        conn.execute("insert into dsb_eintrag(school_id, datum, klasse, stunde, art, fach) values (1,?,?,?,?,?)",
                     (datum, klasse, stunde, art, fach))
    conn.commit()


def test_meldung_14_tage_und_tracker_instanz(conn, schule, key_file):
    angemeldet(conn, key_file)
    _dsb_tag(conn, "2026-11-26")
    _dsb_tag(conn, "2026-11-27")
    _dsb_tag(conn, "2026-12-10", eintraege=[(2, "Entfall", "E")])
    m = tracker.meldung(conn, 1, HEUTE)
    assert m["instanz"] == "tr-1" and m["erfassung"] == "vp"
    assert [t["datum"] for t in m["klassen"][0]["tage"]] == ["2026-11-27", "2026-12-10"]


def test_meldung_nie_ueber_schuljahresbeginn(conn, schule, key_file):
    angemeldet(conn, key_file)
    _dsb_tag(conn, "2026-07-31")
    m = tracker.meldung(conn, 1, date(2026, 8, 5))
    assert m["klassen"] == [] or all(t["datum"] >= "2026-08-01" for k in m["klassen"] for t in k["tage"])


@responses.activate
def test_senden_ok_protokoll(conn, schule, key_file):
    angemeldet(conn, key_file)
    _dsb_tag(conn, "2026-12-10", eintraege=[(2, "Entfall", "E")])
    responses.post(f"{URL}/api/v2/meldung", json={"angenommen": 1, "abgelehnt": []})
    assert tracker.senden(conn, 1, key_file, HEUTE) is True
    assert responses.calls[0].request.headers["Authorization"] == f"Bearer {TOKEN}"
    row = conn.execute("select * from tracker_sendung").fetchone()
    assert (row["ok"], row["angenommen"], row["abgelehnt"]) == (1, 1, 0)


def test_ohne_zustimmung_wird_nicht_gesendet(conn, schule, key_file):
    angemeldet(conn, key_file, zustimmung=False)
    assert tracker.senden(conn, 1, key_file, HEUTE) is False
    assert tracker.schulen_zum_senden(conn) == []


@responses.activate
@pytest.mark.parametrize("code", [401, 403])
def test_401_403_stoppt(conn, schule, key_file, code):
    angemeldet(conn, key_file)
    responses.post(f"{URL}/api/v2/meldung", status=code, json={"fehler": "token"})
    assert tracker.senden(conn, 1, key_file, HEUTE) is False
    assert conn.execute("select tracker_gestoppt from school").fetchone()[0]
    assert tracker.schulen_zum_senden(conn) == []
    assert tracker.senden(conn, 1, key_file, HEUTE) is False
    assert len(responses.calls) == 1


@responses.activate
def test_netzfehler_und_429_kein_stopp_kein_token_im_fehler(conn, schule, key_file):
    angemeldet(conn, key_file)
    responses.post(f"{URL}/api/v2/meldung", body=requests.ConnectionError(f"kaputt {TOKEN}"))
    assert tracker.senden(conn, 1, key_file, HEUTE) is False
    responses.replace(responses.POST, f"{URL}/api/v2/meldung", status=429, json={"fehler": "zu viele"})
    assert tracker.senden(conn, 1, key_file, HEUTE) is False
    assert conn.execute("select tracker_gestoppt from school").fetchone()[0] is None
    fehler = [r[0] for r in conn.execute("select fehler from tracker_sendung")]
    assert len(fehler) == 2 and all(TOKEN not in f for f in fehler)
    assert tracker.schulen_zum_senden(conn) == [1]


@responses.activate
def test_400_wird_protokolliert(conn, schule, key_file):
    angemeldet(conn, key_file)
    responses.post(f"{URL}/api/v2/meldung", status=400, json={"fehler": ["klassen[0].name ungültig"]})
    assert tracker.senden(conn, 1, key_file, HEUTE) is False
    assert "name ungültig" in conn.execute("select fehler from tracker_sendung").fetchone()[0]


def test_tracker_zeitplan_standard():
    from datetime import datetime
    from schulausfall.fetcher import ABRUF_DEFAULTS, ABRUF_NAMEN, due_jobs
    assert "tracker" in ABRUF_DEFAULTS and "tracker" in ABRUF_NAMEN
    assert "tracker" in due_jobs(datetime(2026, 12, 11, 16, 0))     # Freitag
    assert "tracker" in due_jobs(datetime(2026, 12, 13, 20, 30))    # Sonntag abends
    assert "tracker" not in due_jobs(datetime(2026, 12, 12, 16, 0))  # Samstag


def test_job_tracker_sendet_je_schule_und_faengt_fehler(conn, schule, key_file, monkeypatch):
    from schulausfall import fetcher
    angemeldet(conn, key_file)
    conn.execute("insert into school(id,name,lanis_school_id,dsb_user,tracker_token_enc,tracker_zustimmung) "
                 "values (2,'Zweite','8888','u','x','2026-12-11')")
    conn.commit()
    gesendet = []

    def senden(c, sid, k, heute, session=None):
        gesendet.append(sid)
        if sid == 1:
            raise RuntimeError("kaputt")
        return True
    monkeypatch.setattr(tracker, "status_abfragen", lambda c, sid, k, session=None: "frei")
    monkeypatch.setattr(tracker, "senden", senden)
    abgeglichen = []
    monkeypatch.setattr(tracker, "zugaenge_abgleichen", lambda c, sid, k, session=None: abgeglichen.append(sid))

    class App:
        config = {"KEY_FILE": key_file}
    fetcher._run_job("tracker", conn, App)
    assert gesendet == [1, 2] and abgeglichen == [1, 2]


# --- Review-Befunde ---------------------------------------------------------------------

def test_meldung_filtert_werte_ausserhalb_des_vertrags(conn, schule, key_file):
    angemeldet(conn, key_file)
    _dsb_tag(conn, "2026-12-10", klasse="07a", eintraege=[(0, "Entfall", "E"), (13, "Entfall", "E"), (2, "Entfall", "E")])
    _dsb_tag(conn, "2026-12-10", klasse="07a+07b", eintraege=[(2, "Entfall", "E")])
    _dsb_tag(conn, "2026-12-10", klasse="Q1", eintraege=[(s, "Entfall", "E") for s in range(1, 9)] * 6)
    m = tracker.meldung(conn, 1, HEUTE)
    namen = [k["name"] for k in m["klassen"]]
    assert "07a+07b" not in namen and "07a+07b" not in m["klassenverzeichnis"]["klassen"]
    k07 = next(k for k in m["klassen"] if k["name"] == "07a")
    assert [s["stunde"] for s in k07["tage"][0]["stunden"]] == [2]
    q1 = next(k for k in m["klassen"] if k["name"] == "Q1")
    assert len(q1["tage"][0]["stunden"]) == 8


def test_meldung_besteht_vertragspruefung(conn, schule, key_file):
    import re
    angemeldet(conn, key_file)
    _dsb_tag(conn, "2026-12-10", klasse="Klasse 10ä", eintraege=[(2, "Entfall", "E")])
    m = tracker.meldung(conn, 1, HEUTE)
    for k in m["klassen"]:
        assert re.fullmatch(r"[A-Za-z0-9/ ._-]{1,10}", k["name"])
        for t in k["tage"]:
            assert len(t["stunden"]) <= 40 and all(1 <= s["stunde"] <= 12 for s in t["stunden"])


def test_schulform_auswahl_vorbelegt():
    assert tracker._schulform("Berufliche Schule") == "berufliche_schule"
    assert tracker._schulform("Förderschule") == "foerderschule"
    assert tracker._schulform("Integrierte Gesamtschule") == "gesamtschule"


@responses.activate
@pytest.mark.parametrize("code", [401, 403])
def test_status_401_403_stoppt_senden(conn, schule, key_file, code):
    angemeldet(conn, key_file)
    responses.get(f"{URL}/api/v2/status", status=code, json={"fehler": "x"})
    tracker.status_abfragen(conn, 1, key_file)
    assert conn.execute("select tracker_gestoppt from school").fetchone()[0]
    assert tracker.schulen_zum_senden(conn) == []


@responses.activate
def test_kaputte_antwort_wird_trackerfehler(conn, schule, key_file):
    responses.post(f"{URL}/api/v2/anmeldung", status=201, body="<html>Proxy</html>")
    with pytest.raises(tracker.TrackerFehler):
        tracker.anmelden(conn, 1, key_file)
    angemeldet(conn, key_file)
    responses.get(f"{URL}/api/v2/status", status=200, body="<html>")
    assert tracker.status_abfragen(conn, 1, key_file) == "frei"


def test_erneute_anmeldung_nur_nach_abmelden(conn, schule, key_file):
    angemeldet(conn, key_file)
    with pytest.raises(tracker.TrackerFehler, match="bereits"):
        tracker.anmelden(conn, 1, key_file)


def _lanis_klasse(conn, name="9a", tag="2026-12-11"):
    """Lanis-Klasse mit Plan (Freitag 1. Stunde CH) und abgerufenem Vertretungsplan für `tag`."""
    conn.execute("insert into klasse(id,school_id,name,tracking_start) values (5,1,?,'2026-12-01')", (name,))
    conn.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (5,5,'2026-12-01')")
    conn.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (5,4,1,'CH')")
    fid = conn.execute("insert into vp_fetch(klasse_id,fetched_at,ok) values (5,?,1)", (f"{tag}T07:00",)).lastrowid
    conn.execute("insert into vp_day(fetch_id,day,relative) values (?,?,'heute')", (fid, tag))
    conn.commit()


def test_meldungen_plan_ersetzt_vp_fuer_dieselbe_klasse(conn, schule, key_file):
    angemeldet(conn, key_file, plan=True)
    _dsb_tag(conn, "2026-12-10", klasse="09a")
    _dsb_tag(conn, "2026-12-11", klasse="09a", eintraege=[(1, "Entfall", "CH")])
    _lanis_klasse(conn, "9a")
    vp, plan = tracker.meldungen(conn, 1, HEUTE)
    assert (vp["erfassung"], plan["erfassung"]) == ("vp", "plan")
    assert plan["instanz"] == "tr-1"
    assert [(k["name"], [t["datum"] for t in k["tage"]]) for k in plan["klassen"]] == [("09a", ["2026-12-11"])]
    assert [t["datum"] for t in vp["klassen"][0]["tage"]] == ["2026-12-10"]
    assert "09a" in vp["klassenverzeichnis"]["klassen"]


def test_meldungen_nur_lanis(conn, schule, key_file):
    conn.execute("update school set dsb_user=null, dsb_password_enc=null")
    angemeldet(conn, key_file)
    _lanis_klasse(conn)
    assert [m["erfassung"] for m in tracker.meldungen(conn, 1, HEUTE)] == ["plan"]
    assert tracker.schulen_zum_senden(conn) == [1]


@responses.activate
def test_senden_schickt_beide_meldungen(conn, schule, key_file):
    angemeldet(conn, key_file)
    _dsb_tag(conn, "2026-12-10", klasse="07a")
    _lanis_klasse(conn)
    responses.post(f"{URL}/api/v2/meldung", json={"angenommen": 2, "abgelehnt": []})
    assert tracker.senden(conn, 1, key_file, HEUTE) is True
    assert [json.loads(c.request.body)["erfassung"] for c in responses.calls] == ["vp", "plan"]
    assert conn.execute("select angenommen from tracker_sendung").fetchone()[0] == 4


def test_meldungen_dsb_ausfall_ergaenzt_plan_tag(conn, schule, key_file):
    angemeldet(conn, key_file, plan=True)
    _dsb_tag(conn, "2026-12-11", klasse="09a", eintraege=[(3, "Entfall", "REV")])
    _lanis_klasse(conn, "9a")
    plan = tracker.meldungen(conn, 1, HEUTE)[1]
    assert {(s["stunde"], s["status"]) for s in plan["klassen"][0]["tage"][0]["stunden"]} == {
        (1, "stattgefunden"), (3, "ausfall")}


def test_plan_nur_mit_eigener_zustimmung(conn, schule, key_file):
    angemeldet(conn, key_file, plan=False)
    _lanis_klasse(conn)
    assert [m["erfassung"] for m in tracker.meldungen(conn, 1, HEUTE)] == ["vp"]
    assert [m["erfassung"] for m in tracker.meldungen(conn, 1, HEUTE, vorschau=True)] == ["vp", "plan"]


def test_meldungen_manuell(conn, schule, key_file):
    conn.execute("update school set dsb_user=null, dsb_password_enc=null")
    angemeldet(conn, key_file)
    conn.execute("insert into klasse(id,school_id,name,tracking_start) values (6,1,'05b','2026-12-01')")
    conn.execute("insert into student(id,name,klasse_id) values (6,'Kind',6)")
    conn.execute("insert into plan_version(id,klasse_id,gueltig_ab,quelle) values (6,6,'2026-12-01','manuell')")
    conn.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (6,4,1,'M')")
    conn.commit()
    (m,) = tracker.meldungen(conn, 1, HEUTE)
    assert m["erfassung"] == "manuell" and m["instanz"] == "tr-1"
    assert [t["datum"] for t in m["klassen"][0]["tage"]] == ["2026-12-04", "2026-12-11"]


@responses.activate
def test_teilfehler_protokolliert_angenommene_und_sendet_weiter(conn, schule, key_file):
    angemeldet(conn, key_file)
    _dsb_tag(conn, "2026-12-10", klasse="07a")
    _lanis_klasse(conn)
    responses.post(f"{URL}/api/v2/meldung", status=400, json={"fehler": ["vp kaputt"]})
    responses.post(f"{URL}/api/v2/meldung", json={"angenommen": 3, "abgelehnt": []})
    assert tracker.senden(conn, 1, key_file, HEUTE) is False
    assert len(responses.calls) == 2
    ok, angenommen, fehler = conn.execute("select ok, angenommen, fehler from tracker_sendung").fetchone()
    assert (ok, angenommen) == (0, 3) and "vp: HTTP 400: vp kaputt" in fehler


@responses.activate
def test_403_schule_passt_nicht_ist_nicht_gesperrt(conn, schule, key_file):
    angemeldet(conn, key_file)
    responses.post(f"{URL}/api/v2/meldung", status=403, json={"fehler": "schule"})
    assert tracker.senden(conn, 1, key_file, HEUTE) is False
    gestoppt, status = conn.execute("select tracker_gestoppt, tracker_status from school").fetchone()
    assert "neu anmelden" in gestoppt and status != "gesperrt"


def test_einrichtung_zeigt_auf_tracker_seite_gespeicherte_schulform(eltern, conn_app):
    conn_app.execute("insert into school(id,name,lanis_school_id,schulform) values (1,'Musterschule','9999','berufliche_schule')")
    conn_app.commit()
    html = eltern.get("/setup/schule").get_data(as_text=True)
    assert "<option selected>Berufliche Schule</option>" in html


# --- Token an die Tracker-Adresse gebunden (#3) ---

@responses.activate
def test_anmelden_merkt_sich_adresse(conn, schule, key_file):
    responses.post(f"{URL}/api/v2/anmeldung", json={"instanz": "tr-1", "token": TOKEN, "status": "wartend"},
                   status=201)
    conn.execute("update setting set value=? where key='tracker_url'", (URL + "/",))
    tracker.anmelden(conn, 1, key_file)
    assert conn.execute("select tracker_url from school where id=1").fetchone()[0] == URL


@responses.activate
def test_geaenderte_adresse_bekommt_kein_token(conn, schule, key_file):
    angemeldet(conn, key_file)
    _dsb_tag(conn, "2026-12-10", eintraege=[(2, "Entfall", "E")])
    conn.execute("update setting set value='http://198.51.100.7:8090' where key='tracker_url'")
    conn.commit()
    assert tracker.senden(conn, 1, key_file, HEUTE) is False
    assert tracker.status_abfragen(conn, 1, key_file) == "Adresse geändert"
    assert len(responses.calls) == 0  # das Token ging nirgendwohin
    row = conn.execute("select * from tracker_sendung").fetchone()
    assert "neu anmelden" in row["fehler"] and TOKEN not in row["fehler"]


@responses.activate
def test_gleiche_adresse_mit_schraegstrich_ist_dieselbe(conn, schule, key_file):
    angemeldet(conn, key_file)
    conn.execute("update setting set value=? where key='tracker_url'", (URL + "/",))
    conn.commit()
    responses.get(f"{URL}/api/v2/status", json={"status": "frei"})
    assert tracker.status_abfragen(conn, 1, key_file) == "frei"


def test_migration_uebernimmt_adresse_bestehender_anmeldungen(tmp_path):
    from schulausfall import db
    c = db.connect(str(tmp_path / "alt.sqlite"))
    db.migrate(c, upto=14)
    c.execute("insert into setting(key,value) values ('tracker_url', 'http://tracker.example/')")
    c.execute("insert into school(id,name,lanis_school_id,tracker_token_enc) values (1,'A','1','x')")
    c.execute("insert into school(id,name,lanis_school_id) values (2,'B','2')")
    c.commit()
    db.migrate(c)
    assert [tuple(r) for r in c.execute("select id, tracker_url from school order by id")] == \
        [(1, "http://tracker.example"), (2, None)]


# --- #5: eine Klasse nie unter zwei Schreibweisen ---

@pytest.mark.parametrize("roh, erwartet", [("9a", "09a"), ("09a", "09a"), ("9A", "09a"), ("009a", "09a"),
                                           (" 10c ", "10c"), ("Q1", "Q1"), ("R7", "R7"), ("05/1", "05/1"),
                                           ("E1a", "E1a"), ("0a", "0a")])
def test_klassenname_v2(roh, erwartet):
    assert tracker.klassenname_v2(roh) == erwartet


def test_plan_klasse_zweistellig_auch_ohne_dsb_verzeichnis(conn, schule, key_file):
    """Vorher nur umgesetzt, wenn die Klasse schon im DSB-Verzeichnis stand."""
    angemeldet(conn, key_file, plan=True)
    _dsb_tag(conn, "2026-12-10", klasse="07a")  # 09a taucht im DSB-Plan (noch) nicht auf
    _lanis_klasse(conn, "9a")
    vp, plan = tracker.meldungen(conn, 1, HEUTE)
    assert [k["name"] for k in plan["klassen"]] == ["09a"]


def test_zwei_schreibweisen_einer_klasse_werden_zusammengefuehrt():
    m = {"klassenverzeichnis": {"schuljahr": "2026/27", "klassen": ["9a", "09a", "9A"]},
         "klassen": [{"name": "9a", "stufe": 9, "schuljahr": "2026/27",
                      "tage": [{"datum": "2026-12-10", "stunden": [{"stunde": 1, "fach": "deutsch", "status": "ausfall"}]}]},
                     {"name": "09a", "stufe": 9, "schuljahr": "2026/27",
                      "tage": [{"datum": "2026-12-10", "stunden": [{"stunde": 2, "fach": "chemie", "status": "ausfall"}]},
                               {"datum": "2026-12-11", "stunden": []}]}]}
    out = tracker.vertragsgemaess(m)
    assert out["klassenverzeichnis"]["klassen"] == ["09a"]
    assert len(out["klassen"]) == 1 and out["klassen"][0]["name"] == "09a"
    tage = {t["datum"]: [s["stunde"] for s in t["stunden"]] for t in out["klassen"][0]["tage"]}
    assert tage == {"2026-12-10": [1, 2], "2026-12-11": []}


# --- #10: doppelt genutzte Lanis-Zugänge ---

def _lanis_kinder(conn):
    conn.execute("insert into klasse(id,school_id,name) values (7,1,'07b')")
    conn.execute("insert into student(id,name,klasse_id,lanis_user) values (7,'A',7,' Max.Muster ')")
    conn.execute("insert into student(id,name,klasse_id,lanis_user) values (8,'B',7,'erika.muster')")
    conn.execute("insert into student(id,name,klasse_id) values (9,'C',7)")  # ohne Lanis
    conn.commit()


def test_zugang_schluessel_ohne_klartext():
    k = tracker.zugang_schluessel("9999", " Max.Muster ")
    assert k == tracker.zugang_schluessel("9999", "max.muster") and len(k) == 64 and "max" not in k
    assert k != tracker.zugang_schluessel("9998", "max.muster")


@responses.activate
def test_abgleich_markiert_doppelte(conn, schule, key_file):
    angemeldet(conn, key_file)
    _lanis_kinder(conn)
    a = tracker.zugang_schluessel("9999", "max.muster")
    responses.post(f"{URL}/api/v2/zugang", json={"doppelt": [a]})
    assert tracker.zugaenge_abgleichen(conn, 1, key_file) == 1
    body = json.loads(responses.calls[0].request.body)
    assert sorted(body["zugaenge"]) == sorted([a, tracker.zugang_schluessel("9999", "erika.muster")])
    assert "muster" not in responses.calls[0].request.body.decode()
    assert responses.calls[0].request.headers["Authorization"] == f"Bearer {TOKEN}"
    flags = dict(conn.execute("select id, lanis_doppelt from student").fetchall())
    assert flags[7] and flags[8] is None and flags[9] is None
    responses.replace(responses.POST, f"{URL}/api/v2/zugang", json={"doppelt": []})
    assert tracker.zugaenge_abgleichen(conn, 1, key_file) == 0
    assert conn.execute("select lanis_doppelt from student where id=7").fetchone()[0] is None


@responses.activate
def test_abgleich_nur_mit_zustimmung_und_passender_adresse(conn, schule, key_file):
    _lanis_kinder(conn)
    angemeldet(conn, key_file, zustimmung=False)
    assert tracker.zugaenge_abgleichen(conn, 1, key_file) is None
    angemeldet(conn, key_file)
    conn.execute("update setting set value='http://198.51.100.7:8090' where key='tracker_url'")
    conn.commit()
    assert tracker.zugaenge_abgleichen(conn, 1, key_file) is None
    assert len(responses.calls) == 0


@responses.activate
def test_abgleich_alter_tracker_ohne_endpunkt_aendert_nichts(conn, schule, key_file):
    angemeldet(conn, key_file)
    _lanis_kinder(conn)
    conn.execute("update student set lanis_doppelt='2026-12-01' where id=7")
    conn.commit()
    responses.post(f"{URL}/api/v2/zugang", status=404)
    assert tracker.zugaenge_abgleichen(conn, 1, key_file) is None
    assert conn.execute("select lanis_doppelt from student where id=7").fetchone()[0] == "2026-12-01"


def test_hinweis_in_einrichten(eltern, conn_app):
    conn_app.execute("insert into school(id,name,lanis_school_id) values (1,'S','9999')")
    conn_app.execute("insert into klasse(id,school_id,name) values (1,1,'07b')")
    conn_app.execute("insert into student(id,name,klasse_id,lanis_user,lanis_doppelt) values (1,'A',1,'max','2026-12-20')")
    conn_app.commit()
    assert "auch in einer anderen Instanz" in eltern.get("/einrichten").get_data(as_text=True)
    assert "auch in einer anderen Schulausfall-Instanz" in eltern.get("/einrichten/zugang/lanis/1").get_data(as_text=True)
