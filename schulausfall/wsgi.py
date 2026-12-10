"""Einstieg für gunicorn: App + Scheduler (nur hier, nicht in CLI-Befehlen)."""
from . import create_app
from .fetcher import start_scheduler

app = create_app()
if app.config["SCHEDULER_ENABLED"]:
    start_scheduler(app)
