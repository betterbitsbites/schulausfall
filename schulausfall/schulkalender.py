"""Lanis-Schulkalender: bewegliche Ferientage/Ferien (schulfrei) und Pädagogische Tage (Ausfall der ganzen Schule).

Konferenzen und Termine mit Uhrzeit (außer mehrtägigen Ferien) werden nicht übernommen."""
import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from . import crypto
from .lanis import LanisClient

log = logging.getLogger(__name__)
# schulfrei nur, wenn der Titel damit beginnt (Sommerferien, beweglicher Ferientag, unterrichtsfreier Tag …)
SCHULFREI = re.compile(r"^(\w*ferien|bewegliche[rn]? ferientag|ferientag|unterrichtsfrei\w*|schulfrei)\b")
AUSFALL = ("pädagogischer tag", "päd. tag", "paedagogischer tag")
NIE = ("konferenz", "schultag", "betreuung", "spiele", "ab der", "anschließend", "gottesdienst", "nach den", "vor den")


@dataclass
class Termin:
    titel: str
    von: date
    bis: date
    ganztags: bool


def termine(raw: str) -> list[Termin]:
    daten = json.loads(raw)
    if not isinstance(daten, list):
        raise ValueError("Kalender: keine Liste")
    out = []
    for e in daten:
        try:
            ganz = str(e.get("allDay")).lower() == "true"
            a = datetime.fromisoformat(str(e["start"])).date()
            b = datetime.fromisoformat(str(e["end"])).date()
            if ganz and b > a:
                b -= timedelta(days=1)  # Ende bei ganztägigen Terminen exklusiv
            out.append(Termin(" ".join(str(e.get("title") or "").split()), a, max(a, b), ganz))
        except (KeyError, ValueError, TypeError):
            continue
    return out


def klassifiziere(t: Termin) -> str | None:
    low = t.titel.lower()
    if not t.ganztags and not ("ferien" in low and (t.bis - t.von).days >= 1):
        return None  # Konferenzen, Zeugnisausgabe usw. mit Uhrzeit
    if any(w in low for w in NIE):
        return None
    if any(w in low for w in AUSFALL):
        return "ausfall"
    return "schulfrei" if SCHULFREI.match(low) else None


def sync_schulkalender(conn, school_id: int, key_file: str, client_factory=LanisClient, heute: date | None = None) -> int:
    """Ersetzt die Lanis-Einträge der Schule im laufenden Schuljahr. Rückgabe: Anzahl übernommener Termine."""
    heute = heute or date.today()
    cred = conn.execute("""select s.lanis_user, s.lanis_password_enc, sc.lanis_school_id, sc.bundesland
                           from student s join klasse k on k.id=s.klasse_id join school sc on sc.id=k.school_id
                           where sc.id=? and s.fetch_enabled=1 and s.lanis_user is not null
                             and s.lanis_password_enc is not null order by s.id limit 1""", (school_id,)).fetchone()
    if cred is None:
        return 0
    y = heute.year if heute.month >= 8 else heute.year - 1
    von, bis = date(y, 8, 1), date(y + 1, 7, 31)
    client = client_factory(cred["lanis_school_id"], cred["lanis_user"],
                            crypto.decrypt(cred["lanis_password_enc"], key_file))
    try:
        client.login()
        raw = client.get_kalender_json(von.isoformat(), bis.isoformat())
    finally:
        client.logout()
    try:
        ts = [(t, klassifiziere(t)) for t in termine(raw)]
    except ValueError:
        log.warning("Lanis-Kalender Schule %s nicht lesbar", school_id)
        return 0
    if not ts:  # leere Antwort (abgelaufene Sitzung o. ä.): Bestehendes behalten
        return 0
    ts = [(t, k) for t, k in ts if k and t.bis >= von and t.von <= bis]
    fenster = (school_id, von.isoformat(), bis.isoformat())
    with conn:  # nur das laufende Schuljahr ersetzen; Vorjahre bleiben für die Statistik
        conn.execute("delete from holiday where school_id=? and quelle='lanis' and datum_bis>=? and datum_von<=?", fenster)
        conn.execute("""delete from manual_entry where scope='schule' and school_id=? and quelle='lanis'
                        and datum_bis>=? and datum_von<=?""", fenster)
        for t, k in ts:
            if k == "schulfrei":
                conn.execute("""insert into holiday(bundesland, school_id, datum_von, datum_bis, name, quelle)
                                values (?,?,?,?,?,'lanis')""",
                             (cred["bundesland"], school_id, t.von.isoformat(), t.bis.isoformat(), t.titel))
            else:
                conn.execute("""insert into manual_entry(scope, school_id, datum_von, datum_bis, art, grund, notiz, quelle)
                                values ('schule',?,?,?,'ausfall',?,'aus dem Lanis-Schulkalender','lanis')""",
                             (school_id, t.von.isoformat(), t.bis.isoformat(), t.titel))
    return len(ts)


def sync_all(conn, key_file: str) -> None:
    for (sid,) in conn.execute("select id from school").fetchall():
        try:
            n = sync_schulkalender(conn, sid, key_file)
            log.info("Lanis-Kalender Schule %s: %s Termine", sid, n)
        except Exception as e:
            log.warning("Lanis-Kalender Schule %s: %s", sid, type(e).__name__)
