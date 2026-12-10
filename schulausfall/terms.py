"""Zeitabschnitte (Halbjahre) je Schule; alte bleiben erhalten."""
from datetime import date


def ensure_terms(conn, school_id: int, schuljahr: str) -> None:
    y = int(schuljahr[:4])
    if conn.execute("select 1 from term where school_id=? and schuljahr=?", (school_id, schuljahr)).fetchone():
        return  # Eltern pflegen die Abschnitte; gelöschte/umbenannte nicht wieder anlegen
    with conn:
        for name, von, bis in ((f"{schuljahr} 1. HJ", date(y, 8, 1), date(y + 1, 1, 31)),
                               (f"{schuljahr} 2. HJ", date(y + 1, 2, 1), date(y + 1, 7, 31))):
            conn.execute("""insert or ignore into term(school_id, schuljahr, name, datum_von, datum_bis)
                            values (?,?,?,?,?)""", (school_id, schuljahr, name, von.isoformat(), bis.isoformat()))


def terms_for(conn, school_id: int) -> list:
    return conn.execute("select * from term where school_id=? order by datum_von desc, id desc",
                        (school_id,)).fetchall()


def term_for(conn, school_id: int, day: date):
    """Halbjahr, in das der Tag fällt (bei Überlappung das zuletzt beginnende)."""
    return conn.execute("""select * from term where school_id=? and datum_von<=? and datum_bis>=?
                           order by datum_von desc limit 1""", (school_id, day.isoformat(), day.isoformat())).fetchone()
