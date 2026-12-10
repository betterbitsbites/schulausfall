import os

DEFAULTS = {
    "DATA_DIR": "/var/lib/schulausfall",
    "KEY_FILE": "/etc/schulausfall/secret.key",
    "SECRET_KEY": None,
    "FETCH_WINDOWS": "mo-fr 06:30-13:30/5; mo-so 14:00-22:00/30",
    "SCHEDULER_ENABLED": True,
}


def _bool(v) -> bool:
    return v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")


def load(overrides: dict | None = None) -> dict:
    cfg = {}
    for key, default in DEFAULTS.items():
        cfg[key] = os.environ.get(f"SCHULAUSFALL_{key}", default)
    cfg.update(overrides or {})
    cfg["SCHEDULER_ENABLED"] = _bool(cfg["SCHEDULER_ENABLED"])
    cfg["DB_PATH"] = os.path.join(cfg["DATA_DIR"], "schulausfall.sqlite")
    return cfg
