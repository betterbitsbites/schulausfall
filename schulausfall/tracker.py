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


def _basis_der_anmeldung(conn, s) -> str:
    """Tracker-Adresse, aber nur wenn sie die der Anmeldung ist: das Token geht nie an einen anderen Server."""
    url = _basis(conn)
    if (s["tracker_url"] or "").rstrip("/") != url:
        raise TrackerFehler(f"Tracker-Adresse geändert (angemeldet bei {s['tracker_url'] or 'unbekannt'}). "
                            "Bitte die Anmeldung entfernen und neu anmelden.")
    return url


def _token(s, key_file: str) -> str:
    return crypto.decrypt(s["tracker_token_enc"], key_file)


def _abgewiesen(r: requests.Response) -> tuple[str, str]:
    """401/403 des Trackers -> (Status, Grund für den Stopp). 403 „schule“/„instanz“: Anmeldung passt nicht mehr."""
    if r.status_code == 401:
        return "Token ungültig", "Token ungültig"
    try:
        f = r.json().get("fehler")
    except (ValueError, AttributeError):
        f = None
    if f in ("schule", "instanz"):
        return "Anmeldung passt nicht", "Schule oder Instanz passt nicht zur Anmeldung – bitte neu anmelden"
    return "gesperrt", "vom Tracker gesperrt"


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
                     "tracker_gestoppt=null, tracker_url=?, tracker_bestaetigt=?, tracker_bestaetigung_noetig=0 where id=?",
                     (instanz, crypto.encrypt(token, key_file), d.get("status", "wartend"), url,
                      0 if d.get("bestaetigung_gesendet") else None, school_id))


def bestaetigung_anfordern(conn, school_id: int, key_file: str, session=None) -> str:
    """Bestätigungsmail beim Tracker erneut anfordern; Rückgabe: Text für die Seite."""
    s = conn.execute("select * from school where id=?", (school_id,)).fetchone()
    url = _basis_der_anmeldung(conn, s)
    try:
        r = (session or requests).post(f"{url}/api/v2/bestaetigung", timeout=TIMEOUT,
                                       headers={"Authorization": f"Bearer {_token(s, key_file)}"})
    except requests.RequestException as e:
        raise TrackerFehler(f"Tracker nicht erreichbar ({type(e).__name__})") from None
    if r.status_code == 200:
        with conn:
            conn.execute("update school set tracker_bestaetigt=0 where id=? and tracker_bestaetigt is null", (school_id,))
        return "Bestätigungsmail gesendet. Bitte den Link in der Mail öffnen."
    if r.status_code == 404:
        raise TrackerFehler("Dieser Tracker kennt keine E-Mail-Bestätigung.")
    raise TrackerFehler(f"Nicht gesendet: {_fehlertext(r)}")


def status_abfragen(conn, school_id: int, key_file: str, session=None) -> str:
    s = conn.execute("select * from school where id=?", (school_id,)).fetchone()
    if not s["tracker_token_enc"]:
        return "nicht angemeldet"
    try:
        url = _basis_der_anmeldung(conn, s)
    except TrackerFehler:
        return "Adresse geändert"
    http = session or requests
    try:
        r = http.get(f"{url}/api/v2/status", timeout=TIMEOUT,
                     headers={"Authorization": f"Bearer {_token(s, key_file)}"})
    except requests.RequestException:
        return s["tracker_status"] or "unbekannt"
    gestoppt = None
    bestaetigt, noetig = s["tracker_bestaetigt"], s["tracker_bestaetigung_noetig"]
    if r.status_code == 200:
        try:
            d = r.json()
            status = str(d.get("status", "unbekannt"))
            if "kontakt_bestaetigt" in d:  # ältere Tracker ohne E-Mail-Bestätigung liefern das nicht
                bestaetigt = 1 if d["kontakt_bestaetigt"] else (0 if d.get("bestaetigung_moeglich") else None)
                noetig = 1 if d.get("bestaetigung_noetig") else 0
        except (ValueError, AttributeError):
            return s["tracker_status"] or "unbekannt"
    elif r.status_code in (401, 403):
        status, gestoppt = _abgewiesen(r)
    else:
        return s["tracker_status"] or "unbekannt"
    with conn:
        conn.execute("update school set tracker_status=?, tracker_bestaetigt=?, tracker_bestaetigung_noetig=? where id=?",
                     (status, bestaetigt, noetig, school_id))
        if gestoppt:
            conn.execute("update school set tracker_gestoppt=? where id=?", (gestoppt, school_id))
    return status


def zugang_schluessel(schulnummer: str, benutzer: str) -> str:
    """Nicht umkehrbarer Schlüssel eines Lanis-Zugangs für den Abgleich (#10); nie der Benutzername selbst."""
    import hashlib
    return hashlib.sha256(f"{str(schulnummer).strip()}:{benutzer.strip().lower()}".encode()).hexdigest()


def zugaenge_abgleichen(conn, school_id: int, key_file: str, session=None) -> int | None:
    """Lanis-Zugänge der Schule mit dem Tracker abgleichen; markiert doppelt genutzte (student.lanis_doppelt).
    Nur bei angemeldeter Schule mit eingeschaltetem Senden. Rückgabe: Anzahl doppelter oder None (nicht abgeglichen)."""
    s = conn.execute("select * from school where id=?", (school_id,)).fetchone()
    if not s or not s["tracker_token_enc"] or not s["tracker_zustimmung"] or s["tracker_gestoppt"]:
        return None
    try:
        url = _basis_der_anmeldung(conn, s)
        token = _token(s, key_file)
    except Exception:  # Adresse geändert, Entschlüsselung: nichts senden
        return None
    kinder = conn.execute("""select st.id, st.lanis_user from student st join klasse k on k.id=st.klasse_id
                             where k.school_id=? and st.lanis_user is not null and st.lanis_user<>''""",
                          (school_id,)).fetchall()
    schluessel = {st["id"]: zugang_schluessel(s["lanis_school_id"], st["lanis_user"]) for st in kinder}
    try:
        r = (session or requests).post(f"{url}/api/v2/zugang", timeout=10,
                                       json={"zugaenge": sorted(set(schluessel.values()))},
                                       headers={"Authorization": f"Bearer {token}"})
        doppelt = set(r.json()["doppelt"]) if r.status_code == 200 else None
    except Exception as e:  # Netz, ältere Tracker ohne Abgleich (404): Hinweis unverändert lassen
        log.info("Zugangsabgleich Schule %s: %s", school_id, type(e).__name__)
        return None
    if doppelt is None or not isinstance(doppelt, set):
        return None
    heute = date.today().isoformat()
    with conn:
        for sid, k in schluessel.items():
            conn.execute("update student set lanis_doppelt=? where id=?", (heute if k in doppelt else None, sid))
    return sum(1 for k in schluessel.values() if k in doppelt)


def _von(heute: date) -> date:
    sj_beginn = date(heute.year if heute.month >= 8 else heute.year - 1, 8, 1)
    return max(heute - timedelta(days=RUECKWIRKEND), sj_beginn)


def _instanz(conn, school_id: int) -> str | None:
    return conn.execute("select tracker_instanz from school where id=?", (school_id,)).fetchone()[0]


def meldung(conn, school_id: int, heute: date) -> dict:
    """Vertretungsplan der ganzen Schule (DSB), Erfassungsart vp."""
    from .dsb import meldung_v2
    m = meldung_v2(conn, school_id, _von(heute), heute)
    m["instanz"] = _instanz(conn, school_id)
    return vertragsgemaess(m)


_STUFE_BUCHSTABE = re.compile(r"0*(\d{1,2})([A-Za-z])")


def klassenname_v2(name: str) -> str:
    """Einheitliche Schreibweise für den Tracker: Stufe zweistellig, Buchstabe klein („9a“, „9A“, „09a“ → „09a“).
    Andere Namen („Q1“, „R7“, „05/1“) bleiben, wie sie sind. So zählt eine Klasse nie unter zwei Namen (#5)."""
    name = name.strip()
    m = _STUFE_BUCHSTABE.fullmatch(name)
    return f"{int(m[1]):02d}{m[2].lower()}" if m and 1 <= int(m[1]) <= 13 else name


def meldungen(conn, school_id: int, heute: date, vorschau: bool = False) -> list[dict]:
    """Alle Meldungen einer Schule: vp (DSB), plan (Lanis-Klassen mit Stundenplan) und manuell
    (Stundenplan von Hand, Ausfälle angetippt).

    Alle Klassennamen werden vereinheitlicht (9a → 09a, `klassenname_v2`). Klassentage, die die
    plan-Meldung abdeckt, fehlen in der vp-Meldung, denn beim Tracker ersetzt je Instanz, Klasse und Tag
    die zuletzt angenommene Meldung die vorige; ihre vp-Einträge gehen stattdessen in den plan-Tag ein
    (ein Ausfall in einem Kurs, den der Stundenplan des Kindes nicht enthält, zählt so trotzdem).
    plan und manuell nur mit eigener Zustimmung (`tracker_zustimmung_plan`), außer für die Vorschau."""
    from . import meldung_plan
    s = conn.execute("select dsb_user, tracker_zustimmung_plan from school where id=?", (school_id,)).fetchone()
    vp = meldung(conn, school_id, heute) if s["dsb_user"] else None
    eigene = []
    for erfassung in ("plan", "manuell"):
        m = meldung_plan.meldung(conn, school_id, _von(heute), heute, None, erfassung)
        m["instanz"] = _instanz(conn, school_id)
        if not (vorschau or s["tracker_zustimmung_plan"]):
            m["klassen"] = []
        eigene.append(vertragsgemaess(m))
    out = []
    if vp:
        tage = {(k["name"], t["datum"]): t for m in eigene for k in m["klassen"] for t in k["tage"]}
        for k in vp["klassen"]:
            bleiben = []
            for t in k["tage"]:
                et = tage.get((k["name"], t["datum"]))
                if et is None:
                    bleiben.append(t)
                else:
                    et["stunden"] += t["stunden"]
            k["tage"] = bleiben
        out.append(vp)
        eigene = [vertragsgemaess(m) for m in eigene]
    return out + [m for m in eigene if m["klassen"]]


def vertragsgemaess(m: dict) -> dict:
    """Werte außerhalb des Meldeformats entfernen, damit nicht die ganze Meldung abgelehnt wird:
    Klassennamen außerhalb des Musters, Stunden außer 1–12, gleiche Einträge; höchstens 40 je Tag."""
    kv = m.get("klassenverzeichnis")
    if kv:
        kv["klassen"] = list(dict.fromkeys(klassenname_v2(n) for n in kv["klassen"] if _KLASSENNAME.fullmatch(klassenname_v2(n))))
    zusammen: dict[str, dict] = {}  # gleiche Klasse unter zwei Schreibweisen: Tage zusammenführen
    for k in m["klassen"]:
        name = klassenname_v2(k["name"])
        if not _KLASSENNAME.fullmatch(name):
            continue
        if name not in zusammen:
            zusammen[name] = dict(k, name=name, tage=[dict(t, stunden=list(t["stunden"])) for t in k["tage"]])
            continue
        tage = {t["datum"]: t for t in zusammen[name]["tage"]}
        for t in k["tage"]:
            if t["datum"] in tage:
                tage[t["datum"]]["stunden"] += t["stunden"]
            else:
                zusammen[name]["tage"].append(dict(t, stunden=list(t["stunden"])))
    m["klassen"] = list(zusammen.values())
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
        "select id from school s where tracker_token_enc is not null and tracker_zustimmung is not null "
        "and tracker_gestoppt is null and (dsb_user is not null or exists (select 1 from klasse k "
        "join plan_version v on v.klasse_id = k.id where k.school_id = s.id)) order by id")]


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
        url = _basis_der_anmeldung(conn, s)
        liste = meldungen(conn, school_id, heute)
        token = _token(s, key_file)
    except TrackerFehler as e:
        _protokoll(conn, school_id, False, fehler=str(e))
        return False
    except Exception as e:  # Entschlüsselung, Daten: nie den Token oder Details in den Text
        _protokoll(conn, school_id, False, fehler=f"nicht gesendet ({type(e).__name__})")
        log.warning("Tracker Schule %s: %s", school_id, type(e).__name__)
        return False
    http = session or requests
    angenommen, abgelehnt, fehler = 0, [], []
    for m in liste:
        try:
            r = http.post(f"{url}/api/v2/meldung", json=m, timeout=TIMEOUT,
                          headers={"Authorization": f"Bearer {token}"})
        except Exception as e:  # Netz: nie den Token oder Details in den Text
            fehler.append(f"nicht gesendet ({type(e).__name__})")
            log.warning("Tracker Schule %s: %s", school_id, type(e).__name__)
            break
        if r.status_code != 200:
            fehler.append(f"{m['erfassung']}: {_fehlertext(r)}")
            if r.status_code in (401, 403):
                status, grund = _abgewiesen(r)
                with conn:
                    conn.execute("update school set tracker_gestoppt=?, tracker_status=? where id=?",
                                 (grund, status, school_id))
            if r.status_code == 400:
                continue  # nur diese Meldung fehlerhaft: die übrigen trotzdem senden
            break
        try:
            d = r.json()
            angenommen += int(d.get("angenommen") or 0)
            abgelehnt += list(d.get("abgelehnt") or [])
        except (ValueError, TypeError, AttributeError):
            fehler.append(f"{m['erfassung']}: unerwartete Antwort des Trackers")
    text = "; ".join(fehler + [f"{a.get('klasse')} {a.get('datum')}: {a.get('grund')}" for a in abgelehnt[:5]])
    _protokoll(conn, school_id, not fehler, angenommen if angenommen or not fehler else None,
               len(abgelehnt), text or None)
    return not fehler
