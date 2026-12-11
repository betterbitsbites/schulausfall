"""Senden an den schulausfall-tracker (Meldeformat v2). Eine Anmeldung je Schule."""
import logging
import re
from datetime import date, datetime, timedelta

import requests

from . import crypto

log = logging.getLogger(__name__)

TIMEOUT = 30
RUECKWIRKEND = 14
_KLASSENNAME = re.compile(r"[A-Za-z0-9/ ._-]{1,10}")
MAX_STUNDEN = 40
SCHULFORMEN = ("grundschule", "hauptschule", "realschule", "gymnasium", "gesamtschule",
               "oberschule", "foerderschule", "berufliche_schule", "sonstige")


class TrackerFehler(Exception):
    pass


def _setting(conn, key: str) -> str | None:
    row = conn.execute("select value from setting where key=?", (key,)).fetchone()
    return row[0] if row and row[0] else None


def _schulform(text: str | None) -> str:
    t = (text or "").lower().replace("ö", "oe").replace("ü", "ue").replace("ä", "ae").strip()
    t = t.replace(" ", "_")
    if t in SCHULFORMEN:
        return t
    if t.endswith("gesamtschule") and "_" in t and t.count("_") == 1:
        return "gesamtschule"  # z. B. „Integrierte Gesamtschule“
    return "sonstige"


def schule_v2(s) -> dict:
    return {"kennung": s["lanis_school_id"], "name": s["name"], "bundesland": f"DE-{s['bundesland']}",
            "kreis": s["kreis"], "schulform": _schulform(s["schulform"])}


def pflichtangaben_fehlen(s) -> list[str]:
    fehlt = []
    if not s["lanis_school_id"]:
        fehlt.append("Schulnummer")
    if not s["kreis"]:
        fehlt.append("Kreis")
    if not s["schulform"]:
        fehlt.append("Schulform")
    return fehlt


def _basis(conn) -> str:
    url = _setting(conn, "tracker_url")
    if not url:
        raise TrackerFehler("Keine Tracker-Adresse eingestellt.")
    return url.rstrip("/")


def _token(s, key_file: str) -> str:
    return crypto.decrypt(s["tracker_token_enc"], key_file)


def _fehlertext(r: requests.Response) -> str:
    try:
        f = r.json().get("fehler")
    except ValueError:
        f = None
    if isinstance(f, list):
        f = "; ".join(str(x) for x in f[:5])
    return f"HTTP {r.status_code}" + (f": {f}" if f else "")


def anmelden(conn, school_id: int, key_file: str, session=None) -> None:
    s = conn.execute("select * from school where id=?", (school_id,)).fetchone()
    if s["tracker_token_enc"]:
        raise TrackerFehler("Die Schule ist bereits angemeldet. Erst die Anmeldung entfernen.")
    fehlt = pflichtangaben_fehlen(s)
    if fehlt:
        raise TrackerFehler("Es fehlt: " + ", ".join(fehlt))
    url = _basis(conn)
    http = session or requests
    try:
        r = http.post(f"{url}/api/v2/anmeldung", timeout=TIMEOUT,
                      json={"schule": schule_v2(s), "kontakt": _setting(conn, "tracker_kontakt") or ""})
    except requests.RequestException as e:
        raise TrackerFehler(f"Tracker nicht erreichbar ({type(e).__name__})") from None
    if r.status_code != 201:
        raise TrackerFehler(_fehlertext(r))
    try:
        d = r.json()
        instanz, token = str(d["instanz"]), str(d["token"])
    except (ValueError, KeyError, TypeError):
        raise TrackerFehler("Unerwartete Antwort des Trackers (stimmt die Adresse?)") from None
    with conn:
        conn.execute("update school set tracker_instanz=?, tracker_token_enc=?, tracker_status=?, "
                     "tracker_gestoppt=null where id=?",
                     (instanz, crypto.encrypt(token, key_file), d.get("status", "wartend"), school_id))


def status_abfragen(conn, school_id: int, key_file: str, session=None) -> str:
    s = conn.execute("select * from school where id=?", (school_id,)).fetchone()
    if not s["tracker_token_enc"]:
        return "nicht angemeldet"
    http = session or requests
    try:
        r = http.get(f"{_basis(conn)}/api/v2/status", timeout=TIMEOUT,
                     headers={"Authorization": f"Bearer {_token(s, key_file)}"})
    except requests.RequestException:
        return s["tracker_status"] or "unbekannt"
    gestoppt = None
    if r.status_code == 200:
        try:
            status = str(r.json().get("status", "unbekannt"))
        except (ValueError, AttributeError):
            return s["tracker_status"] or "unbekannt"
    elif r.status_code == 401:
        status = gestoppt = "Token ungültig"
    elif r.status_code == 403:
        status, gestoppt = "gesperrt", "vom Tracker gesperrt"
    else:
        return s["tracker_status"] or "unbekannt"
    with conn:
        conn.execute("update school set tracker_status=? where id=?", (status, school_id))
        if gestoppt:
            conn.execute("update school set tracker_gestoppt=? where id=?", (gestoppt, school_id))
    return status


def meldung(conn, school_id: int, heute: date) -> dict:
    from .dsb import meldung_v2
    sj_beginn = date(heute.year if heute.month >= 8 else heute.year - 1, 8, 1)
    von = max(heute - timedelta(days=RUECKWIRKEND), sj_beginn)
    m = meldung_v2(conn, school_id, von, heute)
    m["instanz"] = conn.execute("select tracker_instanz from school where id=?", (school_id,)).fetchone()[0]
    return vertragsgemaess(m)


def vertragsgemaess(m: dict) -> dict:
    """Werte außerhalb des Meldeformats entfernen, damit nicht die ganze Meldung abgelehnt wird:
    Klassennamen außerhalb des Musters, Stunden außer 1–12, gleiche Einträge; höchstens 40 je Tag."""
    kv = m.get("klassenverzeichnis")
    if kv:
        kv["klassen"] = [n for n in kv["klassen"] if _KLASSENNAME.fullmatch(n)]
    m["klassen"] = [k for k in m["klassen"] if _KLASSENNAME.fullmatch(k["name"])]
    for k in m["klassen"]:
        for t in k["tage"]:
            gesehen, stunden = set(), []
            for st in t["stunden"]:
                schluessel = (st["stunde"], st["fach"], st["status"])
                if 1 <= st["stunde"] <= 12 and schluessel not in gesehen:
                    gesehen.add(schluessel)
                    stunden.append(st)
            t["stunden"] = stunden[:MAX_STUNDEN]
    return m


def schulen_zum_senden(conn) -> list[int]:
    return [r[0] for r in conn.execute(
        "select id from school where tracker_token_enc is not null and tracker_zustimmung is not null "
        "and tracker_gestoppt is null and dsb_user is not null order by id")]


def _protokoll(conn, school_id: int, ok: bool, angenommen=None, abgelehnt=None, fehler=None) -> None:
    with conn:
        conn.execute("insert into tracker_sendung(school_id, zeit, ok, angenommen, abgelehnt, fehler) "
                     "values (?,?,?,?,?,?)", (school_id, datetime.now().isoformat(timespec="seconds"),
                                              int(ok), angenommen, abgelehnt, fehler))
        conn.execute("delete from tracker_sendung where school_id=? and id not in "
                     "(select id from tracker_sendung where school_id=? order by id desc limit 50)",
                     (school_id, school_id))


def senden(conn, school_id: int, key_file: str, heute: date, session=None) -> bool:
    """Letzte 14 Tage senden. Wirft nie; Ergebnis steht in tracker_sendung."""
    s = conn.execute("select * from school where id=?", (school_id,)).fetchone()
    if not s or not s["tracker_token_enc"] or not s["tracker_zustimmung"] or s["tracker_gestoppt"]:
        return False
    try:
        url = _basis(conn)
        m = meldung(conn, school_id, heute)
        http = session or requests
        r = http.post(f"{url}/api/v2/meldung", json=m, timeout=TIMEOUT,
                      headers={"Authorization": f"Bearer {_token(s, key_file)}"})
    except TrackerFehler as e:
        _protokoll(conn, school_id, False, fehler=str(e))
        return False
    except Exception as e:  # Netz, Entschlüsselung, Daten: nie den Token oder Details in den Text
        _protokoll(conn, school_id, False, fehler=f"nicht gesendet ({type(e).__name__})")
        log.warning("Tracker Schule %s: %s", school_id, type(e).__name__)
        return False
    if r.status_code == 200:
        d = r.json()
        _protokoll(conn, school_id, True, d.get("angenommen"), len(d.get("abgelehnt") or []),
                   "; ".join(f"{a.get('klasse')} {a.get('datum')}: {a.get('grund')}"
                             for a in (d.get("abgelehnt") or [])[:5]) or None)
        return True
    text = _fehlertext(r)
    _protokoll(conn, school_id, False, fehler=text)
    if r.status_code in (401, 403):
        grund = "Token ungültig" if r.status_code == 401 else "vom Tracker gesperrt"
        with conn:
            conn.execute("update school set tracker_gestoppt=?, tracker_status=? where id=?",
                         (grund, "Token ungültig" if r.status_code == 401 else "gesperrt", school_id))
    return False
