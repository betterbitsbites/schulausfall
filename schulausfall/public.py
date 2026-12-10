"""Öffentliche Klassenansicht über einen geheimen Link (/k/<token>), ohne Login.

Liest ausschließlich Klassendaten (export.klassen_stunden): keine Namen, Fehlzeiten, Schüler-Einträge,
Lehrkräfte oder freien Texte. Der Link ist pro Klasse neu erzeugbar (alter wird ungültig) und entfernbar."""
import secrets
import threading
import time
from collections import defaultdict, deque
from dataclasses import replace
from datetime import date, timedelta

from flask import Blueprint, abort, jsonify, make_response, redirect, render_template, request, url_for

from .auth import login_required
from .db import get_db
from .export import klassen_export, klassen_stunden
from .faecher import FAECHER
from .stats import aggregate, summe
from .status import lessons_range, naechster_unterrichtstag
from .terms import ensure_terms, term_for
from .web import heute, schuljahr_fuer

bp = Blueprint("public", __name__)

LIMIT, FENSTER = 60, 60.0  # Anfragen je Client und Minute
_zugriffe: dict[str, deque] = defaultdict(deque)
_lock = threading.Lock()
CACHE_SEK = 60.0
_cache: dict[tuple, tuple[float, object]] = {}  # (klasse_id, token, tag) -> (Zeit, Seitendaten)


def _client() -> str:
    # hinter Cloudflared steht die echte Adresse im Header; im LAN die direkte Verbindung
    return request.headers.get("CF-Connecting-IP") or request.remote_addr or "?"


def _zu_viele() -> bool:
    jetzt = time.monotonic()
    with _lock:
        q = _zugriffe[_client()]
        while q and jetzt - q[0] > FENSTER:
            q.popleft()
        q.append(jetzt)
        if len(_zugriffe) > 5000:  # Speicher begrenzen
            for k in [k for k, v in _zugriffe.items() if not v or jetzt - v[-1] > FENSTER]:
                del _zugriffe[k]
        return len(q) > LIMIT


@bp.before_request
def _rate_limit():
    if request.endpoint in ("public.klasse", "public.klasse_json") and _zu_viele():
        abort(429)


@bp.after_request
def _kopf(resp):
    if request.endpoint in ("public.klasse", "public.klasse_json"):
        resp.headers["Referrer-Policy"] = "no-referrer"   # Token nicht über Links weitergeben
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        resp.headers["Cache-Control"] = "private, max-age=60" if resp.status_code == 200 else "no-store"
    return resp


def _klasse_fuer(token: str):
    if not token or not token.startswith("kt_"):
        abort(404)
    k = get_db().execute("""select k.*, s.name school, s.id sid from klasse k join school s on s.id=k.school_id
                            where k.public_token=?""", (token,)).fetchone()
    if k is None:
        abort(404)
    return k


def _halbjahr(conn, k, d: date) -> tuple[date, date, str]:
    ensure_terms(conn, k["sid"], schuljahr_fuer(d))
    t = term_for(conn, k["sid"], d)
    if t:
        return date.fromisoformat(t["datum_von"]), date.fromisoformat(t["datum_bis"]), t["name"]
    return date(d.year, 1, 1), d, "dieses Jahr"


@bp.get("/k/<token>")
def klasse(token):
    conn = get_db()
    k = _klasse_fuer(token)
    d0 = heute()
    schluessel = (k["id"], token, d0)
    with _lock:
        treffer = _cache.get(schluessel)
    if treffer and time.monotonic() - treffer[0] < CACHE_SEK:
        return render_template("public.html", **treffer[1])
    tage = []
    for d, titel in ((d0, "Heute"), (naechster_unterrichtstag(conn, k["id"], d0), "Nächster Schultag")):
        tage.append({"titel": titel, "datum": d, "stunden": klassen_stunden(conn, k["id"], d, d)})
    von, bis, hj = _halbjahr(conn, k, d0)
    lessons = [replace(l, status="stattgefunden") if l.status == "gefehlt" else l
               for l in lessons_range(conn, k["id"], von, min(bis, d0))]
    zeilen = aggregate(lessons)
    stand = conn.execute("select max(fetched_at) from vp_fetch where klasse_id=? and ok=1", (k["id"],)).fetchone()[0]
    daten = dict(k=dict(k), tage=tage, zeilen=zeilen, gesamt=summe(zeilen), hj=hj, faecher=FAECHER, stand=stand)
    with _lock:
        if len(_cache) > 200:
            _cache.clear()
        _cache[schluessel] = (time.monotonic(), daten)
    return render_template("public.html", **daten)


@bp.get("/k/<token>.json")
def klasse_json(token):
    conn = get_db()
    k = _klasse_fuer(token)
    von, bis, _ = _halbjahr(conn, k, heute())
    return jsonify(klassen_export(conn, k["id"], von, min(bis, heute() + timedelta(days=7))))


# ---- Verwaltung (Eltern) ----

def _basis(conn) -> str:
    r = conn.execute("select value from setting where key='public_base_url'").fetchone()
    return (r[0] if r and r[0] else request.host_url).rstrip("/")


@bp.get("/einstellungen/klassenlinks")
@login_required("eltern")
def klassenlinks():
    conn = get_db()
    klassen = conn.execute("""select k.*, s.name school from klasse k join school s on s.id=k.school_id
                              order by k.schuljahr desc, k.name""").fetchall()
    gespeichert = conn.execute("select value from setting where key='public_base_url'").fetchone()
    return render_template("klassenlinks.html", klassen=klassen, basis=_basis(conn),
                           basis_gespeichert=gespeichert[0] if gespeichert else "")


@bp.post("/einstellungen/klassenlinks")
@login_required("eltern")
def klassenlinks_basis():
    from .api import gleiche_herkunft
    if not gleiche_herkunft():
        abort(403)
    basis = request.form.get("basis", "").strip().rstrip("/")
    if basis and not basis.startswith(("http://", "https://")):
        abort(400)
    conn = get_db()
    with conn:
        conn.execute("""insert into setting(key, value) values ('public_base_url', ?)
                        on conflict(key) do update set value=excluded.value""", (basis,))
    return redirect(url_for("public.klassenlinks"))


@bp.post("/einstellungen/klassenlinks/<int:kid>")
@login_required("eltern")
def klassenlink_aendern(kid):
    from .api import gleiche_herkunft
    if not gleiche_herkunft():
        abort(403)
    conn = get_db()
    neu = "kt_" + secrets.token_urlsafe(24) if request.form.get("aktion") == "erzeugen" else None
    with conn:
        conn.execute("update klasse set public_token=? where id=?", (neu, kid))
    return redirect(url_for("public.klassenlinks"))
