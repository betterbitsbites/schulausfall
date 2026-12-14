from datetime import date, datetime
from pathlib import Path

import pytest
import responses

from schulausfall import crypto, dsb
from schulausfall.dsb_parser import Seite, Zeile

FIX = (Path(__file__).parent / "fixtures" / "dsb" / "subst_001.htm").read_bytes()


@pytest.fixture
def schule(conn, key_file):
    conn.execute("""insert into school(id, name, lanis_school_id, bundesland, schulform, kreis, dsb_user, dsb_password_enc)
                    values (1, 'Musterschule', '9999', 'HE', 'Gymnasium', '06999', 'muster', ?)""",
                 (crypto.encrypt("geheim!pw", key_file),))
    conn.commit()
    return 1


def _klassen(conn):
    return {r["name"]: (r["stufe"], r["ergaenzt"]) for r in
            conn.execute("select * from dsb_klasse where school_id=1 and schuljahr='2026/27'")}


# --- Klassenverzeichnis ---------------------------------------------------------------

def test_stufe():
    assert dsb.stufe("05a") == 5 and dsb.stufe("10d") == 10 and dsb.stufe("7c") == 7
    assert dsb.stufe("E1") == 11 and dsb.stufe("Q2") == 12 and dsb.stufe("Q4") == 13
    assert dsb.stufe("AG") is None and dsb.stufe("05/1") == 5 and dsb.stufe("") is None


def test_schuljahr():
    assert dsb.schuljahr(date(2026, 12, 11)) == "2026/27"
    assert dsb.schuljahr(date(2027, 7, 31)) == "2026/27" and dsb.schuljahr(date(2027, 8, 1)) == "2027/28"


def test_klassenverzeichnis_lueckenschluss(conn, schule):
    dsb.klassen_aktualisieren(conn, 1, "2026/27", ["08c", "AG", "Q1"])
    k = _klassen(conn)
    assert k["08c"] == (8, 0) and k["08a"] == (8, 1) and k["08b"] == (8, 1) and k["Q1"] == (12, 0)
    assert "AG" not in k
    dsb.klassen_aktualisieren(conn, 1, "2026/27", ["08a", "08e"])
    k = _klassen(conn)
    assert k["08a"] == (8, 0) and k["08d"] == (8, 1) and k["08e"] == (8, 0)


# --- Fächer --------------------------------------------------------------------------

@pytest.mark.parametrize("code,fach", [
    ("E", "englisch"), ("071E04", "englisch"), ("M", "mathematik"), ("D", "deutsch"), ("SPA", "spanisch"),
    ("SPO", "sport"), ("ETHI", "ethik"), ("REV", "religion"), ("RKA", "religion"), ("POWI", "politik_wirtschaft"),
    ("061PoWi01", "politik_wirtschaft"), ("E1POWI02", "politik_wirtschaft"), ("Q1G_LK01", "geschichte"),
    ("Q1E_LK02", "englisch"), ("G bili", "geschichte"), ("BIO_BILI", "biologie"), ("TUT", "klassenlehrerstunde"),
    ("NAWI", "nawi"), ("KU", "kunst"), ("MU", "musik"), ("CH", "chemie"), ("PH", "physik"), ("L", "latein"),
    ("F", "franzoesisch"), ("AG  Jugend debattiert", "ag"), ("XYZ", "sonstiges"), ("", "sonstiges"),
])
def test_fach_vorschlag(code, fach):
    assert dsb.fach_vorschlag(code) == fach


# --- Speichern, Auswertung, Meldung ---------------------------------------------------

def test_speichern_ersetzt_tag_und_legt_zuordnungen_an(conn, schule):
    seite = dsb.parse_seite(FIX)
    dsb.speichern(conn, 1, [seite], datetime(2026, 12, 11, 7, 30))
    n = conn.execute("select count(*) from dsb_eintrag where school_id=1 and datum='2026-12-11'").fetchone()[0]
    assert n == len(seite.zeilen)
    assert tuple(conn.execute("select kategorie, geprueft from dsb_art where art='Sonderveranstaltung'").fetchone()) == ("unklar", 0)
    assert tuple(conn.execute("select fach, geprueft from dsb_fach where school_id=1 and code='REV'").fetchone()) == ("religion", 0)
    assert "08d" in _klassen(conn) and "Q1" in _klassen(conn)
    # späterer Abruf desselben Tages ersetzt
    kurz = Seite(date(2026, 12, 11), None, ["05a"], [Zeile("05a", 1, "Entfall", "M")])
    dsb.speichern(conn, 1, [kurz], datetime(2026, 12, 11, 15, 30))
    assert conn.execute("select count(*) from dsb_eintrag where datum='2026-12-11'").fetchone()[0] == 1
    assert conn.execute("select abgerufen_am from dsb_tag").fetchone()[0] == "2026-12-11T15:30:00"


def test_auswertung_zaehlt_nur_abgedeckte_tage(conn, schule):
    seite = dsb.parse_seite(FIX)
    dsb.speichern(conn, 1, [seite], datetime(2026, 12, 10, 16, 0))   # Vortag: noch nicht abgedeckt
    a = dsb.auswertung(conn, 1, date(2026, 12, 1), date(2026, 12, 31))
    assert a["tage"] == 0 and a["klassen"]["08a"]["ausfall_vertretung"] == 0
    dsb.speichern(conn, 1, [seite], datetime(2026, 12, 11, 7, 30))
    a = dsb.auswertung(conn, 1, date(2026, 12, 1), date(2026, 12, 31))
    assert a["tage"] == 1
    k = a["klassen"]
    assert k["08a"]["ausfall_vertretung"] == 2 and k["08a"]["ausfall_betreuung"] == 1   # Raum-Vtr. zählt nicht
    assert k["07d"]["ausfall"] == 2 and k["08e"]["unklar"] == 1 and k["Q1"]["ausfall"] == 1  # Klausur zählt nicht
    assert k["08b"]["ausfall"] == 0 and k["08b"]["stufe"] == 8


def test_meldung_v2(conn, schule):
    dsb.speichern(conn, 1, [dsb.parse_seite(FIX)], datetime(2026, 12, 11, 7, 30))
    conn.execute("insert into dsb_tag(school_id, datum, abgerufen_am, am_tag) values (1, '2026-12-10', '2026-12-10T15:30:00', 1)")
    m = dsb.meldung_v2(conn, 1, date(2026, 12, 1), date(2026, 12, 31))
    assert m["schema"] == 2 and m["erfassung"] == "vp"
    assert m["schule"] == {"kennung": "9999", "name": "Musterschule", "bundesland": "DE-HE", "kreis": "06999",
                           "schulform": "gymnasium"}
    assert "08d" in m["klassenverzeichnis"]["klassen"] and "AG" not in m["klassenverzeichnis"]["klassen"]
    kl = {k["name"]: k for k in m["klassen"]}
    assert kl["08b"]["tage"] == [{"datum": "2026-12-10", "stunden": []}, {"datum": "2026-12-11", "stunden": []}]
    st = kl["08a"]["tage"][1]["stunden"]
    assert {"stunde": 3, "fach": "religion", "status": "ausfall_vertretung"} in st
    assert all(s["status"] != "nicht_melden" for k in m["klassen"] for t in k["tage"] for s in t["stunden"])
    assert all("fachfremd" not in s for k in m["klassen"] for t in k["tage"] for s in t["stunden"])
    text = repr(m)
    for geheim in ("Aaa", "B005", "Andacht", "REV", "ETHI"):
        assert geheim not in text


# --- Abruf ---------------------------------------------------------------------------

class FakeClient:
    def __init__(self, user, password, seiten=None, fehler=None):
        self.user, self.password, self._seiten, self._fehler = user, password, seiten, fehler

    def seiten(self):
        if self._fehler:
            raise self._fehler
        return self._seiten


def test_abrufen_ok(conn, schule, key_file):
    gesehen = {}
    def fabrik(user, password):
        gesehen["pw"] = password
        return FakeClient(user, password, [FIX, b"<html>Bildplan</html>"])
    assert dsb.abrufen(conn, 1, key_file, fabrik, jetzt=datetime(2026, 12, 11, 7, 30)) is True
    assert gesehen["pw"] == "geheim!pw"
    r = conn.execute("select ok, seiten, fehler from dsb_abruf").fetchone()
    assert r["ok"] == 1 and r["seiten"] == 1
    assert conn.execute("select count(*) from dsb_tag").fetchone()[0] == 1


def test_abrufen_fehler_wirft_nie_und_schwaerzt_passwort(conn, schule, key_file):
    fabrik = lambda u, p: FakeClient(u, p, fehler=RuntimeError(f"url ?user=muster&password={p} und geheim%21pw"))
    assert dsb.abrufen(conn, 1, key_file, fabrik) is False
    fehler = conn.execute("select fehler from dsb_abruf").fetchone()[0]
    assert "geheim" not in fehler and "***" in fehler


def test_abrufen_ohne_untis_seiten_ist_fehler(conn, schule, key_file):
    assert dsb.abrufen(conn, 1, key_file, lambda u, p: FakeClient(u, p, [b"<html>x</html>"])) is False


@responses.activate
def test_dsb_client():
    responses.get("https://mobileapi.dsbcontrol.de/authid", json="abcd-1234")
    responses.get("https://mobileapi.dsbcontrol.de/dsbtimetables", json=[
        {"Title": "V-Homepage heute", "Childs": [{"Detail": "https://light.dsbcontrol.de/x/1/subst_001.htm"},
                                                  {"Detail": "https://light.dsbcontrol.de/x/1/subst_002.htm"}]},
        {"Title": "Bild", "Childs": [{"Detail": "https://light.dsbcontrol.de/x/2/plan.png"}]}])
    responses.get("https://light.dsbcontrol.de/x/1/subst_001.htm", body=FIX)
    responses.get("https://light.dsbcontrol.de/x/1/subst_002.htm", body=b"<html>2</html>")
    seiten = dsb.DsbClient("muster", "pw").seiten()
    assert seiten == [FIX, b"<html>2</html>"]
    assert "authid=abcd-1234" in responses.calls[1].request.url


@responses.activate
def test_dsb_client_falsches_passwort():
    responses.get("https://mobileapi.dsbcontrol.de/authid", json="")
    with pytest.raises(RuntimeError, match="Anmeldung"):
        dsb.DsbClient("muster", "falsch").seiten()


# --- Abrufzeiten / Erstabruf ---------------------------------------------------------

def test_dsb_abrufzeit_standard():
    from schulausfall.fetcher import ABRUF_DEFAULTS, ABRUF_NAMEN, due_jobs
    assert "dsb" in ABRUF_DEFAULTS and "dsb" in ABRUF_NAMEN
    assert "dsb" in due_jobs(datetime(2026, 12, 11, 15, 30))      # Freitag nachmittags (letzter Stand des Tages)
    assert "dsb" not in due_jobs(datetime(2026, 12, 12, 15, 30))  # Samstag


def test_erstabruf_schule_mit_dsb(conn, schule, key_file, monkeypatch):
    from schulausfall import fetcher
    aufrufe = []
    monkeypatch.setattr(fetcher, "_run_one", lambda name, c, k, **kw: aufrufe.append((name, kw)))
    fetcher.erstabruf(conn, key_file, school_id=1)
    assert ("dsb", {"school_id": 1}) in aufrufe


def test_job_dsb_ruft_alle_schulen_ab(conn, schule, monkeypatch):
    from schulausfall import fetcher
    ids = []
    monkeypatch.setattr(dsb, "abrufen", lambda c, sid, k: ids.append(sid))
    class App:
        config = {"KEY_FILE": "k"}
    fetcher._run_job("dsb", conn, App)
    assert ids == [1]


# --- Review-Befunde -------------------------------------------------------------------

def _tag(datum, zeilen):
    return Seite(datum, None, [], [Zeile(*z) for z in zeilen])


def test_tag_nur_mit_abruf_am_tag_selbst_abgedeckt(conn, schule):
    d = date(2026, 12, 10)
    dsb.speichern(conn, 1, [_tag(d, [("05a", 1, "Entfall", "M")])], datetime(2026, 12, 9, 20, 0))   # Vorabend
    dsb.speichern(conn, 1, [_tag(d, [("05a", 1, "Entfall", "M")])], datetime(2026, 12, 11, 7, 30))  # erst am Folgetag
    assert dsb.auswertung(conn, 1, d, d)["tage"] == 0


def test_spaeterer_abruf_ueberschreibt_abgedeckten_tag_nicht(conn, schule):
    d = date(2026, 12, 10)
    dsb.speichern(conn, 1, [_tag(d, [("05a", 1, "Entfall", "M"), ("05a", 2, "Entfall", "M")])], datetime(2026, 12, 10, 15, 30))
    dsb.speichern(conn, 1, [_tag(d, [("05a", 1, "Entfall", "M")])], datetime(2026, 12, 11, 7, 30))
    a = dsb.auswertung(conn, 1, d, d)
    assert a["tage"] == 1 and a["klassen"]["05a"]["ausfall"] == 2


def test_andere_klassennamen_bleiben_erhalten(conn, schule):
    dsb.klassen_aktualisieren(conn, 1, "2026/27", ["5C", "R7", "05/1", "E1a", "AG"])
    k = _klassen(conn)
    assert k["5C"] == (5, 0) and k["5A"] == (5, 1) and k["R7"][0] == 7 and k["05/1"][0] == 5 and k["E1a"][0] == 11
    assert "AG" not in k


def test_gleiche_parallelkurse_gespeichert_aber_eine_klassenstunde(conn, schule):
    d = date(2026, 12, 10)
    dsb.speichern(conn, 1, [_tag(d, [("05a", 5, "Entfall", "SPO"), ("05a", 5, "Entfall", "SPO")])], datetime(2026, 12, 10, 15, 30))
    assert conn.execute("select count(*) from dsb_eintrag where klasse='05a'").fetchone()[0] == 2
    assert dsb.auswertung(conn, 1, d, d)["klassen"]["05a"]["ausfall"] == 1


def test_begriffe_aus_dem_meldeformat_vorbelegt(conn):
    k = dict(conn.execute("select art, kategorie from dsb_art").fetchall())
    assert k["Fällt aus"] == "ausfall" and k["Aufgaben"] == "ausfall" and k["Vorziehung"] == "nicht_melden"


def test_ganztagsangebot_wird_ignoriert(conn, schule):
    assert dsb.fach_vorschlag("GTAB") == "ignorieren"
    d = date(2026, 12, 10)
    dsb.speichern(conn, 1, [_tag(d, [("05a", 7, "Entfall", "GTAB"), ("05a", 1, "Entfall", "SPA")])],
                  datetime(2026, 12, 10, 15, 30))
    assert dsb.auswertung(conn, 1, d, d)["klassen"]["05a"]["ausfall"] == 1
    st = [s for k in dsb.meldung_v2(conn, 1, d, d)["klassen"] if k["name"] == "05a" for s in k["tage"][0]["stunden"]]
    assert st == [{"stunde": 1, "fach": "spanisch", "status": "ausfall"}]


@responses.activate
def test_dsb_client_html_plan_ohne_endung_und_diagnose():
    responses.get("https://mobileapi.dsbcontrol.de/authid", json="abcd-1234")
    responses.get("https://mobileapi.dsbcontrol.de/dsbtimetables", json=[
        {"Title": "V-Homepage heute", "Childs": [{"ConType": 6, "Detail": "https://light.dsbcontrol.de/x/1/"}]},
        {"Title": "Aushang", "Childs": [{"ConType": 3, "Detail": "https://light.dsbcontrol.de/x/2/a.jpg"}]}])
    responses.get("https://light.dsbcontrol.de/x/1/", body=FIX)
    c = dsb.DsbClient("muster", "pw")
    assert c.seiten() == [FIX]
    assert "2 Pläne" in c.diagnose and "ConType 3" in c.diagnose and ".jpg" in c.diagnose
    assert "light.dsbcontrol.de/x" not in c.diagnose   # keine Adressen (enthalten Kennungen)


def test_abrufen_ohne_seiten_meldet_diagnose(conn, schule, key_file):
    class Leer(FakeClient):
        diagnose = "0 Pläne"
    assert dsb.abrufen(conn, 1, key_file, lambda u, p: Leer(u, p, [])) is False
    assert "0 Pläne" in conn.execute("select fehler from dsb_abruf").fetchone()[0]


def test_auswertung_zaehlt_klassenstunden(conn, schule):
    """Parallele Kurse einer Klasse in derselben Stunde (WPU-Band) zählen als eine Klassenstunde."""
    d = "2026-12-15"
    jahr = dsb.schuljahr(date(2026, 12, 15))
    conn.execute("insert into dsb_tag(school_id, datum, abgerufen_am, am_tag) values (1,?,?,1)", (d, d))
    conn.execute("insert or ignore into dsb_klasse(school_id, schuljahr, name, stufe) values (1,?,'10b',10),(1,?,'10c',10)",
                 (jahr, jahr))
    zeilen = [("10b", 1, "Vertretung", "WPU"), ("10b", 1, "Vertretung", "WPU"), ("10b", 1, "Vertretung", "WU AngChem"),
              ("10b", 2, "Vertretung", "WPU"), ("10b", 2, "Entfall", "WU AngChem"),
              ("10c", 1, "Vertretung", "WU AngChem")]
    conn.executemany("insert into dsb_eintrag(school_id, datum, klasse, stunde, art, fach) values (1,?,?,?,?,?)",
                     [(d, *z) for z in zeilen])
    conn.commit()
    k = dsb.auswertung(conn, 1, date(2026, 12, 1), date(2026, 12, 31))["klassen"]
    assert k["10b"]["ausfall_vertretung"] == 1 and k["10b"]["ausfall"] == 1   # Stunde 2: schwerste Kategorie
    assert k["10c"]["ausfall_vertretung"] == 1
