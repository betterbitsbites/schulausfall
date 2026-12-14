from conftest import _login, _user


def test_pages_require_login(app):
    r = app.test_client().get("/")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_wrong_password_rejected(app, conn_app):
    _user(conn_app, "mama", "eltern")
    c = app.test_client()
    r = c.post("/login", data={"username": "mama", "password": "falsch"})
    assert r.status_code == 200 and "falsch" in r.get_data(as_text=True).lower()
    assert c.get("/").status_code == 302


def test_schueler_role_cannot_access_setup(app, conn_app):
    _user(conn_app, "kind", "schueler")
    c = app.test_client()
    _login(c, "kind")
    assert c.get("/setup/schueler").status_code == 403
    assert c.post("/abrufe/jetzt").status_code == 403


def test_student_password_stored_encrypted_and_not_rendered(eltern, conn_app, base_data):
    r = eltern.post("/setup/schueler", data={"name": "Kind", "klasse_id": "1", "lanis_user": "k.k",
                                             "lanis_password": "SuperGeheim1", "fetch_enabled": "1"})
    assert r.status_code == 302
    enc = conn_app.execute("select lanis_password_enc from student").fetchone()[0]
    assert enc and "SuperGeheim1" not in enc
    assert b"SuperGeheim1" not in eltern.get("/setup/schueler/1").data


def test_empty_password_keeps_old(eltern, conn_app, base_data):
    eltern.post("/setup/schueler", data={"name": "Kind", "klasse_id": "1", "lanis_user": "k.k",
                                         "lanis_password": "SuperGeheim1", "fetch_enabled": "1"})
    old = conn_app.execute("select lanis_password_enc from student").fetchone()[0]
    eltern.post("/setup/schueler/1", data={"name": "Kind2", "klasse_id": "1", "lanis_user": "k.k",
                                           "lanis_password": "", "fetch_enabled": "1"})
    row = conn_app.execute("select name, lanis_password_enc from student").fetchone()
    assert row["name"] == "Kind2" and row["lanis_password_enc"] == old


def test_setup_schule_and_klasse(eltern, conn_app):
    eltern.post("/setup/schule", data={"name": "Gym", "lanis_school_id": "4387"})
    eltern.post("/setup/klasse", data={"school_id": "1", "name": "09a"})
    assert conn_app.execute("select name from klasse").fetchone()[0] == "09a"


def test_index_shows_latest_rows(eltern, conn_app, base_data):
    conn_app.execute("insert into student(id,name,klasse_id,lanis_user) values (1,'Kind',1,'k')")
    conn_app.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok) values (1,1,'2026-12-10T07:45:00',1)")
    conn_app.execute("insert into vp_day(id,fetch_id,day,relative) values (1,1,'2026-12-10','heute')")
    conn_app.execute("""insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach)
                        values (1,3,4,'09a','Eigenverantwortliches Arbeiten','BIO_BILI')""")
    conn_app.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok,error) values (2,1,'2026-12-10T12:00:00',0,'x')")
    conn_app.commit()
    html = eltern.get("/").get_data(as_text=True)
    assert "BIO_BILI" in html and "3–4" in html


def test_abrufe_page_lists_errors(eltern, conn_app, base_data):
    conn_app.execute("insert into vp_fetch(klasse_id,fetched_at,ok,error) values (1,'2026-12-10T12:00:00',0,'LanisLoginError: kaputt')")
    conn_app.commit()
    assert "kaputt" in eltern.get("/abrufe").get_data(as_text=True)


def test_no_frame_deny_header(eltern):
    assert "X-Frame-Options" not in eltern.get("/").headers


def test_create_user_cli(app, conn_app):
    res = app.test_cli_runner().invoke(args=["create-user", "papa", "--role", "eltern", "--password", "pw123"])
    assert res.exit_code == 0, res.output
    assert conn_app.execute("select role from app_user where username='papa'").fetchone()[0] == "eltern"


def test_setup_schule_fills_name_from_lanis(eltern, conn_app, monkeypatch):
    import schulausfall.web as web
    monkeypatch.setattr(web, "lookup_school", lambda sid: {"name": "Muster-Gymnasium", "ort": "Musterstadt"})
    eltern.post("/setup/schule", data={"lanis_school_id": "4387", "name": ""})
    row = conn_app.execute("select name, ort, bundesland from school").fetchone()
    assert tuple(row) == ("Muster-Gymnasium", "Musterstadt", "HE")


def test_setup_schule_unknown_number_needs_manual_name(eltern, conn_app, monkeypatch):
    import schulausfall.web as web
    monkeypatch.setattr(web, "lookup_school", lambda sid: None)
    r = eltern.post("/setup/schule", data={"lanis_school_id": "9999", "name": ""})
    assert "nicht gefunden" in r.get_data(as_text=True)
    assert conn_app.execute("select count(*) from school").fetchone()[0] == 0


def test_index_follows_unchanged_fetch(eltern, conn_app, base_data):
    conn_app.execute("insert into student(id,name,klasse_id,lanis_user) values (1,'Kind',1,'k')")
    conn_app.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok) values (1,1,'2026-12-10T07:45:00',1)")
    conn_app.execute("insert into vp_day(id,fetch_id,day,relative) values (1,1,'2026-12-10','heute')")
    conn_app.execute("insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach) values (1,3,4,'09a','EA','BIO_BILI')")
    conn_app.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok,same_as_fetch_id) values (2,1,'2026-12-10T07:50:00',1,1)")
    conn_app.commit()
    html = eltern.get("/").get_data(as_text=True)
    assert "BIO_BILI" in html and "07:50:00" in html


def test_abrufe_marks_unchanged(eltern, conn_app, base_data):
    conn_app.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok) values (1,1,'2026-12-10T07:45:00',1)")
    conn_app.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok,same_as_fetch_id) values (2,1,'2026-12-10T07:50:00',1,1)")
    conn_app.commit()
    assert "unverändert" in eltern.get("/abrufe").get_data(as_text=True)
