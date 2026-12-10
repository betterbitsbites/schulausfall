import os
import re
from getpass import getpass

import click
from flask import Flask, current_app
from flask.cli import with_appcontext

from .fetcher import run_all
from .lanis import LanisClient, LanisError


@click.command("capture")
@click.option("--school-id", required=True, help="Lanis-Schulnummer (?i=… in der Login-Adresse)")
@click.option("--user", required=True, help="Lanis-Benutzername")
@click.option("--klasse", required=True, help="z. B. 09a")
@click.option("--out", default="capture", show_default=True)
def capture(school_id, user, klasse, out):
    """Login testen und Lanis-Seiten roh speichern (Machbarkeitstest)."""
    password = getpass("Lanis-Passwort: ")
    client = LanisClient(school_id, user, password)
    os.makedirs(out, exist_ok=True)
    try:
        client.login()
        if hasattr(client, "enable_decryption"):
            try:
                client.enable_decryption()
                click.echo("Entschlüsselung aktiv (Anwesenheit lesbar).")
            except LanisError as e:
                click.echo(f"Entschlüsselung nicht möglich: {e}")
        click.echo("Login OK")
        vp = client.get_vertretungsplan_html()
        _write(out, "vertretungsplan.html", vp)
        for tag in sorted(set(re.findall(r'data-tag="(\d{2}\.\d{2}\.\d{4})"', vp))):
            _write(out, f"vp_{tag}.json", client.get_vertretungsplan_json(tag))
        _write(out, "klassenplan.html", client.get_klassenplan_html(klasse))
        if hasattr(client, "get_kalender_json"):
            from datetime import date
            y = date.today().year if date.today().month >= 8 else date.today().year - 1
            _write(out, "kalender.json", client.get_kalender_json(f"{y}-08-01", f"{y + 1}-07-31"))
        mu = client.get_page("/meinunterricht.php")
        _write(out, "meinunterricht.html", mu)
        ids = sorted(set(re.findall(r"meinunterricht\.php\?a=sus_view&(?:amp;)?id=(\d+)", mu)), key=int)
        for kid in ids[:40]:
            _write(out, f"kurs_{kid}.html", client.get_page(f"/meinunterricht.php?a=sus_view&id={kid}"))
    except LanisError as e:
        raise click.ClickException(str(e))
    finally:
        client.logout()
    click.echo(f"Gespeichert in {os.path.abspath(out)}")


def _write(out: str, name: str, content: str) -> None:
    with open(os.path.join(out, name), "w", encoding="utf-8") as f:
        f.write(content)
    click.echo(f"  {name} ({len(content)} Zeichen)")


@click.command("fetch-now")
@with_appcontext
def fetch_now():
    """Vertretungsplan sofort für alle Klassen abrufen."""
    from . import db
    ids = run_all(db.get_db(), current_app.config["KEY_FILE"])
    click.echo(f"{len(ids)} Abruf(e) gespeichert")


@click.command("create-user")
@click.argument("username")
@click.option("--role", type=click.Choice(["eltern", "schueler"]), default="eltern", show_default=True)
@click.option("--student-id", type=int, default=None, help="nur für Rolle schueler")
@click.option("--password", default=None, help="ohne Angabe: Abfrage")
@with_appcontext
def create_user(username, role, student_id, password):
    """App-Benutzer anlegen oder Passwort setzen."""
    from werkzeug.security import generate_password_hash
    from . import db
    if password is None:
        password = click.prompt("Passwort", hide_input=True, confirmation_prompt=True)
    conn = db.get_db()
    with conn:
        conn.execute("""insert into app_user(username, password_hash, role, student_id) values (?,?,?,?)
                        on conflict(username) do update set password_hash=excluded.password_hash,
                        role=excluded.role, student_id=excluded.student_id""",
                     (username, generate_password_hash(password), role, student_id))
    click.echo(f"Benutzer {username} ({role}) gespeichert")


def register(app: Flask) -> None:
    app.cli.add_command(create_user)
    app.cli.add_command(capture)
    app.cli.add_command(fetch_now)

