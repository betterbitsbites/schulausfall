"""Wechsel einer Klasse zwischen „Von Hand“ und Lanis; frühere Tage behalten ihre Erfassungsart."""
from datetime import date

from .status import ist_manuell, wechsel_von

PLATZHALTER_SCHULE = "Meine Schule"
ANFANG = "0001-01-01"


def wechsel_setzen(conn, klasse_id: int, ab: date, art: str) -> None:
    """Ab `ab` gilt `art`; spätere Wechsel entfallen (sie lägen nach dem neuen Stand). Beim ersten Wechsel wird
    der bisherige Stand als Anfang gespeichert, damit ein späterer, früher datierter Wechsel ihn nicht umkehrt."""
    if not conn.execute("select 1 from erfassung_wechsel where klasse_id=?", (klasse_id,)).fetchone():
        alt = "lanis" if art == "manuell" else "manuell"
        conn.execute("insert into erfassung_wechsel(klasse_id, ab, art) values (?,?,?)", (klasse_id, ANFANG, alt))
    conn.execute("delete from erfassung_wechsel where klasse_id=? and ab>=?", (klasse_id, ab.isoformat()))
    conn.execute("insert into erfassung_wechsel(klasse_id, ab, art) values (?,?,?)", (klasse_id, ab.isoformat(), art))


def lanis_ab(conn, klasse_id: int) -> date | None:
    """Beginn der aktuellen Lanis-Zeit nach einem Wechsel von Hand → Lanis, sonst None."""
    w = wechsel_von(conn, klasse_id)
    return w[-1][0] if w and w[-1][1] == "lanis" else None


def klasse_umziehen(conn, klasse_id: int, ziel: int) -> None:
    """Klasse in eine andere Schule verschieben; Fächerzuordnung mitnehmen; leere Platzhalter-Schule löschen."""
    alt, name = conn.execute("""select k.school_id, s.name from klasse k join school s on s.id=k.school_id
                                where k.id=?""", (klasse_id,)).fetchone()
    conn.execute("update klasse set school_id=? where id=?", (ziel, klasse_id))
    conn.execute("""insert into course_alias(school_id, kurs_norm, fach_key, bilingual)
                    select ?, kurs_norm, fach_key, bilingual from course_alias where school_id=?
                    on conflict(school_id, kurs_norm) do nothing""", (ziel, alt))
    if name == PLATZHALTER_SCHULE and not conn.execute("select 1 from klasse where school_id=?", (alt,)).fetchone():
        # Die Platzhalter-Schule war diese Klasse: ihre Einträge gehören jetzt der Klasse bzw. der echten Schule
        conn.execute("""update manual_entry set scope='klasse', klasse_id=?, school_id=null
                        where scope='schule' and school_id=?""", (klasse_id, alt))
        conn.execute("update holiday set school_id=? where school_id=?", (ziel, alt))
        conn.execute("delete from school where id=?", (alt,))


def vor_lanis_zugang(conn, klasse_id: int, heute: date) -> None:
    """Vor dem Eintragen von Lanis-Zugangsdaten aufrufen: war die Klasse von Hand erfasst (eigener Stundenplan),
    gilt ab heute Lanis."""
    if ist_manuell(conn, klasse_id) and conn.execute(
            "select 1 from plan_version where klasse_id=? and quelle='manuell'", (klasse_id,)).fetchone():
        wechsel_setzen(conn, klasse_id, heute, "lanis")
