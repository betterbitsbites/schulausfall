"""Status je Unterrichtsstunde – wird immer zur Laufzeit berechnet (Spec 5.1–5.6)."""
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from .faecher import norm_kurs, vorschlag
from .holidays import is_schulfrei
from .unterricht_parser import anwesenheit_text

Status = Literal["stattgefunden", "vertretung", "ausgefallen", "gefehlt", "unbekannt"]


@dataclass
class Lesson:
    datum: date
    stunde: int
    kurs: str
    fach_key: str
    status: Status
    grund: str = ""
    quelle: Literal["vp", "manuell", "lanis", "lanis_kalender", ""] = ""
    vorab: bool = False
    art_ungeprueft: bool = False
    ungemeldet: bool = False  # manuelle Klasse: nichts gemeldet -> gilt als stattgefunden


QUELLE_TEXT = {"vp": "Lanis", "manuell": "Eintrag", "lanis_kalender": "Lanis-Kalender",
               "lanis": "Lanis-Anwesenheit"}


def herkunft(l: Lesson) -> str:
    """Woher die Angabe zur Stunde stammt, kurz für die Anzeige in Klammern."""
    if l.ungemeldet:
        return "nichts gemeldet"
    if l.quelle:
        text = QUELLE_TEXT[l.quelle]
    elif l.status == "stattgefunden":
        text = "Lanis"  # Vertretungsplan abgerufen, kein Eintrag für die Stunde
    else:
        return ""
    return text + (", Vorabstand" if l.vorab else "")


def plan_version_for(conn, klasse_id: int, day: date):
    return conn.execute("""select * from plan_version where klasse_id=? and gueltig_ab<=?
                           order by gueltig_ab desc limit 1""", (klasse_id, day.isoformat())).fetchone()


def final_vp(conn, klasse_id: int, day: date):
    for relative in ("heute", "morgen"):
        d = conn.execute("""select d.id from vp_fetch f
                            join vp_day d on d.fetch_id = coalesce(f.same_as_fetch_id, f.id)
                            where f.klasse_id=? and f.ok=1 and d.day=? and d.relative=?
                            order by f.fetched_at desc, f.id desc limit 1""",
                         (klasse_id, day.isoformat(), relative)).fetchone()
        if d:
            return conn.execute("select * from vp_row where vp_day_id=?", (d["id"],)).fetchall(), relative
    return [], None


def _tracking_start(conn, klasse) -> date | None:
    if klasse["tracking_start"]:
        return date.fromisoformat(klasse["tracking_start"])
    first = conn.execute("select min(substr(fetched_at,1,10)) from vp_fetch where klasse_id=? and ok=1",
                         (klasse["id"],)).fetchone()[0]
    if first:
        return date.fromisoformat(first)
    angelegt = conn.execute("select min(substr(created_at,1,10)) from plan_version where klasse_id=?",
                            (klasse["id"],)).fetchone()[0]  # manuelle Klasse: ab Anlage des Plans
    return date.fromisoformat(angelegt) if angelegt else None


# Jetzt von Hand erfasst: letzter Wechsel (erfassung_wechsel), sonst abgeleitet – kein Abruf, kein Kind mit Lanis.
MANUELL_SQL = """coalesce((select w.art='manuell' from erfassung_wechsel w where w.klasse_id={k} order by w.ab desc limit 1),
    not exists (select 1 from vp_fetch f where f.klasse_id={k} and f.ok=1)
    and not exists (select 1 from student s where s.klasse_id={k} and s.lanis_user is not null and s.lanis_user<>'')
    and exists (select 1 from student s where s.klasse_id={k}))"""


def ist_manuell(conn, klasse_id: int) -> bool:
    """Klasse ohne Lanis (kein Abruf, kein Kind mit Lanis-Zugang): Ausfälle werden von Hand gemeldet."""
    return bool(conn.execute("select " + MANUELL_SQL.format(k="?"), (klasse_id,) * MANUELL_SQL.count("{k}")).fetchone()[0])


def wechsel_von(conn, klasse_id: int) -> list[tuple[date, str]]:
    return [(date.fromisoformat(r[0]), r[1]) for r in conn.execute(
        "select ab, art from erfassung_wechsel where klasse_id=? order by ab", (klasse_id,))]


def manuell_am(ctx: dict, day: date) -> bool:
    """War die Klasse an diesem Tag von Hand erfasst? Vor dem ersten Wechsel gilt das Gegenteil seiner Art
    (der erste Eintrag ist normalerweise der gespeicherte Anfang vom 01.01.0001)."""
    wechsel = ctx["wechsel"]
    if not wechsel:
        return ctx["manuell"]
    art = next((a for ab, a in reversed(wechsel) if ab <= day), None)
    if art is None:
        return wechsel[0][1] != "manuell"
    return art == "manuell"


def _schuljahr(d: date) -> str:
    j = d.year if d.month >= 8 else d.year - 1
    return f"{j}/{(j + 1) % 100:02d}"


def _art_kategorie(conn, art: str) -> tuple[str, bool]:
    row = conn.execute("select kategorie, geprueft from art_mapping where art=?", (art,)).fetchone()
    if row is None:
        with conn:
            conn.execute("insert or ignore into art_mapping(art, kategorie, geprueft) values (?, 'ausfall', 0)", (art,))
        return "ausfall", True
    return row["kategorie"], not row["geprueft"]


def _manual(conn, klasse, day: date, student_id: int | None):
    params = [day.isoformat(), day.isoformat(), klasse["school_id"], klasse["id"]]
    sql = """select * from manual_entry where datum_von<=? and datum_bis>=?
             and ((scope='schule' and school_id=?) or (scope='klasse' and klasse_id=?)"""
    if student_id is not None:
        sql += " or (scope='schueler' and student_id=?)"
        params.append(student_id)
    return conn.execute(sql + ") order by id", params).fetchall()


def _covers(e, stunde: int) -> bool:
    return (e["stunde_von"] is None or e["stunde_von"] <= stunde) and \
           (e["stunde_bis"] is None or stunde <= e["stunde_bis"])


def _context(conn, klasse_id: int) -> dict:
    klasse = conn.execute("select * from klasse where id=?", (klasse_id,)).fetchone()
    return {"klasse": klasse, "start": _tracking_start(conn, klasse), "manuell": ist_manuell(conn, klasse_id),
            "wechsel": wechsel_von(conn, klasse_id),
            "bl": conn.execute("select bundesland from school where id=?", (klasse["school_id"],)).fetchone()[0],
            "aliases": {r["kurs_norm"]: r["fach_key"] for r in conn.execute(
                "select kurs_norm, fach_key from course_alias where school_id=?", (klasse["school_id"],))}}


def _fach_von(kurs: str, aliases: dict) -> str:
    return aliases.get(norm_kurs(kurs)) or vorschlag(kurs)[0]


def _vp_passt(r, kurs: str, fach: str, stunde: int, tag_eintraege, aliases: dict) -> bool:
    """VP-Zeile gehört zur Stunde: gleicher Kursname, oder (z. B. VP 'E', Plan '071E04') gleiches Fach,
    das in dieser Stunde nur einmal im Klassenplan steht."""
    if not (r["stunde_von"] <= stunde <= r["stunde_bis"]):
        return False
    raw = r["fach"] or r["fach_alt"] or ""
    rn = norm_kurs(raw)
    if rn == norm_kurs(kurs):
        return True
    if not rn or rn in {norm_kurs(e["kurs"]) for e in tag_eintraege}:
        return False
    rf = _fach_von(raw, aliases)
    if rf == "sonstiges" or rf != fach:
        return False
    return sum(1 for e in tag_eintraege if e["stunde"] == stunde and _fach_von(e["kurs"], aliases) == fach) == 1


def _anderer_lehrer(r) -> bool:
    """Vertreter eingetragen und verschieden vom eigentlichen Lehrer -> Vertretung (z. B. Raumänderung mit anderem Lehrer)."""
    v, l = (r["vertretung"] or "").strip(), (r["lehrkraft"] or "").strip()
    return bool(v) and v != l


ABWESEND = ("entschuldigt", "fehl", "abwesend", "beurlaubt", "krank")


def _lanis_absences(conn, student_id: int, day: date) -> dict[str, list]:
    """Kurs -> Lanis-Einträge mit Abwesenheit (nur Schülersicht; 'anwesend', 'nicht erfasst' zählen nicht)."""
    out: dict[str, list] = {}
    for r in conn.execute("""select k.kurs, e.stunde_von, e.stunde_bis, e.anwesenheit from lanis_eintrag e
                             join lanis_kurs k on k.id=e.lanis_kurs_id
                             where k.student_id=? and e.datum=? and k.kurs is not null and e.anwesenheit is not null""",
                          (student_id, day.isoformat())):
        text = anwesenheit_text(r["anwesenheit"]) or ""
        if any(w in text.lower() for w in ABWESEND):
            out.setdefault(r["kurs"], []).append({"stunde_von": r["stunde_von"], "stunde_bis": r["stunde_bis"],
                                                  "anwesenheit": text})
    return out


def day_lessons(conn, klasse_id: int, day: date, student_id: int | None = None, ctx: dict | None = None) -> list[Lesson]:
    if day.weekday() > 4:
        return []
    ctx = ctx or _context(conn, klasse_id)
    klasse, start = ctx["klasse"], ctx["start"]
    if start is None or day < start:
        return []
    if is_schulfrei(conn, ctx["bl"], day, klasse["school_id"]):
        return []
    version = plan_version_for(conn, klasse_id, day)
    if version is None:
        return []
    entries = conn.execute("""select distinct stunde, kurs from plan_entry
                              where plan_version_id=? and wochentag=? order by stunde, kurs""",
                           (version["id"], day.weekday())).fetchall()
    tag_eintraege = entries
    if student_id is not None:
        belegt = {r[0] for r in conn.execute(
            "select kurs from enrollment where student_id=? and plan_version_id=?", (student_id, version["id"]))}
        entries = [e for e in entries if e["kurs"] in belegt]
    if not entries:
        return []

    vp_rows, relative = final_vp(conn, klasse_id, day)
    vp_rows = [r for r in vp_rows if klasse["name"] in (r["klassen"] or "").split(",")]
    manual = _manual(conn, klasse, day, student_id)
    lanis_fehlt = _lanis_absences(conn, student_id, day) if student_id is not None else {}
    aliases = ctx["aliases"]

    out = []
    for e in entries:
        stunde, kurs = e["stunde"], e["kurs"]
        n = norm_kurs(kurs)
        lesson = Lesson(day, stunde, kurs, aliases.get(n) or vorschlag(kurs)[0], "unbekannt",
                        vorab=(relative == "morgen"))
        vertretung = None
        for vp_hit in (r for r in vp_rows if _vp_passt(r, kurs, lesson.fach_key, stunde, tag_eintraege, aliases)):
            kategorie, ungeprueft = _art_kategorie(conn, vp_hit["art"] or "")
            if kategorie == "ausfall":  # eine Ausfall-Zeile gewinnt gegen Vertretungs-Zeilen
                lesson.status, lesson.grund, lesson.quelle = "ausgefallen", vp_hit["art"] or "", "vp"
                lesson.art_ungeprueft = ungeprueft
                break
            if vertretung is None and (kategorie == "vertretung" or _anderer_lehrer(vp_hit)):
                vertretung = vp_hit
        if lesson.status == "unbekannt":
            m_aus = next((m for m in manual if m["art"] == "ausfall" and _covers(m, stunde)
                          and m["kurs"] in (None, kurs)), None)
            m_fehlt = next((m for m in manual if m["art"] == "fehlt" and _covers(m, stunde)), None)
            if m_aus is not None:
                lesson.status, lesson.grund = "ausgefallen", m_aus["grund"]
                lesson.quelle = "lanis_kalender" if m_aus["quelle"] == "lanis" else "manuell"
            elif m_fehlt is not None:
                lesson.status, lesson.grund, lesson.quelle = "gefehlt", m_fehlt["grund"], "manuell"
            elif (l_fehlt := next((a for a in lanis_fehlt.get(kurs, []) if _covers(a, stunde)), None)) is not None:
                lesson.status, lesson.grund, lesson.quelle = "gefehlt", l_fehlt["anwesenheit"], "lanis"
            elif vertretung is not None:
                grund = vertretung["art"] or ""
                if _art_kategorie(conn, grund)[0] != "vertretung" and _anderer_lehrer(vertretung):
                    grund = f"{grund} (Vertreter {vertretung['vertretung'].strip()})".strip()
                lesson.status, lesson.grund, lesson.quelle = "vertretung", grund, "vp"
            elif relative is not None:
                lesson.status = "stattgefunden"
            elif manuell_am(ctx, day) and day <= date.today() and _schuljahr(day) == klasse["schuljahr"]:
                lesson.status, lesson.ungemeldet = "stattgefunden", True
        out.append(lesson)
    return out


def lessons_range(conn, klasse_id: int, von: date, bis: date, student_id: int | None = None) -> list[Lesson]:
    out, d = [], von
    ctx = _context(conn, klasse_id)
    while d <= bis:
        out.extend(day_lessons(conn, klasse_id, d, student_id, ctx))
        d += timedelta(days=1)
    return out


def unmatched_rows(conn, klasse_id: int, von: date, bis: date) -> list[tuple[date, object]]:
    """VP-Zeilen der Klasse, deren Kurs in der gültigen Planversion nicht vorkommt (Spec 5.3)."""
    ctx = _context(conn, klasse_id)
    klasse, aliases = ctx["klasse"], ctx["aliases"]
    out, d = [], von
    while d <= bis:
        rows, _ = final_vp(conn, klasse_id, d)
        v = plan_version_for(conn, klasse_id, d)
        kurse = {norm_kurs(r[0]) for r in conn.execute(
            "select distinct kurs from plan_entry where plan_version_id=?", (v["id"],))} if v else set()
        tag = conn.execute("select distinct stunde, kurs from plan_entry where plan_version_id=? and wochentag=?",
                           (v["id"], d.weekday())).fetchall() if v else []
        out += [(d, r) for r in rows if klasse["name"] in (r["klassen"] or "").split(",")
                and norm_kurs(r["fach"] or r["fach_alt"] or "") not in kurse
                and not any(_vp_passt(r, e["kurs"], _fach_von(e["kurs"], aliases), e["stunde"], tag, aliases)
                            for e in tag)]
        d += timedelta(days=1)
    return out


def naechster_unterrichtstag(conn, klasse_id: int, d: date) -> date:
    """Nächster Werktag nach d, der kein Ferien-/Feiertag ist (höchstens 6 Wochen voraus)."""
    ctx = _context(conn, klasse_id)
    for i in range(1, 43):
        n = d + timedelta(days=i)
        if n.weekday() < 5 and not is_schulfrei(conn, ctx["bl"], n, ctx["klasse"]["school_id"]):
            return n
    return d + timedelta(days=1)
