"""Meldung v2 mit Erfassungsart `plan`: Lanis-Klassen mit Stundenplan, jede Soll-Stunde mit Status.

Ein Tag wird nur gemeldet, wenn jede Stunde einen bekannten Status hat (Vertretungsplan abgerufen oder
ganztägiger Eintrag); sonst gilt er als nicht erfasst."""
from datetime import date, timedelta

from .dsb import FAECHER, schuljahr, stufe
from .status import MANUELL_SQL, Lesson, _context, day_lessons, manuell_am

BETREUUNG = ("betreuung", "aufsicht")
KEIN_AUSFALL = ("raum", "verleg", "tausch", "vorzieh", "klausur")
# Fächer der Instanz (faecher.FAECHER) → Fächerliste des Meldeformats (dsb.FAECHER)
FACH_V2 = {"powi": "politik_wirtschaft", "religion_ev": "religion", "religion_kath": "religion",
           "chinesisch": "weitere_sprache", "wahlunterricht": "wahlpflicht"}


def fach_v2(fach_key: str) -> str:
    f = FACH_V2.get(fach_key, fach_key)
    return f if f in FAECHER else "sonstiges"


VERTRETUNG = ("vertretung", "statt-vertretung", "sondereinsatz")
AUSFALL = ("entfall", "fällt aus", "faellt aus", "ausfall", "freisetzung", "eigenverantwort", "eva", "aufgaben")


def _aus_art(g: str) -> str | None:
    """Kategorie aus der Art des Vertretungsplans, unabhängig von der Anzeige-Einstellung der Vertretungsarten
    (dort darf z. B. „Vertretung“ als Ausfall zählen; gemeldet wird trotzdem ausfall_vertretung)."""
    if any(b in g for b in BETREUUNG):
        return "ausfall_betreuung"
    if g.startswith(KEIN_AUSFALL):
        return "ausfall_vertretung" if "(vertreter" in g else "stattgefunden"
    if g.startswith(VERTRETUNG):
        return "ausfall_vertretung"
    if g.startswith(AUSFALL):
        return "ausfall"
    return None


def status_v2(l: Lesson) -> str | None:
    """Status der Instanz → Kategorie des Meldeformats; None = unbekannt."""
    if l.status in ("stattgefunden", "gefehlt"):
        return "stattgefunden"
    if l.status == "unbekannt":
        return None
    if l.art_ungeprueft:
        return "unklar"
    g = l.grund.lower().strip()
    if l.quelle == "vp" and (k := _aus_art(g)):
        return k
    if l.status == "ausgefallen":
        return "ausfall_betreuung" if any(b in g for b in BETREUUNG) else "ausfall"
    return "ausfall_betreuung" if any(b in g for b in BETREUUNG) else "ausfall_vertretung"


def plan_klassen(conn, school_id: int):
    """Klassen mit Stundenplan; `manuell` = jetzt von Hand erfasst (Ausfälle von Hand gemeldet)."""
    return conn.execute(f"""select id, name, {MANUELL_SQL.format(k="k.id")} as manuell from klasse k where school_id=?
                           and exists (select 1 from plan_version v where v.klasse_id=k.id) order by name""",
                        (school_id,)).fetchall()


def klassen_tage(conn, klasse_id: int, von: date, bis: date, erfassung: str | None = None) -> dict[str, list[dict]]:
    """Datum → Stunden im Format v2; nur vollständig bekannte Tage. Mit `erfassung` nur Tage dieser Erfassungsart
    (nach einem Wechsel „Von Hand“ ↔ Lanis gehören die Tage davor zur alten Art)."""
    ctx = _context(conn, klasse_id)
    out, d = {}, von
    while d <= bis:
        if erfassung is not None and manuell_am(ctx, d) != (erfassung == "manuell"):
            d += timedelta(days=1)
            continue
        stunden = []
        for l in day_lessons(conn, klasse_id, d, ctx=ctx):
            s = status_v2(l)
            if s is None or (l.vorab and d < bis):  # vergangener Tag nur mit Plan vom Tag selbst
                stunden = None
                break
            stunden.append({"stunde": l.stunde, "fach": fach_v2(l.fach_key), "status": s})
        if stunden:
            out[d.isoformat()] = stunden
        d += timedelta(days=1)
    return out


def meldung(conn, school_id: int, von: date, bis: date, namen: dict[str, str] | None = None,
            erfassung: str = "plan") -> dict:
    """Meldung `plan` (Klassen mit Lanis-Vertretungsplan) oder `manuell` (Ausfälle von Hand; nicht Gemeldetes
    zählt als stattgefunden). `namen` bildet Klassennamen auf die Schreibweise des DSB-Plans ab (9a → 09a)."""
    from .tracker import schule_v2
    s = conn.execute("select * from school where id=?", (school_id,)).fetchone()
    inst = conn.execute("select value from setting where key='instance_id'").fetchone()
    jahr = schuljahr(von)
    klassen = []
    for k in plan_klassen(conn, school_id):
        tage = {d: st for d, st in klassen_tage(conn, k["id"], von, bis, erfassung).items()
                if schuljahr(date.fromisoformat(d)) == jahr}
        if not tage:
            continue
        name = (namen or {}).get(k["name"], k["name"])
        klassen.append({"name": name, "stufe": stufe(name), "schuljahr": jahr,
                        "tage": [{"datum": d, "stunden": st} for d, st in sorted(tage.items())]})
    return {"schema": 2, "instanz": inst[0] if inst else None, "erfassung": erfassung,
            "schule": schule_v2(s), "klassen": klassen}
