"""Einrichten: Zugänge (Lanis je Kind, DSBmobile je Schule, Von Hand je Klasse), Ferien, Einstellungen; Erststart."""
import ipaddress
import re
from datetime import date

from flask import Blueprint, abort, redirect, render_template, request, session, url_for
from werkzeug.security import generate_password_hash

from .auth import login_required
from .db import get_db
from .fetcher import erstabruf_im_hintergrund
from .schools import lookup_school
from .status import MANUELL_SQL, ist_manuell

bp = Blueprint("einrichten", __name__)


def _letzter_lanis(conn, klasse_id):
    return conn.execute("""select fetched_at zeit, ok, error fehler from vp_fetch where klasse_id=?
                           order by fetched_at desc, id desc limit 1""", (klasse_id,)).fetchone()


def _letzter_dsb(conn, school_id):
    return conn.execute("""select zeit, ok, fehler from dsb_abruf where school_id=?
                           order by zeit desc, id desc limit 1""", (school_id,)).fetchone()


def zugaenge(conn) -> list[dict]:
    out = []
    for r in conn.execute(f"""select st.id, st.name, st.fetch_enabled, st.lanis_doppelt, k.id klasse_id, k.name klasse, s.name schule
                              from student st join klasse k on k.id=st.klasse_id join school s on s.id=k.school_id
                              where st.lanis_user is not null and st.lanis_user<>'' order by s.name, st.name"""):
        out.append({"art": "lanis", "id": r["id"], "titel": f"{r['name']} · {r['klasse']}", "schule": r["schule"],
                    "aktiv": bool(r["fetch_enabled"]), "letzter": _letzter_lanis(conn, r["klasse_id"]),
                    "doppelt": r["lanis_doppelt"]})
    for s in conn.execute("select id, name from school where dsb_user is not null order by name"):
        out.append({"art": "dsb", "id": s["id"], "titel": "Vertretungsplan der Schule", "schule": s["name"],
                    "aktiv": True, "letzter": _letzter_dsb(conn, s["id"])})
    for k in conn.execute(f"""select k.id, k.name, s.name schule from klasse k join school s on s.id=k.school_id
                              where {MANUELL_SQL.format(k='k.id')} order by s.name, k.name"""):
        out.append({"art": "manuell", "id": k["id"], "titel": f"Klasse {k['name']}", "schule": k["schule"],
                    "aktiv": True, "letzter": None})
    # Klassen, die weder Lanis noch „Von Hand“ sind, z. B. nach dem Klassenwechsel des Lanis-Kindes (#13):
    # Daten bleiben, die Klasse soll erreichbar bleiben.
    erfasst = {(z["art"], z["id"]) for z in out}
    lanis_klassen = {r[0] for r in conn.execute(
        "select klasse_id from student where lanis_user is not null and lanis_user<>''")}
    for k in conn.execute("""select k.id, k.name, k.schuljahr, s.name schule from klasse k
                             join school s on s.id=k.school_id order by k.schuljahr desc, s.name, k.name"""):
        if k["id"] not in lanis_klassen and ("manuell", k["id"]) not in erfasst:
            out.append({"art": "ohne", "id": k["id"], "titel": f"Klasse {k['name']} ({k['schuljahr']})",
                        "schule": k["schule"], "aktiv": False, "letzter": _letzter_lanis(conn, k["id"])})
    return out


@bp.get("/einrichten")
@login_required("eltern")
def start():
    return render_template("einrichten.html", zugaenge=zugaenge(get_db()))


@bp.get("/einrichten/zugang/<art>/<int:oid>")
@login_required("eltern")
def zugang(art, oid):
    conn = get_db()
    z = next((x for x in zugaenge(conn) if x["art"] == art and x["id"] == oid), None)
    if z is None:
        abort(404)
    if art == "lanis":
        st = conn.execute("""select st.*, k.school_id from student st join klasse k on k.id=st.klasse_id
                             where st.id=?""", (oid,)).fetchone()
        links = [("Zugangsdaten und Abruf an/aus", f"/setup/schueler/{oid}"), ("Stundenplan", f"/plan/{st['klasse_id']}"),
                 ("Belegung (Wahlkurse)", f"/belegung/{oid}"), ("Fächerzuordnung", f"/faecher/{st['school_id']}"),
                 ("Halbjahre", f"/zeitabschnitte/{st['school_id']}"), ("Klasse bearbeiten", f"/setup/klasse/{st['klasse_id']}"),
                 ("Nicht zugeordnete Vertretungsplan-Zeilen", "/abrufe/nicht-zugeordnet")]
        protokoll = conn.execute("""select fetched_at zeit, ok, error fehler, same_as_fetch_id from vp_fetch
                                    where klasse_id=? order by fetched_at desc, id desc limit 10""",
                                 (st["klasse_id"],)).fetchall()
    elif art == "dsb":
        links = [("Zugangsdaten", "/einstellungen/dsb"), ("Klassen-Zuordnung", "/einstellungen/dsb/zuordnung"),
                 ("Auswertung der Schule", f"/schule/{oid}"), ("Halbjahre", f"/zeitabschnitte/{oid}")]
        protokoll = conn.execute("""select zeit, ok, fehler, null same_as_fetch_id from dsb_abruf where school_id=?
                                    order by zeit desc, id desc limit 10""", (oid,)).fetchall()
    elif art == "ohne":
        links = [("Kalender", f"/kalender/k{oid}"), ("Statistik", f"/statistik/k{oid}"), ("Stundenplan", f"/plan/{oid}"),
                 ("Klasse bearbeiten", f"/setup/klasse/{oid}"), ("Schulen, Klassen, Kinder", "/setup/schule")]
        protokoll = []
    else:
        kind = conn.execute("select id from student where klasse_id=? order by id limit 1", (oid,)).fetchone()
        links = [("Stundenplan", f"/plan/{oid}"), ("Klasse bearbeiten (Tracking ab)", f"/setup/klasse/{oid}"),
                 ("Kind", f"/setup/schueler/{kind['id']}" if kind else "/setup/schueler"),
                 ("Kalender (Ausfälle antippen)", f"/kalender/k{oid}")]
        protokoll = []
    from .web import heute
    klasse = conn.execute("""select k.name, s.lanis_school_id, s.dsb_user from klasse k join school s on s.id=k.school_id
                             where k.id=?""", (oid if art in ("manuell", "ohne") else st["klasse_id"] if art == "lanis" else 0,)).fetchone()
    kinder = conn.execute("select count(*) from student where klasse_id=?", (oid,)).fetchone()[0] if art == "ohne" else 0
    return render_template("zugang.html", z=z, links=links, protokoll=protokoll, klasse=klasse, heute=heute(), kinder=kinder,
                           **_zeiten_kontext(conn, art, oid))


def _zeiten_kontext(conn, art: str, oid: int, fehler: str | None = None, werte: dict | None = None) -> dict:
    from .fetcher import ABRUF_NAMEN, ZUGANG_ARTEN, abrufzeiten
    if art in ("manuell", "ohne"):
        return {"zeiten": []}
    ziel = f"{ZUGANG_ARTEN['dsb' if art == 'dsb' else 'vp']}:{oid}"
    standard = abrufzeiten(conn)
    zeilen = []
    for name in (n for n, t in ZUGANG_ARTEN.items() if (n == "dsb") == (art == "dsb")):
        row = conn.execute("select value from setting where key=?", (f"abruf_{name}@{ziel}",)).fetchone()
        eigen = (werte or {}).get(name, row[0] if row else "")
        zeilen.append({"name": name, "text": ABRUF_NAMEN[name], "eigen": eigen, "standard": standard[name]})
    return {"zeiten": zeilen, "zeiten_fehler": fehler}


@bp.post("/einrichten/zugang/<art>/<int:oid>/abrufzeiten")
@login_required("eltern")
def abrufzeiten_speichern(art, oid):
    """Eigene Abrufzeiten eines Zugangs; leeres Feld = Standard verwenden."""
    from .api import gleiche_herkunft
    from .fetcher import ZUGANG_ARTEN
    from .schedule import parse_windows
    if not gleiche_herkunft():
        abort(403)
    conn = get_db()
    if art not in ("lanis", "dsb") or not any(x["art"] == art and x["id"] == oid for x in zugaenge(conn)):
        abort(404)
    ziel = f"{'school' if art == 'dsb' else 'student'}:{oid}"
    namen = [n for n in ZUGANG_ARTEN if (n == "dsb") == (art == "dsb")]
    werte = {n: request.form.get(n, "").strip() for n in namen}
    for n, v in werte.items():
        if v:
            try:
                parse_windows(v)
            except ValueError as e:
                z = next(x for x in zugaenge(conn) if x["art"] == art and x["id"] == oid)
                return render_template("zugang.html", z=z, links=[], protokoll=[],
                                       **_zeiten_kontext(conn, art, oid, f"{n}: {e}", werte)), 400
    with conn:
        for n, v in werte.items():
            if v:
                conn.execute("insert into setting(key,value) values (?,?) on conflict(key) do update set value=excluded.value",
                             (f"abruf_{n}@{ziel}", v))
            else:
                conn.execute("delete from setting where key=?", (f"abruf_{n}@{ziel}",))
    return redirect(url_for("einrichten.zugang", art=art, oid=oid))


@bp.post("/einrichten/zugang/<art>/<int:oid>/abrufen")
@login_required("eltern")
def jetzt_abrufen(art, oid):
    """Nur diesen Zugang sofort abrufen (Lanis: die Klasse des Kindes, DSBmobile: die Schule)."""
    from flask import current_app
    from . import dsb, fetcher
    _herkunft()
    conn = get_db()
    if art not in ("lanis", "dsb") or not any(x["art"] == art and x["id"] == oid for x in zugaenge(conn)):
        abort(404)
    key = current_app.config["KEY_FILE"]
    with fetcher.ABRUF_LOCK:
        if art == "dsb":
            dsb.abrufen(conn, oid, key)
        else:
            kid = conn.execute("select klasse_id from student where id=?", (oid,)).fetchone()[0]
            fetcher.run_fetch(conn, kid, key)
    return redirect(url_for("einrichten.zugang", art=art, oid=oid))


def _ab(f) -> date:
    """Wechseltag, höchstens heute (ein Wechsel in der Zukunft passte nicht zum sofort geänderten Zugang)."""
    from .web import heute
    try:
        return min(date.fromisoformat(f.get("ab", "")), heute())
    except ValueError:
        return heute()


@bp.post("/einrichten/zugang/manuell/<int:kid>/lanis")
@login_required("eltern")
def zu_lanis(kid):
    """Klasse „Von Hand“ auf Lanis umstellen: Tage vor `ab` bleiben von Hand erfasst, Stundenplan bleibt als ältere Version."""
    from flask import current_app
    from . import crypto
    from .wechsel import klasse_umziehen, wechsel_setzen
    _herkunft()
    conn = get_db()
    k = conn.execute("""select k.*, s.name schule from klasse k join school s on s.id=k.school_id
                        where k.id=?""", (kid,)).fetchone()
    if k is None or not ist_manuell(conn, kid):
        abort(404)
    f = request.form
    nr, name, user, pw = (f.get("schulnummer", "").strip(), f.get("klasse", "").strip()[:20],
                          f.get("lanis_user", "").strip(), f.get("lanis_password", ""))
    if not (re.fullmatch(r"\d{1,8}", nr) and name and user and pw):
        abort(400, "Schulnummer, Klasse, Lanis-Benutzer und Passwort angeben.")
    kind = conn.execute("select id from student where klasse_id=? order by id limit 1", (kid,)).fetchone() or abort(400)
    ab = _ab(f)
    with conn:
        andere = conn.execute("select id from school where lanis_school_id=? and id<>?", (nr, k["school_id"])).fetchone()
        ziel = andere["id"] if andere else k["school_id"]
        if conn.execute("select 1 from klasse where school_id=? and name=? and id<>?", (ziel, name, kid)).fetchone():
            abort(400, f"Die Klasse {name} gibt es an dieser Schule schon.")
        if andere:
            klasse_umziehen(conn, kid, ziel)
        else:
            info = (lookup_school(nr) or {}) if k["schule"] == PLATZHALTER_SCHULE else {}
            conn.execute("update school set lanis_school_id=?, name=coalesce(?, name), ort=coalesce(?, ort) where id=?",
                         (nr, info.get("name"), info.get("ort"), ziel))
        conn.execute("update klasse set name=? where id=?", (name, kid))
        wechsel_setzen(conn, kid, ab, "lanis")
        conn.execute("update student set lanis_user=?, lanis_password_enc=?, fetch_enabled=1 where id=?",
                     (user, crypto.encrypt(pw, current_app.config["KEY_FILE"]), kind["id"]))
    erstabruf_im_hintergrund(current_app._get_current_object(), student_id=kind["id"])
    return redirect(url_for("einrichten.zugang", art="lanis", oid=kind["id"]))


@bp.post("/einrichten/zugang/ohne/<int:kid>/von-hand")
@login_required("eltern")
def ohne_zu_von_hand(kid):
    """Klasse ohne Zugang (#13) ab `ab` von Hand weiterführen; braucht ein Kind in der Klasse."""
    from .wechsel import wechsel_setzen
    _herkunft()
    conn = get_db()
    if not any(x["art"] == "ohne" and x["id"] == kid for x in zugaenge(conn)):
        abort(404)
    if not conn.execute("select 1 from student where klasse_id=?", (kid,)).fetchone():
        abort(400, "Der Klasse ist kein Kind zugeordnet.")
    with conn:
        wechsel_setzen(conn, kid, _ab(request.form), "manuell")
    return redirect(url_for("einrichten.zugang", art="manuell", oid=kid))


@bp.post("/einrichten/zugang/lanis/<int:sid>/von-hand")
@login_required("eltern")
def zu_von_hand(sid):
    """Lanis-Zugang fällt weg: Zugangsdaten der Klasse löschen, ab `ab` wieder von Hand erfassen."""
    from .wechsel import wechsel_setzen
    _herkunft()
    conn = get_db()
    st = conn.execute("select klasse_id from student where id=?", (sid,)).fetchone() or abort(404)
    with conn:
        wechsel_setzen(conn, st["klasse_id"], _ab(request.form), "manuell")
        conn.execute("""update student set lanis_user=null, lanis_password_enc=null, fetch_enabled=0
                        where klasse_id=?""", (st["klasse_id"],))
    return redirect(url_for("einrichten.zugang", art="manuell", oid=st["klasse_id"]))


@bp.get("/einstellungen")
@login_required("eltern")
def einstellungen():
    return render_template("einstellungen.html")


# ---------------------------------------------------------------- Erster Start

from .wechsel import PLATZHALTER_SCHULE  # noqa: E402
HEIMNETZE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7", "fe80::/10")]
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def _heimnetz() -> bool:
    """Nur direkt aus dem Heimnetz: private Adresse und nicht über einen Tunnel/Proxy weitergeleitet."""
    if request.headers.get("CF-Connecting-IP") or request.headers.get("X-Forwarded-For"):
        return False
    try:
        ip = ipaddress.ip_address(request.remote_addr or "")
    except ValueError:
        return False
    return ip.is_loopback or any(ip in n for n in HEIMNETZE if n.version == ip.version)


def willkommen_offen(conn) -> bool:
    return _heimnetz() and conn.execute("select 1 from app_user limit 1").fetchone() is None


def konto_anlegen(conn, email: str, pw: str) -> int | None:
    """Erstes Konto anlegen; Prüfung und Anlage in einer Schreibsperre, damit nie zwei entstehen."""
    h = generate_password_hash(pw)
    conn.execute("begin immediate")
    try:
        if conn.execute("select 1 from app_user limit 1").fetchone():
            conn.rollback()
            return None
        uid = conn.execute("insert into app_user(username, password_hash, role) values (?,?,'eltern')",
                           (email, h)).lastrowid
        conn.commit()
        return uid
    except Exception:
        conn.rollback()
        raise


def _herkunft():
    from .api import gleiche_herkunft
    if not gleiche_herkunft():
        abort(403)


@bp.route("/willkommen", methods=["GET", "POST"])
def willkommen():
    conn = get_db()
    if not willkommen_offen(conn):
        abort(404)
    if request.method == "GET":
        return render_template("willkommen.html")
    _herkunft()
    f = request.form
    email, pw = f.get("email", "").strip().lower(), f.get("passwort", "")
    fehler = ("Bitte eine gültige E-Mail-Adresse eingeben." if not _EMAIL.fullmatch(email) else
              "Das Passwort braucht mindestens 8 Zeichen." if len(pw) < 8 else
              "Die Passwörter stimmen nicht überein." if pw != f.get("passwort2", "") else None)
    if fehler:
        return render_template("willkommen.html", fehler=fehler, email=email), 400
    uid = konto_anlegen(conn, email, pw)
    if uid is None:
        abort(404)
    session.clear()
    session["user_id"] = uid
    session.permanent = True
    return redirect(url_for("einrichten.erststart"))


def _start_klasse(conn, neu: bool = False) -> int:
    """Klasse des Erststarts; legt Schule, Klasse, Kind und leeren Plan „von Hand“ an, wenn nötig."""
    from .views_plan import save_version
    from .web import schuljahr_fuer
    row = conn.execute("select value from setting where key='start_klasse'").fetchone()
    if row and not neu and conn.execute("select 1 from klasse where id=?", (int(row[0]),)).fetchone():
        return int(row[0])
    heute = date.today()
    with conn:
        sid = conn.execute("insert into school(name, lanis_school_id) values (?, '')", (PLATZHALTER_SCHULE,)).lastrowid
        kid = conn.execute("insert into klasse(school_id, name, schuljahr, tracking_start) values (?,?,?,?)",
                           (sid, "Meine Klasse", schuljahr_fuer(heute), heute.isoformat())).lastrowid
        conn.execute("insert into student(name, klasse_id) values ('Mein Kind', ?)", (kid,))
        conn.execute("insert into setting(key,value) values ('start_klasse',?) "
                     "on conflict(key) do update set value=excluded.value", (str(kid),))
    save_version(conn, kid, heute, [], "manuell")
    return kid


def _version(conn, kid: int) -> int:
    return conn.execute("select id from plan_version where klasse_id=? order by gueltig_ab desc limit 1",
                        (kid,)).fetchone()[0]


@bp.get("/start")
@login_required("eltern")
def erststart():
    from .faecher import FAECHER
    from .views_plan import TAGE
    conn = get_db()
    kid = _start_klasse(conn)
    alias = {r[0]: r[1] for r in conn.execute(
        "select kurs_norm, fach_key from course_alias a join klasse k on k.school_id=a.school_id where k.id=?", (kid,))}
    from .faecher import norm_kurs
    raster = {(e["wochentag"], e["stunde"]): FAECHER.get(alias.get(norm_kurs(e["kurs"])), e["kurs"])
              for e in conn.execute("select * from plan_entry where plan_version_id=?", (_version(conn, kid),))}
    return render_template("start_plan.html", raster=raster, tage=TAGE, stunden=range(1, 11),
                           klasse=conn.execute("select * from klasse where id=?", (kid,)).fetchone())


@bp.post("/start/neu")
@login_required("eltern")
def start_neu():
    """Weiterer Zugang „von Hand“: neue Platzhalter-Schule mit Klasse und Kind."""
    _herkunft()
    _start_klasse(get_db(), neu=True)
    return redirect(url_for("einrichten.erststart"))


def angaben_offen(conn) -> bool:
    """Erinnerung an die Angaben, solange die Klasse des Erststarts noch in der Platzhalter-Schule liegt."""
    row = conn.execute("""select 1 from setting st join klasse k on k.id=cast(st.value as integer)
                          join school s on s.id=k.school_id where st.key='start_klasse'
                          and s.name=? and s.lanis_school_id=''""", (PLATZHALTER_SCHULE,)).fetchone()
    return row is not None


@bp.route("/start/fach", methods=["GET", "POST"])
@login_required("eltern")
def start_fach():
    from .faecher import FAECHER
    from .views_plan import TAGE, zelle_aus, zelle_setzen
    conn = get_db()
    kid = _start_klasse(conn)
    if request.method == "GET":
        wt, st = zelle_aus(request.args)
        return render_template("start_fach.html", wt=wt, st=st, tag=TAGE[wt], faecher=FAECHER)
    _herkunft()
    wt, st = zelle_aus(request.form)
    fach = request.form.get("fach", "")
    if fach and fach not in FAECHER:
        abort(400)
    zelle_setzen(conn, _version(conn, kid), wt, st, fach)
    return redirect(url_for("einrichten.erststart"))


@bp.route("/start/angaben", methods=["GET", "POST"])
@login_required("eltern")
def start_angaben():
    from .web import SCHULFORMEN
    conn = get_db()
    kid = _start_klasse(conn)
    k = conn.execute("""select k.*, s.name schule, s.schulform, s.lanis_school_id from klasse k
                        join school s on s.id=k.school_id where k.id=?""", (kid,)).fetchone()
    kind = conn.execute("select * from student where klasse_id=? order by id limit 1", (kid,)).fetchone()
    andere = conn.execute("select id, name from school where id<>? order by name", (k["school_id"],)).fetchall()
    if request.method == "GET":
        return render_template("start_angaben.html", k=k, kind=kind, andere=andere, schulformen=SCHULFORMEN)
    _herkunft()
    f = request.form
    with conn:
        if f.get("kind", "").strip() and kind:
            conn.execute("update student set name=? where id=?", (f["kind"].strip()[:60], kind["id"]))
        if f.get("klasse", "").strip():
            conn.execute("update klasse set name=? where id=?", (f["klasse"].strip()[:20], kid))
        ziel = f.get("schule_id", type=int)
        if ziel and any(a["id"] == ziel for a in andere):
            from .wechsel import klasse_umziehen
            klasse_umziehen(conn, kid, ziel)
        else:
            schulform = f.get("schulform", "")
            conn.execute("update school set name=?, schulform=?, lanis_school_id=? where id=?",
                         (f.get("schule", "").strip()[:120] or k["schule"],
                          schulform if schulform in SCHULFORMEN else k["schulform"],
                          f.get("schulnummer", "").strip()[:20] or k["lanis_school_id"], k["school_id"]))
    return redirect(url_for("web.index"))
