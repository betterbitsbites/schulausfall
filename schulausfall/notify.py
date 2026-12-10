"""Home-Assistant-Webhook: Nachricht, wenn sich die Ausfälle von heute/nächstem Schultag ändern."""
import json
import logging
from datetime import date

import requests

from .faecher import FAECHER
from .status import day_lessons, naechster_unterrichtstag

log = logging.getLogger(__name__)
TAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def heute() -> date:
    return date.today()


def _post(url, json=None, timeout=None):
    return requests.post(url, json=json, timeout=timeout)


def webhook_url(conn) -> str | None:
    r = conn.execute("select value from setting where key='ha_webhook_url'").fetchone()
    # HA antwortet bei Schrägstrich am Ende mit 404
    return r[0].strip().rstrip("/") if r and r[0] and r[0].strip().rstrip("/") else None


def _text(name, rel, d, ausfaelle, entfallen) -> str:
    kopf = f"{name}, {rel} ({TAGE[d.weekday()]} {d:%d.%m.}): "
    fmt = lambda xs: ", ".join(f"{x['stunde']}. {x['fach']}" + (f" ({x['grund']})" if x.get("grund") else "") for x in xs)
    teile = [f"fällt aus {fmt(ausfaelle)}"] if ausfaelle else ["kein Ausfall mehr"]
    if entfallen and ausfaelle:
        teile.append(f"findet wieder statt: {fmt(entfallen)}")
    return kopf + "; ".join(teile)


def notify_changes(conn, post=None) -> int:
    url = webhook_url(conn)
    if not url:
        return 0
    post = post or _post
    d0 = heute()
    with conn:
        conn.execute("delete from notify_state where datum < ?", (d0.isoformat(),))
    gesendet = 0
    for s in conn.execute("select * from student order by id").fetchall():
        for d, rel in ((d0, "heute"), (naechster_unterrichtstag(conn, s["klasse_id"], d0), "morgen")):
            ls = day_lessons(conn, s["klasse_id"], d, s["id"])
            jetzt = [{"stunde": l.stunde, "fach": FAECHER.get(l.fach_key, l.fach_key), "kurs": l.kurs, "grund": l.grund}
                     for l in ls if l.status == "ausgefallen"]
            row = conn.execute("select payload from notify_state where student_id=? and datum=?",
                               (s["id"], d.isoformat())).fetchone()
            vorher = json.loads(row[0]) if row else []
            key = lambda x: (x["stunde"], x["kurs"])  # Grundwechsel ist Änderung, kein Entfallen
            alt = {key(v): v for v in vorher}
            neu = [x for x in jetzt if key(x) not in alt]
            geaendert = [x for x in jetzt if key(x) in alt and alt[key(x)]["grund"] != x["grund"]]
            weg = [x for x in vorher if key(x) not in {key(j) for j in jetzt}]
            if not neu and not weg and not geaendert:
                continue
            payload = {"schueler": s["name"], "datum": d.isoformat(), "relativ": rel, "neu": neu, "geaendert": geaendert,
                       "entfallen": weg, "ausfaelle": jetzt, "text": _text(s["name"], rel, d, jetzt, weg)}
            try:
                ok = post(url, json=payload, timeout=10).ok
            except Exception as e:  # HA nicht erreichbar: beim nächsten Abruf erneut
                log.warning("Webhook nicht erreichbar: %s", type(e).__name__)
                ok = False
            if ok:
                gesendet += 1
                with conn:
                    conn.execute("""insert into notify_state(student_id, datum, payload) values (?,?,?)
                                    on conflict(student_id, datum) do update set payload=excluded.payload""",
                                 (s["id"], d.isoformat(), json.dumps(jetzt, ensure_ascii=False)))
    return gesendet
