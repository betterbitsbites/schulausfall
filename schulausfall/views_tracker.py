"""Einstellungen → Tracker: Anmeldung je Schule, Vorschau mit Zustimmung, Senden, Protokoll."""
import json
import re
from datetime import datetime

from flask import Blueprint, abort, current_app, redirect, render_template, request, url_for

from . import tracker
from .auth import login_required
from .db import get_db
from .web import heute

bp = Blueprint("tracker", __name__)


def _herkunft_pruefen():
    from .api import gleiche_herkunft
    if not gleiche_herkunft():
        abort(403)


def _schule(sid: int):
    s = get_db().execute("select * from school where id=?", (sid,)).fetchone()
    if s is None:
        abort(404)
    return s


def _seite(fehler: dict | None = None, code: int = 200, meldung: dict | None = None):
    conn = get_db()
    schulen = conn.execute("select * from school order by name").fetchall()
    sendungen = {s["id"]: conn.execute("select * from tracker_sendung where school_id=? order by id desc limit 5",
                                       (s["id"],)).fetchall() for s in schulen}
    werte = dict(conn.execute("select key, value from setting where key in ('tracker_url', 'tracker_kontakt')"))
    return render_template("tracker.html", schulen=schulen, sendungen=sendungen, werte=werte,
                           fehlt={s["id"]: tracker.pflichtangaben_fehlen(s) for s in schulen},
                           schulformen=tracker.SCHULFORMEN, fehler=fehler or {}, meldung=meldung or {},
                           schulform={s["id"]: tracker._schulform(s["schulform"]) for s in schulen}), code


@bp.get("/einstellungen/tracker")
@login_required("eltern")
def seite():
    return _seite()


@bp.post("/einstellungen/tracker")
@login_required("eltern")
def einstellungen():
    _herkunft_pruefen()
    url = request.form.get("url", "").strip().rstrip("/")
    kontakt = request.form.get("kontakt", "").strip()
    if url and not re.fullmatch(r"https?://[^\s/]+(/[^\s]*)?", url):
        abort(400, "Adresse muss mit http:// oder https:// beginnen")
    if len(kontakt) > 200:
        abort(400, "Kontakt: höchstens 200 Zeichen")
    conn = get_db()
    with conn:
        for key, wert in (("tracker_url", url), ("tracker_kontakt", kontakt)):
            conn.execute("insert into setting(key, value) values (?, ?) "
                         "on conflict(key) do update set value=excluded.value", (key, wert))
    return redirect(url_for("tracker.seite"))


@bp.post("/einstellungen/tracker/<int:sid>/angaben")
@login_required("eltern")
def angaben(sid):
    _herkunft_pruefen()
    _schule(sid)
    kreis = request.form.get("kreis", "").strip()
    schulform = request.form.get("schulform", "")
    if not re.fullmatch(r"\d{5}", kreis):
        abort(400, "Kreisschlüssel: 5 Ziffern")
    if schulform not in tracker.SCHULFORMEN:
        abort(400, "Schulform unbekannt")
    conn = get_db()
    with conn:
        conn.execute("update school set kreis=?, schulform=? where id=?", (kreis, schulform, sid))
    return redirect(url_for("tracker.seite"))


@bp.post("/einstellungen/tracker/<int:sid>/anmelden")
@login_required("eltern")
def anmelden(sid):
    _herkunft_pruefen()
    _schule(sid)
    try:
        tracker.anmelden(get_db(), sid, current_app.config["KEY_FILE"])
    except tracker.TrackerFehler as e:
        return _seite({sid: f"Anmeldung fehlgeschlagen: {e}"}, 502)
    return redirect(url_for("tracker.vorschau", sid=sid))


@bp.post("/einstellungen/tracker/<int:sid>/status")
@login_required("eltern")
def status(sid):
    _herkunft_pruefen()
    _schule(sid)
    try:
        tracker.status_abfragen(get_db(), sid, current_app.config["KEY_FILE"])
    except tracker.TrackerFehler as e:
        return _seite({sid: str(e)}, 502)
    tracker.zugaenge_abgleichen(get_db(), sid, current_app.config["KEY_FILE"])
    return redirect(url_for("tracker.seite"))


@bp.post("/einstellungen/tracker/<int:sid>/bestaetigung")
@login_required("eltern")
def bestaetigung(sid):
    _herkunft_pruefen()
    _schule(sid)
    try:
        text = tracker.bestaetigung_anfordern(get_db(), sid, current_app.config["KEY_FILE"])
    except tracker.TrackerFehler as e:
        return _seite({sid: str(e)}, 502)
    return _seite(meldung={sid: text})


@bp.get("/einstellungen/tracker/<int:sid>/vorschau")
@login_required("eltern")
def vorschau(sid):
    s = _schule(sid)
    if not s["tracker_token_enc"]:
        return redirect(url_for("tracker.seite"))
    liste = tracker.meldungen(get_db(), sid, heute(), vorschau=True)
    teile = []
    for m in liste:
        stunden: dict[str, int] = {}
        for k in m["klassen"]:
            for t in k["tage"]:
                for st in t["stunden"]:
                    stunden[st["status"]] = stunden.get(st["status"], 0) + 1
        teile.append({"erfassung": m["erfassung"], "klassen": sum(1 for k in m["klassen"] if k["tage"]),
                      "tage": sorted({t["datum"] for k in m["klassen"] for t in k["tage"]}), "stunden": stunden,
                      "json": json.dumps(m, ensure_ascii=False, indent=2)})
    return render_template("tracker_vorschau.html", s=s, teile=teile)


@bp.post("/einstellungen/tracker/<int:sid>/zustimmung")
@login_required("eltern")
def zustimmung(sid):
    _herkunft_pruefen()
    s = _schule(sid)
    conn = get_db()
    with conn:
        if request.form.get("aktion") == "an" and s["tracker_token_enc"]:
            jetzt = datetime.now().isoformat(timespec="seconds")
            conn.execute("update school set tracker_zustimmung=?, tracker_zustimmung_plan=?, tracker_gestoppt=null "
                         "where id=?", (jetzt, jetzt, sid))
        else:
            conn.execute("update school set tracker_zustimmung=null, tracker_zustimmung_plan=null where id=?", (sid,))
    if request.form.get("aktion") == "an":
        tracker.zugaenge_abgleichen(conn, sid, current_app.config["KEY_FILE"])
    return redirect(url_for("tracker.seite"))


@bp.post("/einstellungen/tracker/<int:sid>/senden")
@login_required("eltern")
def senden(sid):
    _herkunft_pruefen()
    _schule(sid)
    tracker.senden(get_db(), sid, current_app.config["KEY_FILE"], heute())
    return redirect(url_for("tracker.seite"))


@bp.post("/einstellungen/tracker/<int:sid>/abmelden")
@login_required("eltern")
def abmelden(sid):
    _herkunft_pruefen()
    _schule(sid)
    conn = get_db()
    with conn:
        conn.execute("update school set tracker_instanz=null, tracker_token_enc=null, tracker_status=null, "
                     "tracker_bestaetigt=null, tracker_bestaetigung_noetig=0, "
                     "tracker_zustimmung=null, tracker_gestoppt=null where id=?", (sid,))
    return redirect(url_for("tracker.seite"))
