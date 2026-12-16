from datetime import date, timedelta

from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from .auth import login_required
from .db import get_db
from .faecher import FAECHER
from .status import lessons_range, plan_version_for
from .unterricht import LANIS_URL, _fach_von_kurs, gegenpruefung
from .views_kalender import resolve_ziel

bp = Blueprint("faecher", __name__)


@bp.get("/faecher-uebersicht")
@login_required()
def start():
    from flask import request
    from .navigation import erstes_kind
    kind = erstes_kind(get_db(), request.args, g.user)
    if kind:
        return redirect(url_for("faecher.uebersicht", ziel=f"s{kind}"))
    if g.user["role"] == "schueler":
        return redirect(url_for("faecher.uebersicht", ziel=f"s{g.user['student_id']}"))
    r = get_db().execute("select id from student order by name limit 1").fetchone()
    return redirect(url_for("faecher.uebersicht", ziel=f"s{r[0]}") if r else url_for("web.index"))


@bp.get("/faecher-uebersicht/<ziel>")
@login_required()
def uebersicht(ziel):
    z = resolve_ziel(ziel)
    if not z["student_id"]:
        abort(404)
    conn = get_db()
    heute = date.today()
    v = plan_version_for(conn, z["klasse_id"], heute)
    belegt = sorted(r[0] for r in conn.execute(
        "select kurs from enrollment where student_id=? and plan_version_id=?", (z["student_id"], v["id"]))) if v else []
    lanis = conn.execute("select * from lanis_kurs where student_id=? order by name", (z["student_id"],)).fetchall()
    lessons = lessons_range(conn, z["klasse_id"], heute - timedelta(days=60), heute + timedelta(days=1), z["student_id"])
    faecher = []
    fach_filter = request.args.get("fach", "")
    optionen = sorted(((k, FAECHER.get(f, f)) for k in belegt for f in [_fach_von_kurs(conn, z["school_id"], k)]),
                      key=lambda x: x[1].lower())
    for kurs in belegt:
        if fach_filter and kurs != fach_filter:
            continue
        ls = [l for l in lessons if l.kurs == kurs][-10:][::-1]
        bisher = [l for l in lessons if l.kurs == kurs and l.datum <= heute and l.status != "unbekannt"]
        lk = [x for x in lanis if x["kurs"] == kurs]
        eintraege = conn.execute(f"""select e.*, k.lanis_id from lanis_eintrag e join lanis_kurs k on k.id=e.lanis_kurs_id
                                     where e.lanis_kurs_id in ({",".join("?" * len(lk)) or "null"})
                                     order by e.datum desc, e.stunde_von desc limit 10""",
                                 [x["id"] for x in lk]).fetchall()
        fk = _fach_von_kurs(conn, z["school_id"], kurs)
        faecher.append({"kurs": kurs, "fach": FAECHER.get(fk, fk), "lessons": ls, "eintraege": eintraege,
                        "lanis": lk,
                        "n_stunden": len(bisher), "n_aus": sum(l.status == "ausgefallen" for l in bisher)})
    gegen = gegenpruefung(conn, z["student_id"])
    aktiv = gegen["aktiv"]
    alt_ids = {x["id"] for x in gegen["veraltet"]}
    plan_kurse = sorted({r[0] for r in conn.execute(
        "select distinct kurs from plan_entry where plan_version_id=?", (v["id"],))}) if v else []
    return render_template("faecher_uebersicht.html", z=z, faecher=faecher, gegen=gegen, aktiv=aktiv, alt_ids=alt_ids, optionen=optionen, fach_filter=fach_filter,
                           schueler=[(f"s{r['id']}", r["name"]) for r in conn.execute("select id, name from student order by name")]
                           if g.user["role"] == "eltern" else [],
                           plan_kurse=plan_kurse, lanis_url=LANIS_URL, hat_lanis=bool(lanis))


@bp.post("/faecher-uebersicht/<ziel>/zuordnung")
@login_required("eltern")
def zuordnung(ziel):
    z = resolve_ziel(ziel)
    conn = get_db()
    try:
        lk = int(request.form.get("lanis_kurs_id", ""))
    except ValueError:
        abort(400)
    kurs = request.form.get("kurs") or None
    with conn:
        if kurs == "__auto__":
            conn.execute("update lanis_kurs set kurs_manuell=0 where id=? and student_id=?", (lk, z["student_id"]))
        else:
            conn.execute("update lanis_kurs set kurs=?, kurs_manuell=1 where id=? and student_id=?",
                         (kurs, lk, z["student_id"]))
    if kurs == "__auto__":
        from .unterricht import auto_zuordnen
        auto_zuordnen(conn, z["student_id"])
    return redirect(url_for("faecher.uebersicht", ziel=ziel))
