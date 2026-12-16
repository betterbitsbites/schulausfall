"""API-Tokens und JSON-API für Home Assistant (Bearer-Token)."""
import hashlib
import secrets
from datetime import datetime
from functools import wraps

from flask import Blueprint, abort, g, jsonify, make_response, redirect, render_template, request, url_for

from .auth import login_required
from .db import get_db
from .faecher import FAECHER
from .status import day_lessons
from .status import naechster_unterrichtstag
from .web import heute

bp = Blueprint("api", __name__)
WEBHOOK_VORLAGE = "http://homeassistant.local:8123/api/webhook/"  # ID ergänzt der Nutzer


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_token(conn, user_id: int, name: str, student_id: int | None = None) -> str:
    """student_id: Schlüssel sieht nur dieses Kind (Eltern brauchen dafür kein Schülerkonto anzulegen)."""
    token = "sa_" + secrets.token_urlsafe(32)
    with conn:
        conn.execute("insert into api_token(user_id, name, token_hash, created_at, student_id) values (?,?,?,?,?)",
                     (user_id, name or "Token", _hash(token), datetime.now().isoformat(timespec="seconds"), student_id))
    return token


def user_for_token(conn, token: str):
    if not token or not token.startswith("sa_"):
        return None
    row = conn.execute("""select u.*, t.id token_id, t.student_id token_student_id from api_token t join app_user u on u.id=t.user_id
                          where t.token_hash=?""", (_hash(token),)).fetchone()
    if row:
        with conn:
            conn.execute("update api_token set last_used=? where id=?",
                         (datetime.now().isoformat(timespec="minutes"), row["token_id"]))
    return row


def token_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        auth = request.headers.get("Authorization", "")
        user = user_for_token(get_db(), auth[7:].strip() if auth.startswith("Bearer ") else "")
        if user is None:
            return jsonify({"error": "unauthorized"}), 401
        g.user = user
        return view(*a, **kw)
    return wrapped


def sichtbare_schueler(conn, user) -> list:
    sql = """select st.*, k.schuljahr || '-' || k.name klasse from student st join klasse k on k.id=st.klasse_id"""
    if user["role"] == "schueler":
        return conn.execute(sql + " where st.id=?", (user["student_id"],)).fetchall()
    if "token_student_id" in user.keys() and user["token_student_id"] is not None:
        return conn.execute(sql + " where st.id=?", (user["token_student_id"],)).fetchall()
    return conn.execute(sql + " order by st.name").fetchall()


def status_payload(conn, s) -> dict:
    d0 = heute()
    tage = []
    for d, rel in ((d0, "heute"), (naechster_unterrichtstag(conn, s["klasse_id"], d0), "morgen")):
        ls = day_lessons(conn, s["klasse_id"], d, s["id"])
        tage.append({"datum": d.isoformat(), "relativ": rel, "vorab": any(l.vorab for l in ls),
                     "ausfaelle": sum(l.status == "ausgefallen" for l in ls),
                     "stunden": [{"stunde": l.stunde, "kurs": l.kurs, "fach": FAECHER.get(l.fach_key, l.fach_key),
                                  "status": l.status, "grund": l.grund} for l in ls]})
    return {"schueler": s["name"], "klasse": s["klasse"], "tage": tage}


def gleiche_herkunft() -> bool:
    """Browser-POSTs von fremden Seiten abweisen (Origin/Referer muss zum eigenen Host passen)."""
    from urllib.parse import urlparse
    quelle = request.headers.get("Origin") or request.headers.get("Referer")
    return not quelle or urlparse(quelle).netloc == request.host


@bp.get("/api/v1/schueler")
@token_required
def api_alle():
    conn = get_db()
    return jsonify([status_payload(conn, s) for s in sichtbare_schueler(conn, g.user)])


@bp.get("/api/v1/schueler/<int:sid>")
@token_required
def api_schueler(sid):
    conn = get_db()
    s = next((x for x in sichtbare_schueler(conn, g.user) if x["id"] == sid), None)
    if s is None:
        return jsonify({"error": "forbidden"}), 403
    return jsonify(status_payload(conn, s))


@bp.get("/api/v1/export")
@token_required
def api_export():
    """Versionierter Klassen-Export (Spec 9a) für die spätere Zentralinstanz; nur Eltern-Schlüssel ohne Kind-Beschränkung."""
    from datetime import date as _date
    from .export import klassen_export
    from .terms import ensure_terms, term_for
    from .web import schuljahr_fuer
    if g.user["role"] != "eltern" or g.user["token_student_id"] is not None:
        return jsonify({"error": "forbidden"}), 403
    conn = get_db()
    k = conn.execute("select id, school_id from klasse where id=?", (request.args.get("klasse", type=int),)).fetchone()
    if k is None:
        return jsonify({"error": "klasse unbekannt"}), 404
    try:
        von = _date.fromisoformat(request.args["von"]) if "von" in request.args else None
        bis = _date.fromisoformat(request.args["bis"]) if "bis" in request.args else None
    except ValueError:
        return jsonify({"error": "datum"}), 400
    if von is None or bis is None:
        d = heute()
        ensure_terms(conn, k["school_id"], schuljahr_fuer(d))
        t = term_for(conn, k["school_id"], d)
        von = von or (_date.fromisoformat(t["datum_von"]) if t else _date(d.year, 1, 1))
        bis = bis or d
    if bis < von or (bis - von).days > 400:
        return jsonify({"error": "zeitraum zu lang"}), 400
    return jsonify(klassen_export(conn, k["id"], von, bis))


PANEL_TEXT = {"ausgefallen": "fällt aus", "vertretung": "Vertretung", "gefehlt": "gefehlt"}


def panel_zeilen(stunden: list) -> list:
    """Abweichende Stunden fürs Panel; aufeinanderfolgende gleiche Stunden (Doppelstunden) als eine Zeile."""
    zeilen, letzte = [], None
    for l in stunden:
        if l["status"] not in PANEL_TEXT:
            letzte = None
            continue
        if (letzte and letzte["bis"] == l["stunde"] - 1
                and (letzte["fach"], letzte["status"], letzte["grund"]) == (l["fach"], l["status"], l["grund"])):
            letzte["bis"] = l["stunde"]
            continue
        letzte = {"von": l["stunde"], "bis": l["stunde"], "fach": l["fach"], "status": l["status"], "grund": l["grund"]}
        zeilen.append(letzte)
    return [{"stunden": f"{z['von']}." if z["von"] == z["bis"] else f"{z['von']}.–{z['bis']}.",
             "fach": z["fach"], "status": z["status"], "text": PANEL_TEXT[z["status"]], "grund": z["grund"]}
            for z in zeilen]


def _panel_tag(t: dict, d0) -> dict:
    from datetime import date as _date
    d = _date.fromisoformat(t["datum"])
    label = "Heute" if d == d0 else "Morgen" if (d - d0).days == 1 else ""
    kurz = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")[d.weekday()] + d.strftime(" %d.%m.")
    return {"label": label, "datum": kurz, "vorab": t["vorab"], "ausfaelle": t["ausfaelle"],
            "zeilen": panel_zeilen(t["stunden"])}


@bp.get("/panel/<token>")
def panel(token):
    """Kompakte Ansicht für ein HA-Dashboard (iframe). Token im Pfad, kein Cookie: HA und App sind verschiedene Hosts."""
    conn = get_db()
    user = user_for_token(conn, token)
    if user is None:
        return render_template("panel.html", fehler=True), 401
    d0 = heute()
    daten = []
    for s in sichtbare_schueler(conn, user):
        p = status_payload(conn, s)
        daten.append({"schueler": p["schueler"], "klasse": p["klasse"].split("-", 1)[-1],
                      "tage": [_panel_tag(t, d0) for t in p["tage"]]})
    return render_template("panel.html", daten=daten, fehler=False)


@bp.route("/einstellungen/tokens", methods=["GET"])
@login_required()
def tokens(neu=None):
    conn = get_db()
    rows = conn.execute("""select t.*, st.name fuer from api_token t left join student st on st.id=t.student_id
                           where t.user_id=? order by t.id""", (g.user["id"],)).fetchall()
    kinder = conn.execute("select id, name from student order by name").fetchall() if g.user["role"] == "eltern" else []
    return render_template("tokens.html", rows=rows, neu=neu, kinder=kinder)


@bp.post("/einstellungen/tokens/neu")
@login_required()
def token_neu():
    if not gleiche_herkunft():
        abort(403)
    conn = get_db()
    kind = None
    if g.user["role"] == "eltern" and request.form.get("student_id", "").isdigit():
        r = conn.execute("select id from student where id=?", (int(request.form["student_id"]),)).fetchone()
        kind = r["id"] if r else None
    tok = create_token(conn, g.user["id"], request.form.get("name", "").strip()[:60], kind)
    resp = make_response(tokens(neu=tok))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.post("/einstellungen/tokens/<int:tid>/loeschen")
@login_required()
def token_loeschen(tid):
    conn = get_db()
    with conn:
        conn.execute("delete from api_token where id=? and user_id=?", (tid, g.user["id"]))
    return redirect(url_for("api.tokens"))


@bp.route("/einstellungen/benachrichtigung", methods=["GET", "POST"])
@login_required("eltern")
def benachrichtigung(meldung=None):
    from .notify import webhook_url
    conn = get_db()
    if request.method == "POST":
        if not gleiche_herkunft():
            abort(403)
        url = request.form.get("url", "").strip().rstrip("/")
        if url and not url.startswith(("http://", "https://")):
            abort(400)
        if url.endswith("/api/webhook"):
            return render_template("benachrichtigung.html", url=url,
                                   meldung="Die Webhook-ID fehlt noch: bitte hinter /api/webhook/ ergänzen "
                                           "(dieselbe ID wie in der Home-Assistant-Automation).")
        with conn:
            conn.execute("""insert into setting(key, value) values ('ha_webhook_url', ?)
                            on conflict(key) do update set value=excluded.value""", (url,))
        return redirect(url_for("api.benachrichtigung"))
    return render_template("benachrichtigung.html", url=webhook_url(conn) or WEBHOOK_VORLAGE, meldung=meldung)


@bp.post("/einstellungen/benachrichtigung/test")
@login_required("eltern")
def benachrichtigung_test():
    from . import notify
    if not gleiche_herkunft():
        abort(403)
    conn = get_db()
    if "url" in request.form:  # Test-Knopf im selben Formular: Adresse im Feld erst speichern
        neu = request.form["url"].strip().rstrip("/")
        if neu and not neu.startswith(("http://", "https://")):
            abort(400)
        with conn:
            conn.execute("""insert into setting(key, value) values ('ha_webhook_url', ?)
                            on conflict(key) do update set value=excluded.value""", (neu,))
    url = notify.webhook_url(conn)
    if not url:
        meldung = "Keine Webhook-Adresse gespeichert."
    else:
        try:
            r = notify._post(url, json={"test": True, "text": "Test von schulausfall"}, timeout=10)
            meldung = "Test gesendet." if r.ok else f"Home Assistant antwortet mit {r.status_code}."
        except Exception as e:
            meldung = f"Nicht erreichbar ({type(e).__name__})."
    return render_template("benachrichtigung.html", url=url or WEBHOOK_VORLAGE, meldung=meldung)
