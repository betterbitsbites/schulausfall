"""Versionierter Klassen-Export (Spec 9a): nur Klassendaten, nie Schülernamen, Fehlzeiten,
Schüler-Einträge, Lehrkräfte, Räume oder freie Texte aus manuellen Einträgen."""
from datetime import date

from .status import lessons_range

SCHEMA = 1


def klassen_stunden(conn, klasse_id: int, von: date, bis: date) -> list[dict]:
    out = []
    for l in lessons_range(conn, klasse_id, von, bis):  # ohne student_id: nur Schul-/Klassen-Einträge
        status = "stattgefunden" if l.status == "gefehlt" else l.status
        s = {"datum": l.datum.isoformat(), "stunde": l.stunde, "kurs": l.kurs, "fach": l.fach_key, "status": status}
        if status == "ausgefallen" and l.quelle == "vp" and l.grund:
            s["art"] = l.grund  # Art aus dem Vertretungsplan („Entfall“), kein freier Text
        elif status == "ausgefallen" and l.quelle == "lanis_kalender":
            s["art"] = "Schultermin"  # Titel des Schulkalenders ist Freitext (evtl. Namen) -> nur Kategorie
        out.append(s)
    return out


def klassen_export(conn, klasse_id: int, von: date, bis: date) -> dict:
    k = conn.execute("""select k.name, k.schuljahr, s.lanis_school_id, s.name school, s.bundesland, s.schulform
                        from klasse k join school s on s.id=k.school_id where k.id=?""", (klasse_id,)).fetchone()
    inst = conn.execute("select value from setting where key='instance_id'").fetchone()
    tage: dict[str, list] = {}
    for s in klassen_stunden(conn, klasse_id, von, bis):
        tage.setdefault(s.pop("datum"), []).append(s)
    return {"schema": SCHEMA, "instanz": inst[0] if inst else None,
            "schule": {"kennung": k["lanis_school_id"], "name": k["school"], "bundesland": k["bundesland"],
                       "schulform": k["schulform"]},
            "klasse": {"name": k["name"], "schuljahr": k["schuljahr"]},
            "zeitraum": {"von": von.isoformat(), "bis": bis.isoformat()},
            "tage": [{"datum": d, "stunden": st} for d, st in sorted(tage.items())]}
