"""DSBmobile: Zugang je Schule, Zuordnungen (Art → Kategorie, Fachkürzel → Fach), Schulübersicht, Meldungs-Vorschau."""
import re
from datetime import date

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, url_for

from . import crypto, dsb
from .auth import login_required
from .db import get_db
from .terms import ensure_terms, term_for
from .web import heute, schuljahr_fuer

bp = Blueprint("dsb", __name__)


def _herkunft_pruefen():
    from .api import gleiche_herkunft
    if not gleiche_herkunft():
        abort(403)


@bp.get("/einstellungen/dsb")
@login_required("eltern")
def zugang():
    conn = get_db()
    schulen = conn.execute("select * from school order by name").fetchall()
    abrufe = {s["id"]: conn.execute("select * from dsb_abruf where school_id=? order by id desc limit 5",
                                    (s["id"],)).fetchall() for s in schulen}
    return render_template("dsb_zugang.html", schulen=schulen, abrufe=abrufe)


@bp.post("/einstellungen/dsb/<int:sid>")
@login_required("eltern")
def zugang_aendern(sid):
    _herkunft_pruefen()
    conn = get_db()
    conn.execute("select 1 from school where id=?", (sid,)).fetchone() or abort(404)
    if request.form.get("aktion") == "entfernen":
        with conn:
            conn.execute("update school set dsb_user=null, dsb_password_enc=null where id=?", (sid,))
        return redirect(url_for("dsb.zugang"))
    user = request.form.get("user", "").strip()
    passwort = request.form.get("passwort", "")
    kreis = request.form.get("kreis", "").strip() or None
    if kreis is not None and not re.fullmatch(r"\d{5}", kreis):
        abort(400, "Kreisschlüssel: 5 Ziffern")
    if not user:
        abort(400, "Benutzer fehlt")
    with conn:
        conn.execute("update school set dsb_user=?, kreis=? where id=?", (user, kreis, sid))
        if passwort:
            conn.execute("update school set dsb_password_enc=? where id=?",
                         (crypto.encrypt(passwort, current_app.config["KEY_FILE"]), sid))
    if passwort:
        from .fetcher import erstabruf_im_hintergrund
        erstabruf_im_hintergrund(current_app._get_current_object(), school_id=sid)
    return redirect(url_for("dsb.zugang"))


@bp.route("/einstellungen/dsb/zuordnung", methods=["GET", "POST"])
@login_required("eltern")
def zuordnung():
    conn = get_db()
    if request.method == "POST":
        _herkunft_pruefen()
        if "art" in request.form:
            if request.form.get("kategorie") not in dsb.KATEGORIEN:
                abort(400)
            with conn:
                conn.execute("update dsb_art set kategorie=?, geprueft=1 where art=?",
                             (request.form["kategorie"], request.form["art"]))
        else:
            if request.form.get("fach") not in (*dsb.FAECHER, dsb.IGNORIEREN):
                abort(400)
            with conn:
                conn.execute("update dsb_fach set fach=?, geprueft=1 where school_id=? and code=?",
                             (request.form["fach"], request.form.get("school_id", type=int), request.form.get("code")))
        return redirect(url_for("dsb.zuordnung"))
    arten = conn.execute("""select a.*, (select count(*) from dsb_eintrag e where e.art=a.art) n from dsb_art a
                            order by a.geprueft, n desc, a.art""").fetchall()
    faecher = conn.execute("""select f.*, s.name schule, (select count(*) from dsb_eintrag e
                              where e.school_id=f.school_id and e.fach=f.code) n
                              from dsb_fach f join school s on s.id=f.school_id
                              order by f.geprueft, s.name, f.fach, f.code""").fetchall()
    return render_template("dsb_zuordnung.html", arten=arten, faecher=faecher, kategorien=dsb.KATEGORIEN,
                           kategorie_text=dsb.KATEGORIE_TEXT, fach_liste=(*dsb.FAECHER, dsb.IGNORIEREN))


def _zeitraum(conn, sid: int) -> tuple[date, date, str]:
    try:
        von, bis = date.fromisoformat(request.args["von"]), date.fromisoformat(request.args["bis"])
        if bis < von:
            abort(400)
        return von, bis, f"{von:%d.%m.%Y} – {bis:%d.%m.%Y}"
    except (KeyError, ValueError):
        pass
    d = heute()
    ensure_terms(conn, sid, schuljahr_fuer(d))
    t = term_for(conn, sid, d)
    if t:
        return date.fromisoformat(t["datum_von"]), date.fromisoformat(t["datum_bis"]), t["name"]
    von = date(d.year if d.month >= 8 else d.year - 1, 8, 1)
    return von, d, "dieses Schuljahr"


@bp.get("/schule/<int:sid>")
@login_required("eltern")
def schule(sid):
    conn = get_db()
    s = conn.execute("select * from school where id=?", (sid,)).fetchone() or abort(404)
    von, bis, titel = _zeitraum(conn, sid)
    a = dsb.auswertung(conn, sid, von, bis)
    stufen: dict[int, list] = {}
    for name, k in a["klassen"].items():
        stufen.setdefault(k["stufe"], []).append((name, k))
    offen = conn.execute("select count(*) from dsb_art where geprueft=0").fetchone()[0] + conn.execute(
        "select count(*) from dsb_fach where school_id=? and geprueft=0", (sid,)).fetchone()[0]
    letzter = conn.execute("select * from dsb_abruf where school_id=? order by id desc limit 1", (sid,)).fetchone()
    return render_template("dsb_schule.html", schule=s, titel=titel, von=von, bis=bis, a=a, stufen=sorted(stufen.items(), key=lambda x: (x[0] is None, x[0] or 0)),
                           melden=dsb.MELDEN, kategorie_text=dsb.KATEGORIE_TEXT, offen=offen, letzter=letzter,
                           halbjahr_vorbei=bis < heute())


@bp.get("/schule/<int:sid>/meldung.json")
@login_required("eltern")
def meldung(sid):
    conn = get_db()
    conn.execute("select 1 from school where id=?", (sid,)).fetchone() or abort(404)
    von, bis, _ = _zeitraum(conn, sid)
    resp = jsonify(dsb.meldung_v2(conn, sid, von, bis))
    resp.headers["Cache-Control"] = "no-store"
    return resp
