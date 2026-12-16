import logging
import re
import os

from flask import Flask

from . import cli, config, crypto, db


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__)
    cfg = config.load(overrides)
    if not cfg.get("SECRET_KEY"):
        raise RuntimeError("SCHULAUSFALL_SECRET_KEY fehlt")
    app.config.update(cfg)
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    os.makedirs(cfg["DATA_DIR"], exist_ok=True)
    crypto.ensure_key(cfg["KEY_FILE"])
    conn = db.connect(cfg["DB_PATH"])
    db.migrate(conn)
    conn.close()
    app.teardown_appcontext(db.close_db)
    cli.register(app)
    from . import api, auth, public, views_dsb, views_faecher, views_kalender, views_stats, views_plan, views_einrichten, views_tracker, web
    app.register_blueprint(auth.bp)
    app.register_blueprint(web.bp)
    app.register_blueprint(views_plan.bp)
    app.register_blueprint(views_kalender.bp)
    app.register_blueprint(views_stats.bp)
    app.register_blueprint(views_faecher.bp)
    app.register_blueprint(api.bp)
    app.register_blueprint(public.bp)
    app.register_blueprint(views_dsb.bp)
    app.register_blueprint(views_tracker.bp)
    app.register_blueprint(views_einrichten.bp)
    app.add_template_filter(_datum, "datum")
    from .tracker import _schulform
    app.add_template_filter(_schulform, "schulform_key")  # „Gymnasium“ und „gymnasium“ gleich behandeln
    try:
        from importlib.metadata import version
        ver = version("schulausfall")
    except Exception:  # pragma: no cover
        ver = "dev"
    app.context_processor(lambda: {"version": ver, "wochentag_heute": _wochentag_heute()})

    @app.context_processor
    def _ungeprueft():
        from flask import g
        from . import navigation
        if getattr(g, "user", None) is None:
            return {"n_ungeprueft": 0, "zuordnung_offen": False, "menue": [], "einrichten_hinweis": False}
        conn = db.get_db()
        if g.user["role"] != "eltern":
            return {"n_ungeprueft": 0, "zuordnung_offen": False, "menue": navigation.menue(conn, g.user),
                    "einrichten_hinweis": False}
        from .unterricht import zuordnung_offen
        offen = any(zuordnung_offen(conn, r[0]) for r in conn.execute(
            "select distinct student_id from lanis_kurs where aktiv=1"))
        return {"n_ungeprueft": conn.execute("select count(*) from art_mapping where geprueft=0").fetchone()[0],
                "zuordnung_offen": offen,
                "menue": navigation.menue(conn, g.user), "einrichten_hinweis": navigation.einrichten_hinweis(conn)}
    from .status import herkunft
    app.add_template_filter(herkunft, "herkunft")
    from .unterricht_parser import anwesenheit_text
    app.add_template_filter(anwesenheit_text, "anwesenheit")
    maske = PanelTokenMaske()
    app.logger.addFilter(maske)
    logging.getLogger("werkzeug").addFilter(maske)
    return app


def _wochentag_heute() -> int:
    """Reiter des Stundenplans auf dem Handy: heute, am Wochenende Montag."""
    from .web import heute
    wt = heute().weekday()
    return wt if wt < 5 else 0


class PanelTokenMaske(logging.Filter):
    """Zugangsschlüssel aus /panel/<token> und Klassen-Links /k/<token> nie ins Log schreiben."""
    def filter(self, record):
        msg = record.getMessage()
        if "/panel/" in msg or "/k/" in msg:
            record.msg, record.args = re.sub(r"/(panel|k)/[^\s\]\[\"'/?]+", r"/\1/***", msg), ()
        return True


def _datum(value) -> str:
    """ISO-Datum (oder date) -> TT.MM.JJJJ"""
    from datetime import date
    if not value:
        return ""
    d = value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    return d.strftime("%d.%m.%Y")
