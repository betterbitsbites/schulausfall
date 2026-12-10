import pytest
from werkzeug.security import generate_password_hash
from schulausfall import create_app, db


@pytest.fixture
def app(tmp_path):
    return create_app({"DATA_DIR": str(tmp_path), "KEY_FILE": str(tmp_path / "k"),
                       "SECRET_KEY": "x", "SCHEDULER_ENABLED": False, "TESTING": True})


@pytest.fixture
def conn(tmp_path):
    c = db.connect(str(tmp_path / "t.sqlite"))
    db.migrate(c)
    return c


@pytest.fixture
def key_file(tmp_path):
    from schulausfall import crypto
    kf = str(tmp_path / "key")
    crypto.ensure_key(kf)
    return kf


@pytest.fixture
def conn_app(app):
    c = db.connect(app.config["DB_PATH"])
    yield c
    c.close()


def _user(conn, name, role, student_id=None):
    conn.execute("insert into app_user(username,password_hash,role,student_id) values (?,?,?,?)",
                 (name, generate_password_hash("pw"), role, student_id))
    conn.commit()


def _login(client, name):
    return client.post("/login", data={"username": name, "password": "pw"})


@pytest.fixture
def eltern(app, conn_app):
    _user(conn_app, "mama", "eltern")
    c = app.test_client()
    _login(c, "mama")
    return c


@pytest.fixture
def base_data(conn_app):
    conn_app.execute("insert into school(id,name,lanis_school_id) values (1,'Gym','4387')")
    conn_app.execute("insert into klasse(id,school_id,name) values (1,1,'09a')")
    conn_app.commit()


