"""Abruf Lanis „mein Unterricht“ je Schüler (höchstens alle 2 h) und Zuordnung Lanis-Kurs ↔ Stundenplan-Kurs."""
import logging
from datetime import date, datetime, timedelta

from . import crypto
from .faecher import norm_kurs, vorschlag
from .lanis import LanisClient, LanisError
from .status import plan_version_for
from .unterricht_parser import fach_aus_name, parse_kurs, parse_uebersicht

log = logging.getLogger(__name__)
INTERVALL = timedelta(hours=2)
LANIS_URL = "https://start.schulportal.hessen.de/meinunterricht.php?a=sus_view&id={}"


def _setting(conn, key):
    r = conn.execute("select value from setting where key=?", (key,)).fetchone()
    return r[0] if r else None


def fetch_unterricht(conn, student_id: int, key_file: str, client_factory=LanisClient,
                     now: datetime | None = None) -> bool:
    """True, wenn abgerufen wurde. Wirft bei Lanis-Fehlern LanisError; Drosselung -> False."""
    now = now or datetime.now()
    s = conn.execute("""select st.*, sc.lanis_school_id from student st join klasse k on k.id=st.klasse_id
                        join school sc on sc.id=k.school_id where st.id=?""", (student_id,)).fetchone()
    if s is None or not s["lanis_user"] or not s["lanis_password_enc"]:
        return False
    key = f"last_unterricht_{student_id}"
    last = _setting(conn, key)
    if last and now - datetime.fromisoformat(last) < INTERVALL:
        return False
    client = client_factory(s["lanis_school_id"], s["lanis_user"], crypto.decrypt(s["lanis_password_enc"], key_file))
    try:
        client.login()
        if hasattr(client, "enable_decryption"):
            try:
                client.enable_decryption()
            except LanisError as e:
                log.warning("Lanis-Entschlüsselung nicht möglich (Anwesenheit fehlt): %s", e)
        kurse = parse_uebersicht(client.get_page("/meinunterricht.php"))
        seiten = {k.lanis_id: parse_kurs(client.get_page(f"/meinunterricht.php?a=sus_view&id={k.lanis_id}"))
                  for k in kurse}
    finally:
        client.logout()
    with conn:
        conn.execute("update lanis_kurs set aktiv=0 where student_id=?", (student_id,))
        for k in kurse:
            conn.execute("""insert into lanis_kurs(student_id, lanis_id, name, lehrkraft, aktiv) values (?,?,?,?,1)
                            on conflict(student_id, lanis_id) do update set name=excluded.name,
                            lehrkraft=excluded.lehrkraft, aktiv=1""", (student_id, k.lanis_id, k.name, k.lehrkraft))
            lk = conn.execute("select id from lanis_kurs where student_id=? and lanis_id=?",
                              (student_id, k.lanis_id)).fetchone()[0]
            for e in seiten[k.lanis_id]:
                conn.execute("""insert into lanis_eintrag(lanis_kurs_id, datum, stunde_von, stunde_bis, thema, anker, anwesenheit)
                                values (?,?,?,?,?,?,?) on conflict(lanis_kurs_id, datum, stunde_von) do update set
                                stunde_bis=excluded.stunde_bis, thema=excluded.thema, anker=excluded.anker,
                                anwesenheit=coalesce(excluded.anwesenheit, lanis_eintrag.anwesenheit)""",
                             (lk, e.datum.isoformat(), e.stunde_von, e.stunde_bis, e.thema, e.anker, e.anwesenheit))
        conn.execute("insert into setting(key, value) values (?,?) on conflict(key) do update set value=excluded.value",
                     (key, now.isoformat(timespec="seconds")))
    auto_zuordnen(conn, student_id)
    return True


def _fach_von_kurs(conn, school_id: int, kurs: str) -> str:
    r = conn.execute("select fach_key from course_alias where school_id=? and kurs_norm=?",
                     (school_id, norm_kurs(kurs))).fetchone()
    return r[0] if r else vorschlag(kurs)[0]


MEHRFACH_ERLAUBT = {"wahlunterricht", "sonstiges"}


def veraltete_kurse(conn, student_id: int) -> set[int]:
    """Gleiches Fach mehrfach aktiv in Lanis (außer Wahlunterricht): nur der Kurs mit den neuesten Einträgen gilt,
    die älteren sind alte Kurse (Lehrer- oder Fachwechsel)."""
    rows = conn.execute("""select k.id, k.name, k.lehrkraft, (select max(datum) from lanis_eintrag e where e.lanis_kurs_id=k.id) letzte
                           from lanis_kurs k where k.student_id=? and k.aktiv=1""", (student_id,)).fetchall()
    gruppen: dict[str, list] = {}
    for r in rows:
        f = fach_aus_name(r["name"])
        if f not in MEHRFACH_ERLAUBT:
            gruppen.setdefault(f, []).append(r)
    alt = set()
    for rs in gruppen.values():
        if len(rs) > 1:
            # neueste Einträge gewinnen; bei Gleichstand der Kurs mit Lehrkraft-Kürzel
            neuester = max(rs, key=lambda r: (r["letzte"] or "", bool(r["lehrkraft"]), r["id"]))
            alt |= {r["id"] for r in rs if r["id"] != neuester["id"]}
    return alt


def _plan_version(conn, klasse_id: int, day: date | None = None):
    return plan_version_for(conn, klasse_id, day or date.today()) or conn.execute(
        "select * from plan_version where klasse_id=? order by gueltig_ab desc limit 1", (klasse_id,)).fetchone()


def auto_zuordnen(conn, student_id: int, day: date | None = None) -> None:
    """Lehrkraft-Kürzel und Fach müssen passen; ohne Kürzel-Treffer Fach allein (eindeutig).
    Ohne Kürzel oder alter Kurs (gleiches Fach neuer vorhanden): keine Zuordnung."""
    st = conn.execute("""select st.klasse_id, k.school_id from student st join klasse k on k.id=st.klasse_id
                         where st.id=?""", (student_id,)).fetchone()
    v = _plan_version(conn, st["klasse_id"], day)
    if v is None:
        return
    plan = {(r["kurs"], r["lehrkraft"] or "") for r in conn.execute(
        "select distinct kurs, lehrkraft from plan_entry where plan_version_id=?", (v["id"],))}
    fach = {k: _fach_von_kurs(conn, st["school_id"], k) for k, _ in plan}
    alt = veraltete_kurse(conn, student_id)
    with conn:
        for lk in conn.execute("select * from lanis_kurs where student_id=? and kurs_manuell=0", (student_id,)).fetchall():
            kurs = None
            if lk["lehrkraft"] and lk["id"] not in alt:
                f = fach_aus_name(lk["name"])
                kand = {k for k, l in plan if l == lk["lehrkraft"] and fach[k] == f} or {k for k, _ in plan if fach[k] == f}
                kurs = kand.pop() if len(kand) == 1 else None
            conn.execute("update lanis_kurs set kurs=? where id=?", (kurs, lk["id"]))


def gegenpruefung(conn, student_id: int) -> dict:
    st = conn.execute("select klasse_id from student where id=?", (student_id,)).fetchone()
    v = plan_version_for(conn, st["klasse_id"], date.today())
    belegt = sorted(r[0] for r in conn.execute(
        "select kurs from enrollment where student_id=? and plan_version_id=?", (student_id, v["id"]))) if v else []
    aktiv = conn.execute("select * from lanis_kurs where student_id=? and aktiv=1 order by name", (student_id,)).fetchall()
    alt = veraltete_kurse(conn, student_id)
    jetzt = [x for x in aktiv if x["id"] not in alt or x["kurs"]]
    return {"belegt": belegt, "aktiv": aktiv,
            "veraltet": [x for x in aktiv if x["id"] in alt and not x["kurs"]],
            "ohne": [x for x in jetzt if not x["kurs"]],
            "nicht_belegt": [x for x in jetzt if x["kurs"] and x["kurs"] not in belegt],
            "ohne_lanis": [k for k in belegt if not any(x["kurs"] == k for x in aktiv)] if aktiv else []}


def zuordnung_offen(conn, student_id: int) -> bool:
    gp = gegenpruefung(conn, student_id)
    return bool(gp["ohne"] or gp["nicht_belegt"] or gp["ohne_lanis"])


def vorschlag_belegung(conn, student_id: int) -> set[str]:
    return {r[0] for r in conn.execute("select kurs from lanis_kurs where student_id=? and aktiv=1 and kurs is not null",
                                       (student_id,))}
