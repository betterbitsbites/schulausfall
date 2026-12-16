import json
from dataclasses import asdict
from datetime import date, datetime

from flask import Blueprint, abort, current_app, redirect, render_template, request, url_for

from . import crypto
from .auth import login_required
from .db import get_db
from .faecher import FAECHER, norm_kurs, vorschlag
from .fetcher import _credentials
from .lanis import LanisClient, LanisError
from .plan_parser import PlanEntryData, PlanParseError, parse_klassenplan

bp = Blueprint("plan", __name__)
TAGE = ["Mo", "Di", "Mi", "Do", "Fr"]


def raster(entries) -> tuple[list[int], dict]:
    """entries: Iterable mit wochentag, stunde, kurs (+raum) -> (stunden, {(tag, stunde): [entry]})"""
    grid: dict = {}
    for e in entries:
        grid.setdefault((e["wochentag"], e["stunde"]), []).append(e)
    stunden = list(range(1, max([s for _, s in grid] + [9]) + 1))
    return stunden, grid


def save_version(conn, klasse_id: int, gueltig_ab: date, entries: list[PlanEntryData], quelle: str) -> int:
    ab = gueltig_ab.isoformat()
    with conn:
        old = conn.execute("select id from plan_version where klasse_id=? and gueltig_ab=?", (klasse_id, ab)).fetchone()
        if old:
            vid = old["id"]
            conn.execute("delete from plan_entry where plan_version_id=?", (vid,))
            conn.execute("update plan_version set quelle=?, created_at=? where id=?",
                         (quelle, datetime.now().isoformat(timespec="seconds"), vid))
        else:
            vid = conn.execute("insert into plan_version(klasse_id, gueltig_ab, created_at, quelle) values (?,?,?,?)",
                               (klasse_id, ab, datetime.now().isoformat(timespec="seconds"), quelle)).lastrowid
            prev = conn.execute("""select id from plan_version where klasse_id=? and gueltig_ab<? and id<>?
                                   order by gueltig_ab desc limit 1""", (klasse_id, ab, vid)).fetchone()
            if prev:
                for table in ("enrollment", "enrollment_seen"):
                    conn.execute(f"""insert into {table}(student_id, plan_version_id, kurs)
                                     select student_id, ?, kurs from {table} where plan_version_id=?""", (vid, prev["id"]))
        conn.executemany("""insert into plan_entry(plan_version_id, wochentag, stunde, kurs, raum, lehrkraft, lerngruppe)
                            values (?,?,?,?,?,?,?)""",
                         [(vid, e.wochentag, e.stunde, e.kurs, e.raum, e.lehrkraft, e.lerngruppe) for e in entries])
        kurse = {e.kurs for e in entries}
        for (k,) in conn.execute("select distinct kurs from enrollment where plan_version_id=?", (vid,)).fetchall():
            if k not in kurse:
                conn.execute("delete from enrollment where plan_version_id=? and kurs=?", (vid, k))
        school_id = conn.execute("select school_id from klasse where id=?", (klasse_id,)).fetchone()[0]
        for k in kurse:
            fach, bili = vorschlag(k)
            conn.execute("insert or ignore into course_alias(school_id, kurs_norm, fach_key, bilingual) values (?,?,?,?)",
                         (school_id, norm_kurs(k), fach, int(bili)))
    return vid


def _klasse(conn, kid):
    return conn.execute("""select k.*, s.name school from klasse k join school s on s.id=k.school_id
                           where k.id=?""", (kid,)).fetchone() or abort(404)


@bp.get("/plan/<int:kid>")
@login_required("eltern")
def plan(kid):
    conn = get_db()
    klasse = _klasse(conn, kid)
    versions = conn.execute("""select v.*, (select count(*) from plan_entry e where e.plan_version_id=v.id) n
                               from plan_version v where klasse_id=? order by gueltig_ab desc""", (kid,)).fetchall()
    vid = request.args.get("version", type=int) or (versions[0]["id"] if versions else None)
    entries = conn.execute("select * from plan_entry where plan_version_id=? order by kurs", (vid,)).fetchall() if vid else []
    stunden, grid = raster(entries)
    schueler = conn.execute("select id, name from student where klasse_id=? order by name", (kid,)).fetchall()
    return render_template("plan_liste.html", klasse=klasse, versions=versions, vid=vid, schueler=schueler, stunden=stunden,
                           grid=grid, tage=TAGE)


@bp.post("/plan/<int:kid>/neu")
@login_required("eltern")
def plan_neu(kid):
    """Leeren Stundenplan von Hand anlegen (für Klassen ohne Lanis); danach Einträge hinzufügen."""
    from .api import gleiche_herkunft
    if not gleiche_herkunft():
        abort(403)
    conn = get_db()
    _klasse(conn, kid)
    try:
        ab = date.fromisoformat(request.form.get("gueltig_ab", ""))
    except ValueError:
        abort(400)
    alt = conn.execute("select id from plan_version where klasse_id=? and gueltig_ab=?", (kid, ab.isoformat())).fetchone()
    vid = alt["id"] if alt else save_version(conn, kid, ab, [], "manuell")  # vorhandenen Plan nie leeren
    return redirect(url_for("plan.plan_version", vid=vid))


@bp.post("/plan/<int:kid>/import")
@login_required("eltern")
def plan_import(kid):
    conn = get_db()
    klasse = _klasse(conn, kid)
    cred = _credentials(conn, kid)
    if cred is None:
        return render_template("plan_import.html", klasse=klasse, error="Kein Schüler mit Lanis-Zugang in dieser Klasse.")
    client = LanisClient(cred["lanis_school_id"], cred["lanis_user"],
                         crypto.decrypt(cred["lanis_password_enc"], current_app.config["KEY_FILE"]))
    try:
        client.login()
        parsed = parse_klassenplan(client.get_klassenplan_html(klasse["name"]))
    except (LanisError, PlanParseError) as e:
        return render_template("plan_import.html", klasse=klasse, error=f"Import fehlgeschlagen: {e}")
    finally:
        client.logout()
    draft = json.dumps({"zeiten": parsed.zeiten, "entries": [asdict(e) for e in parsed.entries]}, ensure_ascii=False)
    stunden, grid = raster([asdict(e) for e in parsed.entries])
    return render_template("plan_import.html", klasse=klasse, draft=draft, stunden=stunden, grid=grid, tage=TAGE,
                           gueltig_ab=(parsed.gueltig_ab or date.today()).isoformat())


@bp.post("/plan/<int:kid>/import/speichern")
@login_required("eltern")
def plan_import_save(kid):
    conn = get_db()
    klasse = _klasse(conn, kid)
    data = json.loads(request.form["draft"])
    entries = [PlanEntryData(**e) for e in data["entries"]]
    save_version(conn, kid, date.fromisoformat(request.form["gueltig_ab"]), entries, "lanis")
    save_zeiten(conn, klasse["school_id"], data["zeiten"])
    return redirect(url_for("plan.plan", kid=kid))


def save_zeiten(conn, school_id: int, zeiten: dict) -> None:
    with conn:
        for stunde, (von, bis) in zeiten.items():
            conn.execute("""insert into period_time(school_id, stunde, von, bis) values (?,?,?,?)
                            on conflict(school_id, stunde) do update set von=excluded.von, bis=excluded.bis""",
                         (school_id, int(stunde), von, bis))


def _signatur(rows) -> set:
    return {(r[0], r[1], r[2], r[3] or "", r[4] or "") for r in rows}


def import_klassenplan(conn, klasse_id: int, key_file: str, client_factory=LanisClient) -> int | None:
    """Gesamtplan aus Lanis holen; neue/geänderte Version speichern -> ID, sonst None. Manuelle Versionen bleiben."""
    klasse = conn.execute("select * from klasse where id=?", (klasse_id,)).fetchone()
    cred = _credentials(conn, klasse_id)
    if cred is None:
        return None
    client = client_factory(cred["lanis_school_id"], cred["lanis_user"],
                            crypto.decrypt(cred["lanis_password_enc"], key_file))
    try:
        client.login()
        parsed = parse_klassenplan(client.get_klassenplan_html(klasse["name"]))
    finally:
        client.logout()
    if not parsed.entries:
        return None
    ab = parsed.gueltig_ab or date.today()
    from .wechsel import lanis_ab
    seit = lanis_ab(conn, klasse_id)  # Wechsel von Hand → Lanis: der eigene Plan gilt bis dahin
    erster = seit is not None and not conn.execute(
        "select 1 from plan_version where klasse_id=? and gueltig_ab>=? and quelle='lanis'",
        (klasse_id, seit.isoformat())).fetchone()
    if erster:
        ab = max(parsed.gueltig_ab or seit, seit)  # erster Lanis-Plan nach dem Wechsel löst den eigenen ab
    elif seit is not None and ab < seit:
        ab = seit
    neu = _signatur((e.wochentag, e.stunde, e.kurs, e.raum, e.lehrkraft) for e in parsed.entries)
    same = conn.execute("select * from plan_version where klasse_id=? and gueltig_ab=?",
                        (klasse_id, ab.isoformat())).fetchone()
    ref = same or conn.execute("select * from plan_version where klasse_id=? and gueltig_ab<=? order by gueltig_ab desc limit 1",
                               (klasse_id, ab.isoformat())).fetchone()
    if same is not None and same["quelle"] == "manuell" and not erster:
        return None
    if parsed.gueltig_ab is None and ref is not None and ref["quelle"] == "manuell" and not erster:
        return None  # ohne Lanis-Datum keine von Hand gepflegte Version ablösen
    if ref is not None and neu == _signatur(conn.execute(
            "select wochentag, stunde, kurs, raum, lehrkraft from plan_entry where plan_version_id=?", (ref["id"],))):
        return None
    vid = save_version(conn, klasse_id, ab, parsed.entries, "lanis")
    save_zeiten(conn, klasse["school_id"], parsed.zeiten)
    return vid


@bp.route("/plan/version/<int:vid>", methods=["GET", "POST"])
@login_required("eltern")
def plan_version(vid):
    conn = get_db()
    v = conn.execute("select * from plan_version where id=?", (vid,)).fetchone() or abort(404)
    if request.method == "POST":
        f = request.form
        aktion = f.get("aktion")
        if aktion in ("hinzufuegen", "loeschen"):  # von Hand geändert: Autoimport überschreibt nicht mehr
            with conn:
                conn.execute("update plan_version set quelle='manuell' where id=?", (vid,))
        if aktion == "hinzufuegen" and f.get("kurs", "").strip():
            with conn:
                conn.execute("insert into plan_entry(plan_version_id, wochentag, stunde, kurs, raum) values (?,?,?,?,?)",
                             (vid, int(f["wochentag"]), int(f["stunde"]), f["kurs"].strip(), f.get("raum", "").strip()))
            school_id = conn.execute("select school_id from klasse where id=?", (v["klasse_id"],)).fetchone()[0]
            fach, bili = vorschlag(f["kurs"])
            with conn:
                conn.execute("insert or ignore into course_alias values (?,?,?,?)",
                             (school_id, norm_kurs(f["kurs"]), fach, int(bili)))
        elif aktion == "loeschen":
            with conn:
                conn.execute("delete from plan_entry where id=? and plan_version_id=?", (int(f["entry_id"]), vid))
        elif aktion == "kopieren":
            rows = conn.execute("select * from plan_entry where plan_version_id=?", (vid,)).fetchall()
            entries = [PlanEntryData(r["wochentag"], r["stunde"], r["kurs"], r["raum"] or "", r["lehrkraft"] or "",
                                     r["lerngruppe"] or "") for r in rows]
            new = save_version(conn, v["klasse_id"], date.fromisoformat(f["neu_ab"]), entries, "manuell")
            return redirect(url_for("plan.plan_version", vid=new))
        return redirect(url_for("plan.plan_version", vid=vid))
    entries = conn.execute("select * from plan_entry where plan_version_id=? order by wochentag, stunde, kurs",
                           (vid,)).fetchall()
    stunden, grid = raster(entries)
    return render_template("plan_edit.html", v=v, klasse=_klasse(conn, v["klasse_id"]), stunden=stunden,
                           grid=grid, tage=TAGE)


def zelle_setzen(conn, vid: int, wt: int, st: int, fach: str | None = None, kurs: str = "") -> None:
    """Eine Stunde von Hand ändern, ohne neue Version: `fach` ersetzt die Stunde ("" = kein Unterricht),
    `kurs` fügt einen weiteren (parallelen) Kurs hinzu. Die Version gilt danach als von Hand bearbeitet."""
    school_id = conn.execute("select k.school_id from plan_version v join klasse k on k.id=v.klasse_id where v.id=?",
                             (vid,)).fetchone()[0]
    with conn:
        conn.execute("update plan_version set quelle='manuell' where id=?", (vid,))
        if fach is not None:
            conn.execute("delete from plan_entry where plan_version_id=? and wochentag=? and stunde=?", (vid, wt, st))
            if fach:
                kurs = FAECHER[fach]
        if kurs:
            conn.execute("insert into plan_entry(plan_version_id, wochentag, stunde, kurs) values (?,?,?,?)",
                         (vid, wt, st, kurs))
            if fach:
                conn.execute("""insert into course_alias(school_id, kurs_norm, fach_key, bilingual) values (?,?,?,0)
                                on conflict(school_id, kurs_norm) do update set fach_key=excluded.fach_key""",
                             (school_id, norm_kurs(kurs), fach))
            else:
                f, bili = vorschlag(kurs)
                conn.execute("insert or ignore into course_alias values (?,?,?,?)", (school_id, norm_kurs(kurs), f, int(bili)))


def zelle_aus(src) -> tuple[int, int]:
    try:
        wt, st = int(src.get("wt", "")), int(src.get("st", ""))
    except ValueError:
        abort(400)
    if not (0 <= wt <= 4 and 1 <= st <= 12):
        abort(400)
    return wt, st


@bp.route("/plan/version/<int:vid>/zelle", methods=["GET", "POST"])
@login_required("eltern")
def plan_zelle(vid):
    from .api import gleiche_herkunft
    conn = get_db()
    v = conn.execute("select * from plan_version where id=?", (vid,)).fetchone() or abort(404)
    src = request.form if request.method == "POST" else request.args
    wt, st = zelle_aus(src)
    if request.method == "POST":
        if not gleiche_herkunft():
            abort(403)
        fach = request.form.get("fach")
        if fach and fach not in FAECHER:
            abort(400)
        if "entry_id" in request.form:
            with conn:
                conn.execute("update plan_version set quelle='manuell' where id=?", (vid,))
                conn.execute("delete from plan_entry where id=? and plan_version_id=?",
                             (request.form.get("entry_id", type=int), vid))
            return redirect(url_for("plan.plan_zelle", vid=vid, wt=wt, st=st))
        zelle_setzen(conn, vid, wt, st, fach, request.form.get("kurs", "").strip()[:40])
        return redirect(url_for("plan.plan_version", vid=vid))
    eintraege = conn.execute("""select * from plan_entry where plan_version_id=? and wochentag=? and stunde=?
                                order by kurs""", (vid, wt, st)).fetchall()
    return render_template("plan_zelle.html", v=v, wt=wt, st=st, tag=TAGE[wt], faecher=FAECHER, eintraege=eintraege,
                           aktion=url_for("plan.plan_zelle", vid=vid), zurueck=url_for("plan.plan_version", vid=vid))


@bp.route("/faecher/<int:school_id>", methods=["GET", "POST"])
@login_required("eltern")
def faecher(school_id):
    conn = get_db()
    if request.method == "POST":
        with conn:
            for key, value in request.form.items():
                if key.startswith("fach__") and value in FAECHER:
                    n = key[len("fach__"):]
                    conn.execute("update course_alias set fach_key=?, bilingual=? where school_id=? and kurs_norm=?",
                                 (value, 1 if request.form.get(f"bili__{n}") else 0, school_id, n))
        return redirect(url_for("plan.faecher", school_id=school_id))
    kurse = {}
    for r in conn.execute("""select distinct e.kurs from plan_entry e join plan_version v on v.id=e.plan_version_id
                             join klasse k on k.id=v.klasse_id where k.school_id=? order by e.kurs""", (school_id,)):
        kurse.setdefault(norm_kurs(r["kurs"]), r["kurs"])
    aliases = {r["kurs_norm"]: r for r in conn.execute("select * from course_alias where school_id=?", (school_id,))}
    rows = [(n, k, aliases.get(n)) for n, k in kurse.items()]
    return render_template("faecher.html", rows=rows, faecher=FAECHER, school_id=school_id)


def wahl_struktur(entries) -> tuple[list[str], list[tuple[str, list[str], list[str]]]]:
    """-> (Einzelkurse, [(gruppen_id, kurse, fenster-beschriftungen)])"""
    slots: dict = {}
    for e in entries:
        slots.setdefault((e["wochentag"], e["stunde"]), set()).add(e["kurs"])
    gruppen: dict = {}
    in_gruppe = set()
    for (tag, stunde), kurse in sorted(slots.items()):
        if len(kurse) > 1:
            key = tuple(sorted(kurse))
            gruppen.setdefault(key, []).append(f"{TAGE[tag]} {stunde}.")
            in_gruppe |= kurse
    einzel = sorted({k for ks in slots.values() if len(ks) == 1 for k in ks} - in_gruppe)
    return einzel, [(f"g{i}", list(k), f) for i, (k, f) in enumerate(gruppen.items())]


@bp.route("/belegung/<int:student_id>", methods=["GET", "POST"], defaults={"vid": None})
@bp.route("/belegung/<int:student_id>/<int:vid>", methods=["GET", "POST"])
@login_required("eltern")
def belegung(student_id, vid):
    conn = get_db()
    student = conn.execute("select * from student where id=?", (student_id,)).fetchone() or abort(404)
    if vid is None:
        from .status import plan_version_for
        v = plan_version_for(conn, student["klasse_id"], date.today()) or conn.execute(
            "select * from plan_version where klasse_id=? order by gueltig_ab desc limit 1",
            (student["klasse_id"],)).fetchone()
    else:
        v = conn.execute("select * from plan_version where id=? and klasse_id=?",
                         (vid, student["klasse_id"])).fetchone()
    if v is None:
        return render_template("belegung.html", student=student, v=None)
    entries = conn.execute("select wochentag, stunde, kurs, lehrkraft from plan_entry where plan_version_id=?", (v["id"],)).fetchall()
    einzel, gruppen = wahl_struktur(entries)
    if request.method == "POST":
        gewaehlt = set(request.form.getlist("einzel")) & set(einzel)
        for gid, kurse, _ in gruppen:
            k = request.form.get(gid, "")
            if k in kurse:
                gewaehlt.add(k)
        alle = {e["kurs"] for e in entries}
        with conn:
            for table, kurse in (("enrollment", gewaehlt), ("enrollment_seen", alle)):
                conn.execute(f"delete from {table} where student_id=? and plan_version_id=?", (student_id, v["id"]))
                conn.executemany(f"insert into {table}(student_id, plan_version_id, kurs) values (?,?,?)",
                                 [(student_id, v["id"], k) for k in sorted(kurse)])
        return redirect(url_for("plan.belegung", student_id=student_id, vid=v["id"]))
    belegt = {r[0] for r in conn.execute("select kurs from enrollment where student_id=? and plan_version_id=?",
                                         (student_id, v["id"]))}
    seen = {r[0] for r in conn.execute("select kurs from enrollment_seen where student_id=? and plan_version_id=?",
                                       (student_id, v["id"]))}
    neue = sorted({e["kurs"] for e in entries} - seen) if seen else []
    from .unterricht import vorschlag_belegung
    lanis = vorschlag_belegung(conn, student_id) if not seen else set()
    # Pflichtfächer (einzel) immer vorauswählen; Lanis entscheidet nur in den Wahlgruppen (je Gruppe höchstens einer)
    checked = (belegt | set(neue)) if seen else set(einzel)
    if not seen:
        for _, kurse, _ in gruppen:
            treffer = [k for k in kurse if k in lanis]
            if treffer:
                checked.add(treffer[0])
    return render_template("belegung.html", student=student, v=v, einzel=einzel, gruppen=gruppen, belegt=belegt,
                           neu=not seen, neue=neue, lehrer=_lehrer(entries), checked=checked, aus_lanis=bool(lanis))


def _lehrer(entries) -> dict[str, str]:
    """Kurs -> Lehrkraft-Kürzel (mehrere mit Komma)."""
    out: dict[str, set] = {}
    for e in entries:
        if e["lehrkraft"]:
            out.setdefault(e["kurs"], set()).add(e["lehrkraft"])
    return {k: ", ".join(sorted(v)) for k, v in out.items()}


def offene_belegung(conn, student) -> bool:
    """True, wenn der aktuelle Plan Kurse enthält, die den Eltern noch nicht zur Belegung angeboten wurden."""
    from .status import plan_version_for
    v = plan_version_for(conn, student["klasse_id"], date.today())
    if v is None:
        return False
    return conn.execute("""select 1 from plan_entry e where e.plan_version_id=? and e.kurs not in
                           (select kurs from enrollment_seen where student_id=? and plan_version_id=?) limit 1""",
                        (v["id"], student["id"], v["id"])).fetchone() is not None
