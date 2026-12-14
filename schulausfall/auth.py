from functools import wraps

from flask import Blueprint, abort, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from .db import get_db

bp = Blueprint("auth", __name__)


@bp.before_app_request
def load_user():
    uid = session.get("user_id")
    g.user = get_db().execute("select * from app_user where id=?", (uid,)).fetchone() if uid else None


def login_required(role: str | None = None):
    def deco(view):
        @wraps(view)
        def wrapped(*a, **kw):
            if g.user is None:
                return redirect(url_for("auth.login", next=request.path))
            if role and g.user["role"] != role:
                abort(403)
            return view(*a, **kw)
        return wrapped
    return deco


@bp.route("/login", methods=["GET", "POST"])
def login():
    from .views_einrichten import willkommen_offen
    if willkommen_offen(get_db()):
        return redirect(url_for("einrichten.willkommen"))
    error = None
    if request.method == "POST":
        user = get_db().execute("select * from app_user where lower(username)=lower(?)",
                                (request.form.get("username", "").strip(),)).fetchone()
        if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
            session.clear()
            session["user_id"] = user["id"]
            session.permanent = True
            nxt = request.args.get("next", "")
            ok = nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt
            return redirect(nxt if ok else url_for("web.index"))
        error = "Benutzername oder Passwort falsch."
    return render_template("login.html", error=error)


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
