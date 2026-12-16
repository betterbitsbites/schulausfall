"""Menü nach Zugängen: je Schule ein Eintrag für Lanis, DSBmobile und „Von Hand“ mit nur dessen Unterpunkten."""
from flask import url_for

from .status import MANUELL_SQL

ART_TEXT = {"lanis": "Lanis", "dsb": "DSBmobile", "manuell": "Von Hand"}


def kinder(conn, schule: int, art: str, student_id: int | None = None) -> list:
    """Kinder einer Schule in einer Lanis-Klasse (`lanis`, auch Geschwister ohne eigene Zugangsdaten)
    bzw. in einer Klasse ohne Lanis (`manuell`)."""
    manuell = MANUELL_SQL.format(k="k.id")
    bedingung = f"not ({manuell})" if art == "lanis" else manuell
    sql = f"""select st.* from student st join klasse k on k.id=st.klasse_id
              where k.school_id=? and {bedingung}"""
    params: list = [schule]
    if student_id is not None:
        sql += " and st.id=?"
        params.append(student_id)
    return conn.execute(sql + " order by st.name", params).fetchall()


def menue(conn, user) -> list[dict]:
    eltern = user["role"] == "eltern"
    eigenes = None if eltern else user["student_id"]
    out = []
    for s in conn.execute("select id, name, dsb_user from school order by name").fetchall():
        for art in ("lanis", "dsb", "manuell"):
            if art == "dsb":
                if not (eltern and s["dsb_user"]):
                    continue
                links = [("Schule", url_for("dsb.schule", sid=s["id"]))]
            else:
                ks = kinder(conn, s["id"], art, eigenes)
                if not ks:
                    continue
                q = {"schule": s["id"], "art": art}
                links = [("Heute/Morgen", url_for("web.index", **q))]
                if eltern:
                    klassen = conn.execute(f"""select id, name from klasse where id in ({','.join('?' * len(ks))})
                                              order by name""", [k["klasse_id"] for k in ks]).fetchall()
                    links += [(f"Stundenplan {k['name']}", url_for("plan.plan", kid=k["id"])) for k in klassen]
                if art == "lanis":
                    links.append(("Fächer", url_for("faecher.start", **q)))
                links.append(("Statistik", url_for("stats.start", **q)))
            out.append({"schule_id": s["id"], "art": art, "titel": s["name"], "zusatz": ART_TEXT[art],
                        "links": links})
    return out


def erstes_kind(conn, args, user) -> int | None:
    """Erstes Kind für Startseiten mit ?schule=&art= (Kind-Konto: immer das eigene)."""
    if user["role"] == "schueler":
        return user["student_id"]
    if args.get("schule", type=int) and args.get("art") in ("lanis", "manuell"):
        k = kinder(conn, args.get("schule", type=int), args["art"])
        return k[0]["id"] if k else None
    return None


def einrichten_hinweis(conn) -> bool:
    """Letzter Abruf eines Zugangs fehlgeschlagen (Lanis je Klasse, DSBmobile je Schule)."""
    lanis = conn.execute("""select 1 from klasse k where (select ok from vp_fetch f where f.klasse_id=k.id
                            order by f.fetched_at desc, f.id desc limit 1) = 0 limit 1""").fetchone()
    dsb = conn.execute("""select 1 from school s where s.dsb_user is not null and (select ok from dsb_abruf a
                          where a.school_id=s.id order by a.zeit desc, a.id desc limit 1) = 0 limit 1""").fetchone()
    return bool(lanis or dsb)
