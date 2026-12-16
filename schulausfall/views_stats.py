import csv
import io
from datetime import date, timedelta

from flask import Blueprint, Response, g, redirect, render_template, request, session, url_for

from .auth import login_required
from .db import get_db
from .stats import aggregate, summe
from .holidays import is_schulfrei
from .status import lessons_range, unmatched_rows
from .terms import ensure_terms, term_for, terms_for
from .views_kalender import resolve_ziel, ziel_auswahl

bp = Blueprint("stats", __name__)


def _schuljahr(d: date) -> str:
    y = d.year if d.month >= 8 else d.year - 1
    return f"{y}/{(y + 1) % 100:02d}"


FESTE_ZEITRAEUME = [("w:1", "diese Woche"), ("w:2", "letzte 2 Wochen"), ("m:1", "letzter Monat"),
                    ("m:2", "letzte 2 Monate"), ("m:3", "letzte 3 Monate")]


def _monate_zurueck(d: date, n: int) -> date:
    j, m = divmod(d.year * 12 + d.month - 1 - n, 12)
    m += 1
    tage = (date(j + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return date(j, m, min(d.day, tage))


def _schultag(conn, bl: str, school_id: int, d: date) -> bool:
    return d.weekday() < 5 and not is_schulfrei(conn, bl, d, school_id)


def _schulzeit_von(conn, school_id: int, heute: date, wert: str) -> date:
    """Beginn eines festen Zeitraums; Ferien und schulfreie Tage zählen nicht mit.
    w:n = die letzten n Wochen mit Schultagen (ab Montag), m:n = so viele Schultage, wie das Kalenderfenster
    von n Monaten Werktage hat."""
    bl = conn.execute("select bundesland from school where id=?", (school_id,)).fetchone()[0]
    n = int(wert[2:])
    if wert[0] == "w":
        montag, gefunden = heute - timedelta(days=heute.weekday()), 0
        for _ in range(60):
            tage = (montag + timedelta(days=i) for i in range(5))
            if any(_schultag(conn, bl, school_id, d) for d in tage if d <= heute):
                gefunden += 1
                if gefunden == n:
                    return montag
            montag -= timedelta(weeks=1)
        return heute - timedelta(days=heute.weekday() + 7 * (n - 1))
    kalender = _monate_zurueck(heute, n)
    ziel = sum((kalender + timedelta(days=i)).weekday() < 5 for i in range((heute - kalender).days + 1))
    d, gezaehlt = heute, 0
    while d > heute - timedelta(days=400):
        if _schultag(conn, bl, school_id, d):
            gezaehlt += 1
            if gezaehlt == ziel:
                return d
        d -= timedelta(days=1)
    return kalender


def statistik_bis(bis: date) -> date:
    """Statistik zählt bis heute: angekündigte Ausfälle von morgen sind noch nicht geschehen."""
    from .web import heute
    return min(bis, heute())


def zeitraum(conn, school_id: int, wert: str) -> tuple[date, date, str]:
    """'<term_id>' | 'sj:2026/27' | 'w:<n>' | 'm:<n>' (Ferien zählen nicht mit) |
    'JJJJ-MM-TT..JJJJ-MM-TT'; sonst aktuelles Halbjahr."""
    from .web import heute as _heute
    try:
        if wert == "eigen":  # gerade gewählt, noch ohne Datum: 4 Wochen bis heute vorschlagen
            heute = _heute()
            return heute - timedelta(weeks=4), heute, "eigener Zeitraum"
        if wert in dict(FESTE_ZEITRAEUME):
            heute = _heute()
            return _schulzeit_von(conn, school_id, heute, wert), heute, dict(FESTE_ZEITRAEUME)[wert]
        if ".." in wert:
            a, b = (date.fromisoformat(x) for x in wert.split("..", 1))
            if a <= b:
                return a, b, f"{a:%d.%m.%Y} – {b:%d.%m.%Y}"
        elif wert.startswith("sj:"):
            y = int(wert[3:7])
            return date(y, 8, 1), date(y + 1, 7, 31), f"Schuljahr {wert[3:]}"
        elif wert.isdigit():
            t = conn.execute("select * from term where id=? and school_id=?", (int(wert), school_id)).fetchone()
            if t:
                return date.fromisoformat(t["datum_von"]), date.fromisoformat(t["datum_bis"]), t["name"]
    except ValueError:
        pass
    heute = date.today()
    ensure_terms(conn, school_id, _schuljahr(heute))
    t = term_for(conn, school_id, heute)
    if t:
        return date.fromisoformat(t["datum_von"]), date.fromisoformat(t["datum_bis"]), t["name"]
    return date(heute.year, 1, 1), heute, "dieses Jahr"


def _zeitraum_wert() -> str:
    """„eigener Zeitraum“ kommt als zeitraum=eigen&von=…&bis=… aus den Datumsfeldern."""
    wert = request.args.get("zeitraum", "")
    if wert == "eigen" and request.args.get("von") and request.args.get("bis"):
        return f"{request.args['von']}..{request.args['bis']}"
    return wert


def _daten(ziel):
    z = resolve_ziel(ziel)
    conn = get_db()
    von, bis, label = zeitraum(conn, z["school_id"], _zeitraum_wert())
    bis_eff = statistik_bis(bis)
    lessons = lessons_range(conn, z["klasse_id"], von, bis_eff, z["student_id"]) if von <= bis_eff else []
    grund = request.args.get("grund") or None
    return z, conn, von, bis, label, lessons, grund


def vertretung_als_ausfall() -> bool:
    """Umschalter über der Statistik; die Wahl gilt für die Sitzung (Standard: Vertretung = stattgefunden)."""
    wahl = request.args.get("vertretung")
    if wahl in ("ausfall", "stattgefunden"):
        session["vertretung"] = wahl
    return session.get("vertretung") == "ausfall"


def erstes_ziel(conn) -> str | None:
    if g.user["role"] == "schueler":
        return f"s{g.user['student_id']}"
    r = conn.execute("select id from student order by name limit 1").fetchone()
    if r:
        return f"s{r[0]}"
    r = conn.execute("select id from klasse order by id limit 1").fetchone()
    return f"k{r[0]}" if r else None


@bp.get("/statistik")
@login_required()
def start():
    from flask import request
    from .navigation import erstes_kind
    kind = erstes_kind(get_db(), request.args, g.user)
    ziel = f"s{kind}" if kind else erstes_ziel(get_db())
    return redirect(url_for("stats.statistik", ziel=ziel) if ziel else url_for("web.index"))


@bp.get("/statistik/<ziel>.csv")
@login_required()
def statistik_csv(ziel):
    z, conn, von, bis, label, lessons, grund = _daten(ziel)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\n")
    w.writerow(["Fach", "geplant", "stattgefunden", "Vertretung", "ausgefallen", "gefehlt", "unbekannt", "Ausfallquote"])
    for f in aggregate(lessons, grund, vertretung_als_ausfall()):
        q = "" if f.quote is None else f"{f.quote * 100:.1f}".replace(".", ",")
        w.writerow([f.name, f.geplant, f.stattgefunden, f.vertretung, f.ausgefallen, f.gefehlt, f.unbekannt, q])
    name = f"statistik_{z['ziel']}_{von}_{bis}.csv"
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@bp.get("/statistik/<ziel>")
@login_required()
def statistik(ziel):
    z, conn, von, bis, label, lessons, grund = _daten(ziel)
    als_ausfall = vertretung_als_ausfall()
    rows = aggregate(lessons, grund, als_ausfall)
    gruende = sorted({l.grund for l in lessons if l.status == "ausgefallen" and l.grund})
    ziele = ziel_auswahl(conn) if g.user["role"] == "eltern" else []
    return render_template("statistik.html", z=z, rows=rows, total=summe(rows), label=label, von=von, bis=bis,
                           terms=terms_for(conn, z["school_id"]), gruende=gruende, grund=grund or "",
                           zeitraum=_zeitraum_wert(), ziele=ziele, als_ausfall=als_ausfall, feste=FESTE_ZEITRAEUME)


@bp.get("/abrufe/nicht-zugeordnet")
@login_required("eltern")
def nicht_zugeordnet():
    conn = get_db()
    try:
        bis = date.fromisoformat(request.args.get("bis", ""))
    except ValueError:
        bis = date.today() + timedelta(days=1)
    von = bis - timedelta(days=30)
    klassen = conn.execute("select * from klasse order by schuljahr, name").fetchall()
    daten = [(k, unmatched_rows(conn, k["id"], von, bis)) for k in klassen]
    return render_template("nicht_zugeordnet.html", daten=daten, von=von, bis=bis)
