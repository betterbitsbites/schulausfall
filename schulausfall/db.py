import sqlite3
import uuid
from importlib import resources

from flask import current_app, g


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _migrations() -> list[tuple[int, str]]:
    files = resources.files("schulausfall") / "migrations"
    out = []
    for f in files.iterdir():
        if f.name.endswith(".sql"):
            out.append((int(f.name.split("_", 1)[0]), f.read_text(encoding="utf-8")))
    return sorted(out)


def migrate(conn: sqlite3.Connection, upto: int | None = None) -> int:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    row = conn.execute("SELECT max(version) FROM schema_version").fetchone()
    current = row[0] or 0
    for version, sql in _migrations():
        if version > current and (upto is None or version <= upto):
            conn.executescript("BEGIN;" + sql + f";INSERT INTO schema_version VALUES ({version});COMMIT;")
            current = version
    if current >= 3 and not conn.execute("select 1 from setting where key='instance_id'").fetchone():
        with conn:
            conn.execute("insert into setting(key, value) values ('instance_id', ?)", (str(uuid.uuid4()),))
    return current


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect(current_app.config["DB_PATH"])
    return g.db


def close_db(_exc=None) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()
