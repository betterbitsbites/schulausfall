import hashlib
import json
import logging
import threading
from dataclasses import asdict
from datetime import datetime

from . import crypto, db
from .lanis import LanisClient
from .vp_parser import parse_vp

log = logging.getLogger(__name__)
ABRUF_LOCK = threading.Lock()  # nie zwei Abrufe gleichzeitig (gleiches Lanis-Konto, Logout würde die andere Sitzung beenden)


def redact(msg: str, secret: str | None) -> str:
    return msg.replace(secret, "***") if secret else msg


def _credentials(conn, klasse_id: int):
    return conn.execute(
        """select s.lanis_user, s.lanis_password_enc, sc.lanis_school_id
           from student s join klasse k on k.id = s.klasse_id join school sc on sc.id = k.school_id
           where s.klasse_id = ? and s.fetch_enabled = 1
             and s.lanis_user is not null and s.lanis_password_enc is not null
           order by s.id limit 1""", (klasse_id,)).fetchone()


def run_fetch(conn, klasse_id: int, key_file: str, client_factory=LanisClient) -> int:
    """Einen Abruf für eine Klasse ausführen und speichern. Wirft nie."""
    now = datetime.now().replace(microsecond=0).isoformat()
    password = None
    html = None
    try:
        cred = _credentials(conn, klasse_id)
        if cred is None:
            raise RuntimeError("Kein Schüler mit Lanis-Zugang für diese Klasse")
        password = crypto.decrypt(cred["lanis_password_enc"], key_file)
        client = client_factory(cred["lanis_school_id"], cred["lanis_user"], password)
        try:
            client.login()
            html = client.get_vertretungsplan_html()
        finally:
            client.logout()
        days = parse_vp(html)
        digest = hashlib.sha256(json.dumps([asdict(d) for d in days], default=str).encode()).hexdigest()
        prev = conn.execute("""select id, coalesce(same_as_fetch_id, id) ref, content_hash from vp_fetch
                               where klasse_id=? and ok=1 order by fetched_at desc, id desc limit 1""",
                            (klasse_id,)).fetchone()
        with conn:
            if prev and prev["content_hash"] == digest:
                return conn.execute(
                    """insert into vp_fetch(klasse_id, fetched_at, ok, content_hash, same_as_fetch_id)
                       values (?,?,1,?,?)""", (klasse_id, now, digest, prev["ref"])).lastrowid
            cur = conn.execute("""insert into vp_fetch(klasse_id, fetched_at, ok, raw_html, content_hash)
                                  values (?,?,1,?,?)""", (klasse_id, now, html, digest))
            fid = cur.lastrowid
            for d in days:
                did = conn.execute(
                    "insert into vp_day(fetch_id, day, relative, last_updated) values (?,?,?,?)",
                    (fid, d.day.isoformat(), d.relative,
                     d.last_updated.isoformat() if d.last_updated else None)).lastrowid
                conn.executemany(
                    """insert into vp_row(vp_day_id, stunde_von, stunde_bis, klassen, vertretung, lehrkraft,
                       art, fach, fach_alt, raum, hinweis) values (?,?,?,?,?,?,?,?,?,?,?)""",
                    [(did, r.stunde_von, r.stunde_bis, ",".join(r.klassen), r.vertretung, r.lehrkraft,
                      r.art, r.fach, r.fach_alt, r.raum, r.hinweis) for r in d.rows])
        log.info("Abruf Klasse %s ok: %s Tage", klasse_id, len(days))
        return fid
    except Exception as e:  # noqa: BLE001 – Abruf darf den Scheduler nie stoppen
        error = redact(f"{type(e).__name__}: {e}", password)
        log.warning("Abruf Klasse %s fehlgeschlagen: %s", klasse_id, error)
        with conn:
            return conn.execute(
                "insert into vp_fetch(klasse_id, fetched_at, ok, error, raw_html) values (?,?,0,?,?)",
                (klasse_id, now, error, html)).lastrowid


def klassen_to_fetch(conn) -> list[int]:
    return [r[0] for r in conn.execute(
        """select distinct klasse_id from student where fetch_enabled = 1
           and lanis_user is not null and lanis_password_enc is not null order by klasse_id""")]


def run_all(conn, key_file: str, client_factory=LanisClient) -> list[int]:
    return [run_fetch(conn, k, key_file, client_factory) for k in klassen_to_fetch(conn)]


# Standard-Abrufzeiten: so wenige Lanis-Abrufe wie möglich (rund 60 pro Woche statt vorher über 600).
# Unter Einstellungen -> Abrufzeiten änderbar (Tabelle setting, Schlüssel abruf_<name>).
ABRUF_DEFAULTS = {
    "vp": "mo-fr 06:30-07:30/30; mo-fr 10:00-10:00/5; mo-fr 13:30-13:30/5; so-do 19:00-19:00/5",
    "plan": "mo-fr 06:00-08:00/60; mo-fr 13:00-13:00/5",
    "unterricht": "mo-fr 17:00-17:00/5",
    "ferien": "mo 05:00-05:00/5",
    "kalender": "mo 05:10-05:10/5",
    "dsb": "mo-fr 07:30-07:30/5; mo-fr 15:30-15:30/5; so-do 20:00-20:00/5",
    "tracker": "mo-fr 16:00-16:00/5; so-do 20:30-20:30/5",
}
ABRUF_NAMEN = {"vp": "Vertretungsplan", "plan": "Stundenplan", "unterricht": "Mein Unterricht (Inhalte, Anwesenheit)",
               "ferien": "Ferien und Feiertage (openholidaysapi.org, nicht Lanis)",
               "kalender": "Lanis-Schulkalender (bewegliche Ferientage)",
               "dsb": "DSBmobile (ganze Schule; ein Tag zählt nur mit Abruf am Tag selbst)",
               "tracker": "Senden an den Schulausfall-Tracker (nur mit Zustimmung, letzte 14 Tage)"}
_ALTER_VP_STANDARD = "mo-fr 06:30-13:30/5; mo-so 14:00-22:00/30"  # stand früher vom Installer in der env-Datei


def abrufzeiten(conn=None, env_vp: str | None = None) -> dict[str, str]:
    """Gültige Abrufzeiten: Einstellung > (Vertretungsplan) eigener Wert aus der env-Datei > Standard."""
    out = dict(ABRUF_DEFAULTS)
    if env_vp and env_vp.strip() != _ALTER_VP_STANDARD:
        out["vp"] = env_vp.strip()
    if conn is not None:
        for key, value in conn.execute("select key, value from setting where key like 'abruf\\_%' escape '\\'"):
            name = key[len("abruf_"):]
            if name in out and value:
                out[name] = value
    return out


# Abrufarten, für die ein Zugang eigene Zeiten haben kann (Einstellung abruf_<art>@student:<id> bzw. @school:<id>)
ZUGANG_ARTEN = {"vp": "student", "plan": "student", "unterricht": "student", "dsb": "school"}


def _fenster(spec: str, name: str):
    from .schedule import parse_windows
    try:
        return parse_windows(spec)
    except ValueError:
        log.warning("Abrufzeit %s ungültig, nutze Standard", name)
        return parse_windows(ABRUF_DEFAULTS[name])


def _ziele(conn, name: str) -> dict[int, list[str]]:
    """Abzurufende Einheiten (Klasse, Schüler oder Schule) -> Zugänge, deren Abrufzeiten gelten."""
    if name == "dsb":
        from .dsb import schulen_mit_dsb
        return {sid: [f"school:{sid}"] for sid in schulen_mit_dsb(conn)}
    rows = conn.execute("""select id, klasse_id from student where fetch_enabled=1 and lanis_user is not null
                           and lanis_password_enc is not null order by id""").fetchall()
    out: dict[int, list[str]] = {}
    for r in rows:
        out.setdefault(r["id"] if name == "unterricht" else r["klasse_id"], []).append(f"student:{r['id']}")
    return out


def faellige(conn, name: str, now: datetime, standard=None, env_vp: str | None = None) -> list[int]:
    """Einheiten, deren Abruf jetzt fällig ist: eigene Zeiten des Zugangs, sonst die Standardzeiten."""
    from .schedule import is_due
    standard = standard if standard is not None else _fenster(abrufzeiten(conn, env_vp)[name], name)
    eigene = {k[len(f"abruf_{name}@"):]: v for k, v in conn.execute(
        "select key, value from setting where key like ? and value<>''", (f"abruf_{name}@%",))}
    out = []
    for eid, zugaenge in _ziele(conn, name).items():
        fenster = [w for z in zugaenge if z in eigene for w in _fenster(eigene[z], name)]
        if any(z not in eigene for z in zugaenge):
            fenster += standard
        if is_due(now, fenster):
            out.append(eid)
    return out


def due_jobs(now: datetime, vp_windows=None, conn=None, env_vp: str | None = None) -> list[str]:
    from .schedule import is_due
    out = []
    for name, spec in abrufzeiten(conn, env_vp).items():
        standard = vp_windows if name == "vp" and vp_windows is not None else _fenster(spec, name)
        due = is_due(now, standard)
        if not due and conn is not None and name in ZUGANG_ARTEN:
            due = bool(faellige(conn, name, now, standard))  # eigene Zeiten eines Zugangs
        if due:
            out.append(name)
    return out


def _run_one(name: str, conn, key_file: str, school_id=None, klasse_id=None, student_id=None) -> None:
    """Einen Abruf gezielt für eine Schule/Klasse/einen Schüler ausführen (Erstabruf nach dem Anlegen)."""
    if name == "ferien":
        from . import holidays
        holidays.sync_all(conn, datetime.now().date())
    elif name == "kalender":
        from .schulkalender import sync_schulkalender
        sync_schulkalender(conn, school_id, key_file)
    elif name == "plan":
        from .views_plan import import_klassenplan
        import_klassenplan(conn, klasse_id, key_file)
    elif name == "vp":
        run_fetch(conn, klasse_id, key_file)
    elif name == "unterricht":
        from .unterricht import fetch_unterricht
        fetch_unterricht(conn, student_id, key_file)
    elif name == "dsb":
        from . import dsb
        dsb.abrufen(conn, school_id, key_file)


def erstabruf(conn, key_file: str, school_id: int | None = None, student_id: int | None = None) -> None:
    """Sofort nach dem Anlegen abrufen, statt auf das nächste Zeitfenster zu warten.
    Schule: Ferien. Schüler mit Lanis-Zugang: Ferien (falls noch keine), Schulkalender, Stundenplan,
    Vertretungsplan und Mein Unterricht. Ein Fehler beendet den Erstabruf (Lanis meist insgesamt nicht erreichbar)."""
    schritte: list[tuple[str, dict]] = []
    if student_id is not None:
        r = conn.execute("""select s.id, s.klasse_id, k.school_id, s.lanis_user, s.lanis_password_enc, s.fetch_enabled
                            from student s join klasse k on k.id=s.klasse_id where s.id=?""", (student_id,)).fetchone()
        if r is None:
            return
        if not conn.execute("select 1 from holiday where quelle='api'").fetchone():
            schritte.append(("ferien", {}))
        if r["lanis_user"] and r["lanis_password_enc"] and r["fetch_enabled"]:
            schritte += [("kalender", {"school_id": r["school_id"]}), ("plan", {"klasse_id": r["klasse_id"]}),
                         ("vp", {"klasse_id": r["klasse_id"]}), ("unterricht", {"student_id": r["id"]})]
    elif school_id is not None:
        schritte.append(("ferien", {}))
        if conn.execute("select 1 from school where id=? and dsb_user is not null and dsb_password_enc is not null",
                        (school_id,)).fetchone():
            schritte.append(("dsb", {"school_id": school_id}))
    with ABRUF_LOCK:
        for name, kw in schritte:
            try:
                _run_one(name, conn, key_file, **kw)
            except Exception as e:
                log.warning("Erstabruf %s: %s", name, type(e).__name__)
                return
    if student_id is not None:  # neuer Lanis-Zugang: gleich prüfen, ob ihn eine andere Instanz nutzt (#10)
        from . import tracker
        try:
            tracker.zugaenge_abgleichen(conn, r["school_id"], key_file)
        except Exception as e:  # noqa: BLE001 – Hinweis ist nur ein Zusatz
            log.info("Zugangsabgleich: %s", type(e).__name__)


def erstabruf_im_hintergrund(app, **ziel) -> None:
    if not app.config.get("SCHEDULER_ENABLED") or app.config.get("TESTING"):
        return
    def lauf():
        conn = db.connect(app.config["DB_PATH"])
        try:
            erstabruf(conn, app.config["KEY_FILE"], **ziel)
        finally:
            conn.close()
    threading.Thread(target=lauf, name="erstabruf", daemon=True).start()


def _run_job(name: str, conn, app, now: datetime | None = None) -> None:
    """Job ausführen; mit `now` nur für die Zugänge, die zu diesem Zeitpunkt fällig sind."""
    from . import holidays
    nur = (set(faellige(conn, name, now, env_vp=app.config.get("FETCH_WINDOWS")))
           if now is not None and name in ZUGANG_ARTEN else None)
    if name == "vp":
        for k in klassen_to_fetch(conn):
            if nur is None or k in nur:
                run_fetch(conn, k, app.config["KEY_FILE"])
        from .notify import notify_changes
        notify_changes(conn)
    elif name == "ferien":
        holidays.sync_all(conn, datetime.now().date())
    elif name == "kalender":
        from .schulkalender import sync_all
        sync_all(conn, app.config["KEY_FILE"])
    elif name == "unterricht":
        from .unterricht import fetch_unterricht
        for (sid,) in conn.execute("""select id from student where fetch_enabled=1 and lanis_user is not null
                                      and lanis_password_enc is not null""").fetchall():
            if nur is not None and sid not in nur:
                continue
            try:
                fetch_unterricht(conn, sid, app.config["KEY_FILE"])
            except Exception as e:
                log.warning("mein Unterricht Schüler %s: %s", sid, type(e).__name__)
    elif name == "dsb":
        from . import dsb
        for sid in dsb.schulen_mit_dsb(conn):
            if nur is not None and sid not in nur:
                continue
            dsb.abrufen(conn, sid, app.config["KEY_FILE"])
    elif name == "tracker":
        from . import tracker
        for sid in tracker.schulen_zum_senden(conn):
            try:
                tracker.status_abfragen(conn, sid, app.config["KEY_FILE"])
                tracker.zugaenge_abgleichen(conn, sid, app.config["KEY_FILE"])
                tracker.senden(conn, sid, app.config["KEY_FILE"], datetime.now().date())
            except Exception as e:  # eine Schule darf die anderen nicht blockieren
                log.warning("Tracker Schule %s: %s", sid, type(e).__name__)
    elif name == "plan":
        from .views_plan import import_klassenplan
        for kid in klassen_to_fetch(conn):
            if nur is not None and kid not in nur:
                continue
            try:
                vid = import_klassenplan(conn, kid, app.config["KEY_FILE"])
                if vid:
                    log.info("Stundenplan Klasse %s aktualisiert (Version %s)", kid, vid)
            except Exception as e:
                log.warning("Stundenplan Klasse %s: %s", kid, type(e).__name__)


def _job(app) -> None:
    first = not app.extensions.get("startup_done")
    app.extensions["startup_done"] = True
    conn = db.connect(app.config["DB_PATH"])
    try:
        jetzt = datetime.now().replace(second=0, microsecond=0)
        jobs = due_jobs(jetzt, conn=conn, env_vp=app.config.get("FETCH_WINDOWS"))
        if first and "ferien" not in jobs and not conn.execute("select 1 from holiday where quelle='api'").fetchone():
            jobs.append("ferien")
        if first and "kalender" not in jobs and not conn.execute("select 1 from holiday where quelle='lanis'").fetchone():
            jobs.append("kalender")
        with ABRUF_LOCK:
            for name in jobs:
                try:
                    _run_job(name, conn, app, jetzt)
                except Exception:  # ein Job darf die anderen nicht blockieren
                    log.exception("Job %s fehlgeschlagen", name)
    finally:
        conn.close()


def start_scheduler(app):
    from apscheduler.schedulers.background import BackgroundScheduler
    sched = BackgroundScheduler(timezone="Europe/Berlin")
    sched.add_job(_job, "cron", minute="*/5", args=[app], misfire_grace_time=120, coalesce=True,
                  max_instances=1)
    app.extensions["scheduler"] = sched
    sched.start()
    return sched
