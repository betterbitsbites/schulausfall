import re
from datetime import date, timedelta

from flask import Blueprint, abort, current_app, g, redirect, render_template, request, url_for

from . import crypto
from .terms import ensure_terms, terms_for
from .auth import login_required
from .db import get_db
from .faecher import FAECHER
from .fetcher import erstabruf_im_hintergrund, run_all
from .status import day_lessons
from .schools import lookup_school

bp = Blueprint("web", __name__)


def heute() -> date:
    return date.today()


def schuljahr_fuer(d: date) -> str:
    start = d.year if d.month >= 8 else d.year - 1
    return f"{start}/{(start + 1) % 100:02d}"


BUNDESLAENDER = {"HE": "Hessen"}
_ort_versucht: set[int] = set()  # Nachtragen von Ort nur einmal je Prozess versuchen
SCHULFORMEN = ["Gymnasium", "Gesamtschule", "Realschule", "Hauptschule", "Grundschule", "Förderschule",
               "Berufliche Schule", "Sonstige"]


def naechster_schultag(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() > 4:
        d += timedelta(days=1)
    return d


def vorheriger_schultag(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() > 4:
        d -= timedelta(days=1)
    return d


def _latest_days(conn, klasse_id: int):
    f = conn.execute("""select * from vp_fetch where klasse_id=? and ok=1
                        order by fetched_at desc, id desc limit 1""", (klasse_id,)).fetchone()
    if not f:
        return None, []
    days = []
    source_id = f["same_as_fetch_id"] or f["id"]
    for d in conn.execute("select * from vp_day where fetch_id=? order by day", (source_id,)):
        rows = conn.execute("select * from vp_row where vp_day_id=? order by stunde_von, fach", (d["id"],)).fetchall()
        days.append((d, rows))
    return f, days


@bp.get("/")
@login_required()
def index():
    conn = get_db()
    from .navigation import kinder, menue
    schule, art = request.args.get("schule", type=int), request.args.get("art")
    if g.user["role"] == "eltern" and not schule:
        eintraege = menue(conn, g.user)
        eigene = [e for e in eintraege if e["art"] != "dsb"]
        if not eintraege:
            if conn.execute("select 1 from school limit 1").fetchone():
                return redirect(url_for("einrichten.start"))  # schon eingerichtet, nur noch kein Kind
            return redirect("/start")
        if not eigene:
            return redirect(eintraege[0]["links"][0][1])
        if len(eigene) > 1:
            return _kacheln(conn, eintraege)
    if g.user["role"] == "schueler":
        klassen = conn.execute("""select k.* from klasse k join student s on s.klasse_id=k.id
                                  where s.id=?""", (g.user["student_id"],)).fetchall()
    elif schule:
        klassen = conn.execute("select * from klasse where school_id=? order by name", (schule,)).fetchall()
    else:
        klassen = conn.execute("select * from klasse order by name").fetchall()
    sql = "select st.*, k.schuljahr || '-' || k.name klasse from student st join klasse k on k.id=st.klasse_id"
    if g.user["role"] == "schueler":
        studs = conn.execute(sql + " where st.id=?", (g.user["student_id"],)).fetchall()
    elif schule and art in ("lanis", "manuell"):
        ids = [r["id"] for r in kinder(conn, schule, art)]
        studs = conn.execute(sql + f" where st.id in ({','.join('?' * len(ids))}) order by st.name", ids).fetchall()
        klassen = [k for k in klassen if k["id"] in {s["klasse_id"] for s in studs}]
    else:
        studs = conn.execute(sql + " order by st.name").fetchall()
    data = [(k, *_latest_days(conn, k["id"])) for k in klassen]
    try:
        d0 = date.fromisoformat(request.args["tag"]) if request.args.get("tag") else heute()
    except ValueError:
        abort(400)
    tage = [d0, naechster_schultag(d0)]
    q = {k: request.args[k] for k in ("schule", "art") if request.args.get(k)}
    blaettern = {"zurueck": (vorheriger_schultag(d0), url_for("web.index", **q, tag=vorheriger_schultag(d0).isoformat())),
                 "heute": url_for("web.index", **q),
                 "vor": (tage[1], url_for("web.index", **q, tag=tage[1].isoformat()))}
    from .views_plan import offene_belegung
    schueler = [(s, [(d, day_lessons(conn, s["klasse_id"], d, s["id"])) for d in tage],
                 g.user["role"] == "eltern" and offene_belegung(conn, s)) for s in studs]
    from .views_einrichten import angaben_offen as _angaben_offen
    angaben_offen = g.user["role"] == "eltern" and _angaben_offen(conn)
    return render_template("index.html", data=data, schueler=schueler, faecher=FAECHER, angaben_offen=angaben_offen,
                           blaettern=blaettern, heute_d=heute(), morgen_d=naechster_schultag(heute()))


def _kacheln(conn, eintraege):
    """Mehrere Schulen/Zugänge: je Eintrag eine Kachel mit Ausfällen heute und am nächsten Schultag."""
    from .navigation import kinder
    d0 = heute()
    tage = [d0, naechster_schultag(d0)]
    kacheln = []
    for e in eintraege:
        zahlen = None
        if e["art"] != "dsb":
            zahlen = [sum(l.status == "ausgefallen" for k in kinder(conn, e["schule_id"], e["art"])
                          for l in day_lessons(conn, k["klasse_id"], d, k["id"])) for d in tage]
        kacheln.append({**e, "zahlen": zahlen})
    return render_template("index_kacheln.html", kacheln=kacheln, tage=tage)


@bp.route("/setup/schule", methods=["GET", "POST"])
@login_required("eltern")
def setup_schule():
    conn = get_db()
    error = None
    if request.method == "POST":
        sid = request.form["lanis_school_id"].strip()
        name = request.form.get("name", "").strip()
        info = lookup_school(sid) or {}
        name = name or info.get("name", "")
        if not name:
            error = f"Schulnummer {sid} nicht gefunden – bitte Namen selbst eintragen."
        else:
            with conn:
                neue_id = conn.execute("insert into school(name, lanis_school_id, ort) values (?,?,?)",
                                       (name, sid, info.get("ort"))).lastrowid
            erstabruf_im_hintergrund(current_app._get_current_object(), school_id=neue_id)
            return redirect(url_for("web.setup_schule"))
    for sch in conn.execute("select * from school where ort is null").fetchall():
        if sch["id"] in _ort_versucht:
            continue
        _ort_versucht.add(sch["id"])
        info = lookup_school(sch["lanis_school_id"])
        if info:
            with conn:
                conn.execute("update school set ort=? where id=?", (info.get("ort") or "", sch["id"]))
    return render_template("setup.html", error=error, schools=conn.execute("select * from school").fetchall(),
                           bundeslaender=BUNDESLAENDER, schulformen=SCHULFORMEN,
                           klassen=conn.execute("""select k.*, k.schuljahr || '-' || k.name label, s.name school
                                                   from klasse k join school s on s.id=k.school_id
                                                   order by k.schuljahr desc, k.name""").fetchall(),
                           students=conn.execute("""select st.*, k.schuljahr || '-' || k.name klasse from student st
                                                    join klasse k on k.id=st.klasse_id order by st.name""").fetchall(),
                           konten=conn.execute("""select u.*, st.name schueler from app_user u
                                                  left join student st on st.id=u.student_id order by u.username""").fetchall())


@bp.post("/setup/klasse")
@login_required("eltern")
def setup_klasse():
    conn = get_db()
    sid, sj = int(request.form["school_id"]), schuljahr_fuer(heute())
    with conn:
        conn.execute("insert into klasse(school_id, name, schuljahr) values (?,?,?)",
                     (sid, request.form["name"].strip(), sj))
    ensure_terms(conn, sid, sj)
    return redirect(url_for("web.setup_schule"))


@bp.route("/zeitabschnitte/<int:school_id>", methods=["GET", "POST"])
@login_required("eltern")
def zeitabschnitte(school_id):
    conn = get_db()
    school = conn.execute("select * from school where id=?", (school_id,)).fetchone() or abort(404)
    if request.method == "POST":
        f = request.form
        try:
            von, bis = date.fromisoformat(f.get("datum_von", "")), date.fromisoformat(f.get("datum_bis", ""))
        except ValueError:
            abort(400)
        name = f.get("name", "").strip()
        if bis < von or not name:
            abort(400)
        with conn:
            if f.get("id"):
                conn.execute("update term set name=?, datum_von=?, datum_bis=? where id=? and school_id=?",
                             (name, von.isoformat(), bis.isoformat(), int(f["id"]), school_id))
            else:
                conn.execute("""insert or replace into term(school_id, schuljahr, name, datum_von, datum_bis)
                                values (?,?,?,?,?)""", (school_id, schuljahr_fuer(von), name, von.isoformat(), bis.isoformat()))
        return redirect(url_for("web.zeitabschnitte", school_id=school_id))
    ensure_terms(conn, school_id, schuljahr_fuer(heute()))
    return render_template("zeitabschnitte.html", school=school, terms=terms_for(conn, school_id))


@bp.post("/zeitabschnitte/<int:school_id>/<int:tid>/loeschen")
@login_required("eltern")
def zeitabschnitt_loeschen(school_id, tid):
    conn = get_db()
    with conn:
        conn.execute("delete from term where id=? and school_id=?", (tid, school_id))
    return redirect(url_for("web.zeitabschnitte", school_id=school_id))


@bp.route("/setup/klasse/<int:kid>", methods=["GET", "POST"])
@login_required("eltern")
def setup_klasse_edit(kid):
    conn = get_db()
    klasse = conn.execute("select * from klasse where id=?", (kid,)).fetchone() or abort(404)
    error = None
    if request.method == "POST":
        sj = request.form.get("schuljahr", "").strip()
        ts = request.form.get("tracking_start", "").strip() or None
        if not re.fullmatch(r"\d{4}/\d{2}", sj):
            error = "Schuljahr bitte im Format JJJJ/JJ, z. B. 2026/27."
        else:
            with conn:
                conn.execute("update klasse set schuljahr=?, tracking_start=? where id=?", (sj, ts, kid))
            return redirect(url_for("web.setup_schule"))
    return render_template("klasse_form.html", klasse=klasse, error=error)


@bp.post("/setup/schule/<int:sid>")
@login_required("eltern")
def setup_schule_edit(sid):
    conn = get_db()
    form = request.form.get("schulform") or None
    with conn:
        conn.execute("update school set schulform=? where id=?", (form if form in SCHULFORMEN else None, sid))
    return redirect(url_for("web.setup_schule"))


@bp.post("/setup/schule/<int:sid>/loeschen")
@login_required("eltern")
def setup_schule_loeschen(sid):
    conn = get_db()
    school = conn.execute("select * from school where id=?", (sid,)).fetchone() or abort(404)
    klassen = [r[0] for r in conn.execute("select id from klasse where school_id=?", (sid,))]
    if not request.form.get("bestaetigt"):
        n_students = conn.execute(f"select count(*) from student where klasse_id in ({','.join('?' * len(klassen)) or 'null'})",
                                  klassen).fetchone()[0]
        return render_template("schule_loeschen.html", school=school, n_klassen=len(klassen), n_students=n_students)
    q = ",".join("?" * len(klassen)) or "null"
    with conn:
        conn.execute(f"delete from app_user where student_id in (select id from student where klasse_id in ({q}))", klassen)
        conn.execute(f"delete from student where klasse_id in ({q})", klassen)
        conn.execute(f"delete from vp_fetch where klasse_id in ({q})", klassen)
        conn.execute(f"delete from klasse where id in ({q})", klassen)
        conn.execute("delete from school where id=?", (sid,))
    return redirect(url_for("web.setup_schule"))


@bp.route("/setup/konten", methods=["GET", "POST"])
@login_required("eltern")
def setup_konten():
    from werkzeug.security import generate_password_hash
    conn = get_db()
    error = None
    if request.method == "POST":
        name = request.form.get("username", "").strip()
        pw = request.form.get("password", "")
        sid = request.form.get("student_id", type=int)
        if not name or len(pw) < 8:
            error = "Benutzername und ein Passwort mit mindestens 8 Zeichen angeben."
        else:
            existing = conn.execute("select * from app_user where username=?", (name,)).fetchone()
            if sid and not conn.execute("select 1 from student where id=?", (sid,)).fetchone():
                abort(400)
            if existing and (existing["role"] != ("schueler" if sid else "eltern") or existing["student_id"] != sid):
                error = f"Benutzername „{name}“ ist schon vergeben."
                return render_template("konten.html", error=error,
                                       students=conn.execute("select * from student order by name").fetchall())
            with conn:
                if existing:
                    conn.execute("update app_user set password_hash=? where id=?", (generate_password_hash(pw), existing["id"]))
                else:
                    conn.execute("insert into app_user(username, password_hash, role, student_id) values (?,?,?,?)",
                                 (name, generate_password_hash(pw), "schueler" if sid else "eltern", sid))
            return redirect(url_for("web.setup_schule"))
    return render_template("konten.html", error=error,
                           students=conn.execute("select * from student order by name").fetchall())


@bp.route("/ferien", methods=["GET", "POST"])
@login_required("eltern")
def ferien():
    conn = get_db()
    laender = [r[0] for r in conn.execute("select distinct bundesland from school order by 1")] or ["HE"]
    if request.method == "POST":
        f = request.form
        bl = f.get("bundesland") or laender[0]
        try:
            von = date.fromisoformat(f.get("datum_von", ""))
            bis = date.fromisoformat(f.get("datum_bis") or f.get("datum_von", ""))
        except ValueError:
            abort(400)
        name = f.get("name", "").strip()
        if bis < von or not name or bl not in BUNDESLAENDER:
            abort(400)
        with conn:
            conn.execute("insert into holiday(bundesland, datum_von, datum_bis, name, quelle) values (?,?,?,?,'manuell')",
                         (bl, von.isoformat(), bis.isoformat(), name))
        return redirect(url_for("web.ferien"))
    rows = conn.execute("""select h.*, s.name schule from holiday h left join school s on s.id=h.school_id
                           where h.datum_bis>=? order by h.datum_von""",
                        (date(heute().year - 1, 8, 1).isoformat(),)).fetchall()
    return render_template("ferien.html", rows=rows, laender=laender, bundeslaender=BUNDESLAENDER)


@bp.post("/ferien/<int:hid>/loeschen")
@login_required("eltern")
def ferien_loeschen(hid):
    conn = get_db()
    with conn:
        conn.execute("delete from holiday where id=? and quelle='manuell'", (hid,))
    return redirect(url_for("web.ferien"))


@bp.route("/einstellungen/arten", methods=["GET", "POST"])
@login_required("eltern")
def einstellungen_arten():
    conn = get_db()
    if request.method == "POST":
        if request.form.get("kategorie") in ("ausfall", "vertretung", "findet_statt"):
            with conn:
                conn.execute("""insert into art_mapping(art, kategorie, geprueft) values (?,?,1)
                                on conflict(art) do update set kategorie=excluded.kategorie, geprueft=1""",
                             (request.form["art"], request.form["kategorie"]))
        return redirect(url_for("web.einstellungen_arten"))
    with conn:
        conn.execute("""insert or ignore into art_mapping(art, kategorie, geprueft)
                        select distinct art, 'ausfall', 0 from vp_row where art is not null and art <> ''""")
    arten = conn.execute("select * from art_mapping order by geprueft, art").fetchall()
    return render_template("arten.html", arten=arten)


@bp.route("/setup/schueler", methods=["GET", "POST"], defaults={"sid": None})
@bp.route("/setup/schueler/<int:sid>", methods=["GET", "POST"])
@login_required("eltern")
def setup_schueler(sid):
    conn = get_db()
    student = None
    if sid is not None:
        student = conn.execute("select * from student where id=?", (sid,)).fetchone() or abort(404)
    if request.method == "POST":
        f = request.form
        values = [f["name"].strip(), int(f["klasse_id"]), f.get("lanis_user", "").strip() or None,
                  1 if f.get("fetch_enabled") else 0]
        pw = f.get("lanis_password", "")
        with conn:
            if values[2]:  # Lanis-Zugang: eine bisher von Hand erfasste Klasse wechselt ab heute zu Lanis
                from .wechsel import vor_lanis_zugang
                vor_lanis_zugang(conn, values[1], heute())
            if student is None:
                enc = crypto.encrypt(pw, current_app.config["KEY_FILE"]) if pw else None
                sid = conn.execute("""insert into student(name, klasse_id, lanis_user, fetch_enabled, lanis_password_enc)
                                      values (?,?,?,?,?)""", (*values, enc)).lastrowid
            else:
                conn.execute("update student set name=?, klasse_id=?, lanis_user=?, fetch_enabled=? where id=?",
                             (*values, sid))
                if pw:
                    conn.execute("update student set lanis_password_enc=? where id=?",
                                 (crypto.encrypt(pw, current_app.config["KEY_FILE"]), sid))
        if pw or student is None or student["klasse_id"] != values[1]:  # neu, neues Passwort oder Klassenwechsel
            erstabruf_im_hintergrund(current_app._get_current_object(), student_id=sid)
        return redirect(url_for("web.setup_schule"))
    return render_template("student_form.html", student=student,
                           klassen=conn.execute("select * from klasse order by name").fetchall())


def _abrufe_pro_woche(zeiten: dict) -> int:
    from .schedule import parse_windows
    n = 0
    for name, spec in zeiten.items():
        if name == "ferien":  # kein Lanis-Abruf
            continue
        try:
            n += sum(len(w.days) * ((w.end - w.start) // w.step + 1) for w in parse_windows(spec))
        except ValueError:
            pass
    return n


@bp.route("/einstellungen/abrufe", methods=["GET", "POST"])
@login_required("eltern")
def einstellungen_abrufe():
    from .fetcher import ABRUF_DEFAULTS, ABRUF_NAMEN, abrufzeiten
    from .schedule import parse_windows
    from .api import gleiche_herkunft
    conn = get_db()
    fehler = None
    if request.method == "POST":
        if not gleiche_herkunft():
            abort(403)
        neu = {n: request.form[n].strip() for n in ABRUF_DEFAULTS if n in request.form}
        for name, spec in neu.items():
            try:
                if spec and not parse_windows(spec):
                    raise ValueError(spec)
            except ValueError:
                fehler = f"Ungültige Abrufzeit bei „{ABRUF_NAMEN[name]}“: {spec}"
                break
        if fehler is None:
            with conn:
                for name, spec in neu.items():
                    if spec and spec != ABRUF_DEFAULTS[name]:
                        conn.execute("""insert into setting(key, value) values (?,?)
                                        on conflict(key) do update set value=excluded.value""", (f"abruf_{name}", spec))
                    else:
                        conn.execute("delete from setting where key=?", (f"abruf_{name}",))
            return redirect(url_for("web.einstellungen_abrufe"))
    eigene = {k[len("abruf_"):]: v for k, v in conn.execute(
        "select key, value from setting where key like 'abruf\\_%' escape '\\'")}
    gueltig = abrufzeiten(conn, current_app.config.get("FETCH_WINDOWS"))
    return render_template("abrufzeiten.html", namen=ABRUF_NAMEN, standard=ABRUF_DEFAULTS, eigene=eigene, fehler=fehler,
                           gueltig=gueltig,
                           pro_woche_standard=_abrufe_pro_woche(ABRUF_DEFAULTS),
                           pro_woche=_abrufe_pro_woche(gueltig))


@bp.get("/abrufe")
@login_required("eltern")
def abrufe():
    rows = get_db().execute("""select f.id, f.fetched_at, f.ok, f.error, f.same_as_fetch_id, k.name klasse,
                               (select count(*) from vp_row r join vp_day d on d.id=r.vp_day_id
                                where d.fetch_id=f.id) n
                               from vp_fetch f join klasse k on k.id=f.klasse_id
                               order by f.fetched_at desc, f.id desc limit 50""").fetchall()
    return render_template("fetches.html", rows=rows)


@bp.post("/abrufe/jetzt")
@login_required("eltern")
def abrufe_jetzt():
    run_all(get_db(), current_app.config["KEY_FILE"])
    return redirect(url_for("web.abrufe"))
