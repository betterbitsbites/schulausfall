"""DSBmobile: schulweite Erfassung von Ausfällen ohne Stundenplan (Meldeformat v2, Erfassungsart „vp“).

Ablauf: DsbClient holt die Untis-Seiten, dsb_parser liest sie, speichern() ersetzt je Tag die Einträge.
Kategorie (dsb_art) und einheitliches Fach (dsb_fach) werden erst beim Auswerten zugeordnet, damit
Korrekturen rückwirkend gelten. Ein Tag zählt nur, wenn am Tag selbst abgerufen wurde (dsb_tag)."""
import logging
import re
from datetime import date, datetime
from urllib.parse import quote, quote_plus

import requests

from . import crypto
from .dsb_parser import Seite, parse_seite, parse_seiten  # noqa: F401 (parse_seite für Aufrufer)

log = logging.getLogger(__name__)

KATEGORIEN = ("ausfall", "ausfall_vertretung", "ausfall_betreuung", "nicht_melden", "unklar")
MELDEN = ("ausfall", "ausfall_vertretung", "ausfall_betreuung", "unklar")
KATEGORIE_TEXT = {"ausfall": "Ausfall ohne Ersatz", "ausfall_vertretung": "Ausfall + Vertretung",
                  "ausfall_betreuung": "Ausfall + Betreuung", "nicht_melden": "zählt nicht (z. B. Raum, Klausur)",
                  "unklar": "unklar"}
FAECHER = ("deutsch", "englisch", "franzoesisch", "latein", "spanisch", "weitere_sprache", "mathematik", "physik",
           "chemie", "biologie", "nawi", "informatik", "geschichte", "erdkunde", "politik_wirtschaft", "religion",
           "ethik", "kunst", "musik", "darstellendes_spiel", "sport", "wahlpflicht", "klassenlehrerstunde",
           "foerderung", "ag", "sonstiges")
IGNORIEREN = "ignorieren"  # kein Unterricht im Sinne der Statistik (z. B. Ganztagsangebot): nie zählen, nie melden
_FACH_KUERZEL = {
    "D": "deutsch", "DE": "deutsch", "E": "englisch", "EN": "englisch", "F": "franzoesisch", "FR": "franzoesisch",
    "L": "latein", "LA": "latein", "SPA": "spanisch", "S": "spanisch", "IT": "weitere_sprache", "RU": "weitere_sprache",
    "M": "mathematik", "MA": "mathematik", "PH": "physik", "CH": "chemie", "B": "biologie", "BIO": "biologie",
    "NAWI": "nawi", "NW": "nawi", "INF": "informatik", "IF": "informatik", "INFO": "informatik", "G": "geschichte",
    "GE": "geschichte", "EK": "erdkunde", "ERD": "erdkunde", "GEO": "erdkunde", "POWI": "politik_wirtschaft",
    "PW": "politik_wirtschaft", "PO": "politik_wirtschaft", "WI": "politik_wirtschaft", "REV": "religion",
    "RKA": "religion", "RK": "religion", "ER": "religion", "KR": "religion", "REL": "religion", "ETHI": "ethik",
    "ETH": "ethik", "KU": "kunst", "MU": "musik", "DS": "darstellendes_spiel", "SPO": "sport", "SP": "sport",
    "WPU": "wahlpflicht", "WP": "wahlpflicht", "TUT": "klassenlehrerstunde", "KL": "klassenlehrerstunde",
    "KLS": "klassenlehrerstunde", "FOE": "foerderung", "FÖ": "foerderung", "AG": "ag",
    "GTAB": IGNORIEREN, "GTA": IGNORIEREN, "GT": IGNORIEREN,
}
_OBERSTUFE = {"E1": 11, "E2": 11, "Q1": 12, "Q2": 12, "Q3": 13, "Q4": 13}
_KLASSE = re.compile(r"^(\d{1,2})([a-zA-Z])$")


# --- Klassenverzeichnis ---------------------------------------------------------------

def stufe(name: str) -> int | None:
    """Jahrgangsstufe aus dem Klassennamen: „05a“ → 5, „Q2“ → 12, „E1a“ → 11, „R7“ → 7, „AG“ → None."""
    if name[:2].upper() in _OBERSTUFE:
        return _OBERSTUFE[name[:2].upper()]
    m = re.search(r"\d+", name)
    return int(m[0]) if m and 1 <= int(m[0]) <= 13 else None


def schuljahr(d: date) -> str:
    start = d.year if d.month >= 8 else d.year - 1
    return f"{start}/{str(start + 1)[2:]}"


def klassen_aktualisieren(conn, school_id: int, jahr: str, namen) -> None:
    """Gesehene Klassen eintragen; zu „08e“ auch „08a“–„08d“ (Lückenschluss, nur Stufe + Buchstabe).
    Andere Namen („R7“, „05/1“) so, wie sie erscheinen; Namen ohne Ziffer (z. B. „AG“) sind keine Klassen.
    Das Verzeichnis wächst nur."""
    neu: dict[str, tuple[int | None, int]] = {}
    for name in namen:
        if not re.search(r"\d", name):
            continue
        st = stufe(name)
        neu[name] = (st, 0)
        m = _KLASSE.match(name)
        if m:
            start = "a" if m[2].islower() else "A"
            for b in range(ord(start), ord(m[2])):
                neu.setdefault(f"{m[1]}{chr(b)}", (st, 1))
    with conn:
        for name, (st, ergaenzt) in neu.items():
            conn.execute("""insert into dsb_klasse(school_id, schuljahr, name, stufe, ergaenzt) values (?,?,?,?,?)
                            on conflict(school_id, schuljahr, name) do update set ergaenzt=min(ergaenzt, excluded.ergaenzt)""",
                         (school_id, jahr, name, st, ergaenzt))


# --- Fächer --------------------------------------------------------------------------

def fach_vorschlag(code: str) -> str:
    """Schulkürzel → einheitliches Fach. „071E04“, „Q1G_LK01“, „E1POWI02“, „G bili“ werden zerlegt."""
    c = code.strip().upper()
    if not c:
        return "sonstiges"
    if c.startswith("AG"):
        return "ag"
    c = re.split(r"[\s_]", c)[0]                      # „G BILI“, „Q1G_LK01“, „BIO_BILI“
    c = re.sub(r"^(?:\d+|[EQ][1-4])", "", c)          # Jahrgang/Stufe vorn: „071“, „061“, „Q1“, „E1“
    c = re.sub(r"\d+$", "", c)                        # Kursnummer hinten: „04“, „02“
    if c in _FACH_KUERZEL:
        return _FACH_KUERZEL[c]
    return "sonstiges"


# --- Speichern -----------------------------------------------------------------------

def speichern(conn, school_id: int, seiten: list[Seite], jetzt: datetime) -> None:
    """Je Tag ersetzt der neueste Abruf die Einträge. Arten, Fachkürzel und Klassen werden nachgetragen."""
    jetzt = jetzt.replace(microsecond=0)
    tage: dict[date, list[Seite]] = {}
    for s in seiten:
        tage.setdefault(s.datum, []).append(s)
    with conn:
        for datum, ss in tage.items():
            am_tag = datum == jetzt.date()
            alt = conn.execute("select am_tag from dsb_tag where school_id=? and datum=?",
                               (school_id, datum.isoformat())).fetchone()
            if datum < jetzt.date() and alt is not None and alt["am_tag"]:
                continue  # am Tag selbst erfasst – ein späterer Rest im Plan überschreibt das nicht
            conn.execute("delete from dsb_eintrag where school_id=? and datum=?", (school_id, datum.isoformat()))
            zeilen = [z for s in ss for z in s.zeilen]  # gleiche Zeilen = parallele Gruppen, nicht zusammenfassen
            conn.executemany("insert into dsb_eintrag(school_id, datum, klasse, stunde, art, fach) values (?,?,?,?,?,?)",
                             [(school_id, datum.isoformat(), z.klasse, z.stunde, z.art, z.fach) for z in zeilen])
            stand = max((s.stand for s in ss if s.stand), default=None)
            conn.execute("""insert into dsb_tag(school_id, datum, stand, abgerufen_am, am_tag) values (?,?,?,?,?)
                            on conflict(school_id, datum) do update set stand=excluded.stand,
                            abgerufen_am=excluded.abgerufen_am, am_tag=excluded.am_tag""",
                         (school_id, datum.isoformat(), stand.isoformat() if stand else None, jetzt.isoformat(),
                          int(am_tag)))
            for z in zeilen:
                conn.execute("insert or ignore into dsb_art(art, kategorie, geprueft) values (?, 'unklar', 0)", (z.art,))
                conn.execute("insert or ignore into dsb_fach(school_id, code, fach, geprueft) values (?,?,?,0)",
                             (school_id, z.fach, fach_vorschlag(z.fach)))
    for datum, ss in tage.items():
        klassen_aktualisieren(conn, school_id, schuljahr(datum),
                              [k for s in ss for k in s.betroffene] + [z.klasse for s in ss for z in s.zeilen])


# --- Abruf ---------------------------------------------------------------------------

class DsbClient:
    """Schnittstelle der DSBmobile-App (inoffiziell, wie pydsb): Anmeldung → Liste der Pläne → Seiten."""
    BASE = "https://mobileapi.dsbcontrol.de"
    TIMEOUT = 30

    def __init__(self, user: str, password: str, session: requests.Session | None = None):
        self.user, self.password = user, password
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = "schulausfall"

    def _authid(self) -> str:
        r = self.session.get(self.BASE + "/authid", timeout=self.TIMEOUT, params={
            "bundleid": "de.heinekingmedia.dsbmobile", "appversion": "35", "osversion": "22", "pushid": "",
            "user": self.user, "password": self.password})
        r.raise_for_status()
        token = r.json()
        if not token or not isinstance(token, str) or set(token) <= {"0", "-"}:
            raise RuntimeError("DSB-Anmeldung fehlgeschlagen (Benutzer oder Passwort falsch?)")
        return token

    def seiten(self) -> list[bytes]:
        """Alle HTML-Pläne (ConType 6 oder Adresse auf .htm/.html). `diagnose` beschreibt die Antwort ohne Adressen."""
        authid = self._authid()
        r = self.session.get(self.BASE + "/dsbtimetables", params={"authid": authid}, timeout=self.TIMEOUT)
        r.raise_for_status()
        daten = r.json()
        urls: list[str] = []
        arten: list[str] = []
        gruppen = daten if isinstance(daten, list) else []
        for g in gruppen:
            kinder = (g.get("Childs") if isinstance(g, dict) else None) or []
            for k in kinder:
                if not isinstance(k, dict):
                    continue
                d = k.get("Detail") if isinstance(k.get("Detail"), str) else ""
                endung = re.search(r"(\.[A-Za-z0-9]{2,5})$", d.split("?")[0])
                arten.append(f"ConType {k.get('ConType')} {endung[1] if endung else '(ohne Endung)'}")
                if d and (k.get("ConType") == 6 or re.search(r"\.html?$", d.split("?")[0], re.I)) and d not in urls:
                    urls.append(d)
        self.diagnose = (f"{len(gruppen)} Pläne: " + (", ".join(arten) or "keine Einträge")
                         if isinstance(daten, list) else f"unerwartete Antwort ({type(daten).__name__})")
        out = []
        for u in urls:
            p = self.session.get(u, timeout=self.TIMEOUT)
            p.raise_for_status()
            out.append(p.content)
        return out


def _schwaerzen(text: str, geheim: str | None) -> str:
    if not geheim:
        return text
    for g in {geheim, quote(geheim, safe=""), quote_plus(geheim)}:
        text = text.replace(g, "***")
    return text


def abrufen(conn, school_id: int, key_file: str, client_factory=DsbClient, jetzt: datetime | None = None) -> bool:
    """Alle Seiten der Schule abrufen und speichern. Wirft nie; Ergebnis steht in dsb_abruf."""
    jetzt = (jetzt or datetime.now()).replace(microsecond=0)
    passwort = None
    try:
        s = conn.execute("select dsb_user, dsb_password_enc from school where id=?", (school_id,)).fetchone()
        if s is None or not s["dsb_user"] or not s["dsb_password_enc"]:
            raise RuntimeError("Kein DSB-Zugang hinterlegt")
        passwort = crypto.decrypt(s["dsb_password_enc"], key_file)
        client = client_factory(s["dsb_user"], passwort)
        roh = client.seiten()
        seiten = []
        for html in roh:
            try:
                seiten.extend(parse_seiten(html))
            except ValueError:
                continue  # Bild- oder andere Pläne
        if not seiten:
            raise RuntimeError(f"Keine Untis-Vertretungsplanseiten gefunden ({len(roh)} Dateien; "
                               f"{getattr(client, 'diagnose', '')})")
        speichern(conn, school_id, seiten, jetzt)
        with conn:
            conn.execute("insert into dsb_abruf(school_id, zeit, ok, seiten) values (?,?,1,?)",
                         (school_id, jetzt.isoformat(), len(seiten)))
        log.info("DSB-Abruf Schule %s ok: %s Seiten", school_id, len(seiten))
        return True
    except Exception as e:  # noqa: BLE001 – Abruf darf den Scheduler nie stoppen
        fehler = _schwaerzen(f"{type(e).__name__}: {e}", passwort)[:500]
        log.warning("DSB-Abruf Schule %s fehlgeschlagen: %s", school_id, fehler)
        with conn:
            conn.execute("insert into dsb_abruf(school_id, zeit, ok, fehler) values (?,?,0,?)",
                         (school_id, jetzt.isoformat(), fehler))
        return False


def schulen_mit_dsb(conn) -> list[int]:
    return [r[0] for r in conn.execute(
        "select id from school where dsb_user is not null and dsb_password_enc is not null order by id")]


# --- Auswertung und Meldung ----------------------------------------------------------

_ABGEDECKT = "t.am_tag = 1"


def _eintraege(conn, school_id: int, von: date, bis: date):
    return conn.execute(f"""
        select e.datum, e.klasse, e.stunde, coalesce(a.kategorie, 'unklar') kategorie,
               coalesce(f.fach, 'sonstiges') fach
        from dsb_eintrag e join dsb_tag t on t.school_id=e.school_id and t.datum=e.datum
        left join dsb_art a on a.art=e.art
        left join dsb_fach f on f.school_id=e.school_id and f.code=e.fach
        where e.school_id=? and e.datum between ? and ? and {_ABGEDECKT}
          and coalesce(f.fach, '') <> '{IGNORIEREN}'
        order by e.datum, e.klasse, e.stunde""", (school_id, von.isoformat(), bis.isoformat())).fetchall()


def _abgedeckte_tage(conn, school_id: int, von: date, bis: date) -> list[str]:
    return [r[0] for r in conn.execute(
        f"select datum from dsb_tag t where school_id=? and datum between ? and ? and {_ABGEDECKT} order by datum",
        (school_id, von.isoformat(), bis.isoformat()))]


def _verzeichnis(conn, school_id: int, jahr: str):
    return conn.execute("""select name, stufe, ergaenzt from dsb_klasse where school_id=? and schuljahr=?
                           order by stufe is null, stufe, name""", (school_id, jahr)).fetchall()


# Mehrere Einträge einer Klasse in derselben Stunde: es zählt die schwerste Kategorie (wie im Tracker)
SCHWERE = ("ausfall", "ausfall_betreuung", "ausfall_vertretung", "unklar", "nicht_melden")


def auswertung(conn, school_id: int, von: date, bis: date) -> dict:
    """Klassenstunden je Klasse und Kategorie über abgedeckte Tage (Klassen aus dem Verzeichnis)."""
    klassen = {r["name"]: {"stufe": r["stufe"], "ergaenzt": bool(r["ergaenzt"]), **{k: 0 for k in KATEGORIEN}}
               for r in _verzeichnis(conn, school_id, schuljahr(von))}
    je_stunde: dict[tuple, list[str]] = {}
    for e in _eintraege(conn, school_id, von, bis):
        if e["klasse"] in klassen:
            je_stunde.setdefault((e["klasse"], e["datum"], e["stunde"]), []).append(e["kategorie"])
    for (klasse, _d, _s), kats in je_stunde.items():  # parallele Kurse einer Klasse = eine Klassenstunde
        klassen[klasse][next(k for k in SCHWERE if k in kats)] += 1
    return {"tage": len(_abgedeckte_tage(conn, school_id, von, bis)), "klassen": klassen}


def meldung_v2(conn, school_id: int, von: date, bis: date) -> dict:
    """Meldung im Format v2 (schulausfall-tracker/docs/meldeformat-v2.md). Nur ein Schuljahr (das von `von`)."""
    s = conn.execute("select * from school where id=?", (school_id,)).fetchone()
    jahr = schuljahr(von)
    inst = conn.execute("select value from setting where key='instance_id'").fetchone()
    tage = [d for d in _abgedeckte_tage(conn, school_id, von, bis) if schuljahr(date.fromisoformat(d)) == jahr]
    verz = _verzeichnis(conn, school_id, jahr)
    stunden: dict[tuple[str, str], list[dict]] = {}
    for e in _eintraege(conn, school_id, von, bis):
        if e["kategorie"] in MELDEN:
            stunden.setdefault((e["klasse"], e["datum"]), []).append(
                {"stunde": e["stunde"], "fach": e["fach"], "status": e["kategorie"]})
    from .tracker import schule_v2
    return {
        "schema": 2, "instanz": inst[0] if inst else None, "erfassung": "vp",
        "schule": schule_v2(s),
        "klassenverzeichnis": {"schuljahr": jahr, "klassen": [k["name"] for k in verz]},
        "klassen": [{"name": k["name"], "stufe": k["stufe"], "schuljahr": jahr,
                     "tage": [{"datum": d, "stunden": stunden.get((k["name"], d), [])} for d in tage]}
                    for k in verz],
    }
