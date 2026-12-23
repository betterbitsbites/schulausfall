import calendar
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from .auth import login_required
from .db import get_db
from .faecher import FAECHER
from .holidays import is_schulfrei
from .status import day_lessons, lessons_range

bp = Blueprint("kalender", __name__)
GRUENDE = ["Krank", "Pädagogischer Tag", "Klassenausflug", "Sonstiges"]
STATUS_KLASSE = {"ausgefallen": "rot", "gefehlt": "orange", "unbekannt": "grau", "vertretung": "blau",
                 "stattgefunden": "gruen"}
STATUS_TEXT = {"vertretung": "findet statt mit Vertretung"}


def resolve_ziel(ziel: str) -> dict:
    """'s<id>' (Schüler) oder 'k<id>' (Klasse) -> dict; prüft Berechtigung."""
    conn = get_db()
    if not ziel or ziel[0] not in "sk" or not ziel[1:].isdigit():
        abort(404)
    oid = int(ziel[1:])
    if g.user["role"] == "schueler" and ziel != f"s{g.user['student_id']}":
        abort(403)
    if ziel[0] == "s":
        s = conn.execute("""select st.*, k.school_id, k.schuljahr || '-' || k.name klasse from student st join klasse k on k.id=st.klasse_id
                            where st.id=?""", (oid,)).fetchone() or abort(404)
        return {"ziel": ziel, "klasse_id": s["klasse_id"], "school_id": s["school_id"], "student_id": s["id"],
                "label": s["name"], "klasse": s["klasse"]}
    kl = conn.execute("select * from klasse where id=?", (oid,)).fetchone() or abort(404)
    return {"ziel": ziel, "klasse_id": kl["id"], "school_id": kl["school_id"], "student_id": None,
            "label": f"Klasse {kl['schuljahr']}-{kl['name']}", "klasse": f"{kl['schuljahr']}-{kl['name']}"}


def day_summary(lessons) -> tuple[str, int]:
    if not lessons:
        return "", 0
    states = {l.status for l in lessons}
    ausgefallen = sum(l.status == "ausgefallen" for l in lessons)
    for st in ("ausgefallen", "gefehlt", "unbekannt", "vertretung"):
        if st in states:
            return STATUS_KLASSE[st], ausgefallen
    return "gruen", 0


def zeiten(conn, school_id) -> dict:
    return {r["stunde"]: (r["von"], r["bis"]) for r in conn.execute(
        "select * from period_time where school_id=?", (school_id,))}


@bp.get("/kalender/<ziel>")
@login_required()
def kalender(ziel):
    z = resolve_ziel(ziel)
    try:
        monat = datetime.strptime(request.args.get("monat", ""), "%Y-%m").date()
    except ValueError:
        monat = date.today().replace(day=1)
    last = monat.replace(day=calendar.monthrange(monat.year, monat.month)[1])
    conn = get_db()
    fach = request.args.get("fach", "")
    lessons = lessons_range(conn, z["klasse_id"], monat, last, z["student_id"])
    faecher = sorted({l.fach_key for l in lessons}, key=lambda k: FAECHER.get(k, k))
    by_day: dict = {}
    for l in lessons:
        if not fach or l.fach_key == fach:
            by_day.setdefault(l.datum, []).append(l)
    wochen = []
    for woche in calendar.Calendar().monthdatescalendar(monat.year, monat.month):
        wochen.append([(d, *day_summary(by_day.get(d, [])), d.month == monat.month) for d in woche[:5]])
    prev = (monat - timedelta(days=1)).replace(day=1)
    nxt = last + timedelta(days=1)
    ziele = ziel_auswahl(conn) if g.user["role"] == "eltern" else []
    return render_template("kalender.html", z=z, wochen=wochen, monat=monat, prev=prev, nxt=nxt,
                           fach=fach, faecher=faecher, fachnamen=FAECHER, ziele=ziele)


def ziel_auswahl(conn) -> list[tuple[str, str]]:
    out = [(f"s{s['id']}", s["name"]) for s in conn.execute("select id, name from student order by name")]
    out += [(f"k{k['id']}", f"Klasse {k['schuljahr']}-{k['name']}")
            for k in conn.execute("select id, name, schuljahr from klasse order by schuljahr, name")]
    return out


def _entries_for(conn, z, day: date):
    params = [day.isoformat(), day.isoformat(), z["school_id"], z["klasse_id"]]
    sql = """select * from manual_entry where datum_von<=? and datum_bis>=?
             and ((scope='schule' and school_id=?) or (scope='klasse' and klasse_id=?)"""
    if z["student_id"]:
        sql += " or (scope='schueler' and student_id=?)"
        params.append(z["student_id"])
    return conn.execute(sql + ") order by id", params).fetchall()


@bp.get("/tag/<ziel>/<datum>")
@login_required()
def tag(ziel, datum):
    z = resolve_ziel(ziel)
    try:
        day = date.fromisoformat(datum)
    except ValueError:
        abort(404)
    conn = get_db()
    lessons = day_lessons(conn, z["klasse_id"], day, z["student_id"])
    schule = conn.execute("select name, bundesland from school where id=?", (z["school_id"],)).fetchone()
    frei = is_schulfrei(conn, schule["bundesland"], day, z["school_id"])
    eigener = conn.execute("""select * from holiday where school_id=? and quelle='manuell' and datum_von<=? and datum_bis>=?
                              order by id limit 1""", (z["school_id"], datum, datum)).fetchone()
    return render_template("tag.html", z=z, day=day, lessons=lessons, zeiten=zeiten(conn, z["school_id"]),
                           frei=frei, eigener_frei=eigener, schule=schule,
                           faecher=FAECHER, entries=_entries_for(conn, z, day),
                           prev=day - timedelta(days=3 if day.weekday() == 0 else 1),
                           nxt=day + timedelta(days=3 if day.weekday() == 4 else 1))


@bp.post("/tag/<ziel>/<datum>/schulfrei")
@login_required("eltern")
def schulfrei(ziel, datum):
    """Tag für die Schule der Klasse als schulfrei eintragen (beweglicher Ferientag, Pädagogischer Tag …) oder
    einen solchen Eintrag zurücknehmen. Für Klassen ohne Lanis-Schulkalender (#7)."""
    from .api import gleiche_herkunft
    if not gleiche_herkunft():
        abort(403)
    z = resolve_ziel(ziel)
    try:
        day = date.fromisoformat(datum)
    except ValueError:
        abort(404)
    conn = get_db()
    with conn:
        if request.form.get("aktion") == "zuruecknehmen":
            conn.execute("""delete from holiday where school_id=? and quelle='manuell' and datum_von=? and datum_bis=?""",
                         (z["school_id"], datum, datum))
        else:
            name = request.form.get("name", "").strip()[:80] or "Schulfrei"
            bl = conn.execute("select bundesland from school where id=?", (z["school_id"],)).fetchone()[0]
            if not conn.execute("select 1 from holiday where school_id=? and quelle='manuell' and datum_von=? and datum_bis=?",
                                (z["school_id"], datum, datum)).fetchone():
                conn.execute("""insert into holiday(bundesland, school_id, datum_von, datum_bis, name, quelle)
                                values (?,?,?,?,?,'manuell')""", (bl, z["school_id"], datum, datum, name))
    return redirect(url_for("kalender.tag", ziel=ziel, datum=day.isoformat()))


def _int(v):
    return int(v) if v not in (None, "") else None


@bp.route("/eintrag/neu", methods=["GET", "POST"])
@login_required("eltern")
def eintrag_neu():
    src = request.form if request.method == "POST" else request.args
    z = resolve_ziel(src.get("ziel", ""))
    if request.method == "GET":
        d = request.args.get("datum") or date.today().isoformat()
        return render_template("eintrag_form.html", z=z, datum=d, stunde=request.args.get("stunde", ""),
                               vorlage=request.args.get("vorlage", ""), gruende=GRUENDE)
    f = request.form
    scope, art = f.get("scope"), f.get("art")
    if scope not in ("schule", "klasse", "schueler") or art not in ("ausfall", "fehlt"):
        abort(400)
    if art == "fehlt" and scope != "schueler":
        abort(400)
    if scope == "schueler" and not z["student_id"]:
        abort(400)
    grund = f.get("grund", "").strip()
    if grund == "Sonstiges" and f.get("grund_text", "").strip():
        grund = f["grund_text"].strip()
    try:
        von = date.fromisoformat(f["datum_von"])
        bis = date.fromisoformat(f.get("datum_bis") or f["datum_von"])
    except (KeyError, ValueError):
        abort(400)
    if bis < von or not grund:
        abort(400)
    ids = {"schule": (z["school_id"], None, None), "klasse": (None, z["klasse_id"], None),
           "schueler": (None, None, z["student_id"])}[scope]
    conn = get_db()
    with conn:
        conn.execute("""insert into manual_entry(scope, school_id, klasse_id, student_id, datum_von, datum_bis,
                        stunde_von, stunde_bis, art, grund, notiz, created_at) values (?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (scope, *ids, von.isoformat(), bis.isoformat(), _int(f.get("stunde_von")),
                      _int(f.get("stunde_bis")) or _int(f.get("stunde_von")), art, grund,
                      f.get("notiz", "").strip() or None, datetime.now().isoformat(timespec="seconds")))
    return redirect(url_for("kalender.tag", ziel=z["ziel"], datum=von.isoformat()))


@bp.post("/eintrag/<int:eid>/loeschen")
@login_required("eltern")
def eintrag_loeschen(eid):
    conn = get_db()
    with conn:
        conn.execute("delete from manual_entry where id=? and quelle<>'lanis'", (eid,))  # kommt aus Lanis-Kalender
    ziel = request.form.get("zurueck", "/")
    return redirect(ziel if ziel.startswith("/") and not ziel.startswith("//") and "\\" not in ziel else "/")


TIPP_GRUND = "Ausfall (gemeldet)"


@bp.post("/tag/<ziel>/<datum>/tippen")
@login_required("eltern")
def tippen(ziel, datum):
    """Tipp auf ein Fach: dieser Kurs fällt in dieser Stunde aus; erneuter Tipp nimmt es zurück.
    Gilt immer für die Klasse (Klassendaten), auch aus der Schülersicht."""
    from .api import gleiche_herkunft
    if not gleiche_herkunft():
        abort(403)
    z = resolve_ziel(ziel)
    try:
        day = date.fromisoformat(datum)
        stunde = int(request.form["stunde"])
    except (KeyError, ValueError):
        abort(400)
    kurs = request.form.get("kurs", "")
    conn = get_db()
    if not any(l.stunde == stunde and l.kurs == kurs for l in day_lessons(conn, z["klasse_id"], day)):
        abort(400)
    d = day.isoformat()
    with conn:
        alt = conn.execute("""select id from manual_entry where scope='klasse' and klasse_id=? and datum_von=?
                              and datum_bis=? and stunde_von=? and stunde_bis=? and kurs=? and quelle='manuell'""",
                           (z["klasse_id"], d, d, stunde, stunde, kurs)).fetchone()
        if alt:
            conn.execute("delete from manual_entry where id=?", (alt["id"],))
        else:
            conn.execute("""insert into manual_entry(scope, klasse_id, datum_von, datum_bis, stunde_von, stunde_bis,
                            kurs, art, grund, created_at) values ('klasse',?,?,?,?,?,?,'ausfall',?,?)""",
                         (z["klasse_id"], d, d, stunde, stunde, kurs, TIPP_GRUND,
                          datetime.now().isoformat(timespec="seconds")))
    zurueck = request.form.get("zurueck", "")
    if zurueck.startswith("/") and not zurueck.startswith("//") and "\\" not in zurueck:
        return redirect(zurueck)  # z. B. zurück zur Startseite
    return redirect(url_for("kalender.tag", ziel=z["ziel"], datum=d))
