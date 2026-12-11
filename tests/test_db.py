from schulausfall import db, create_app


def test_migrate_creates_tables_and_is_idempotent(tmp_path):
    conn = db.connect(str(tmp_path / "t.sqlite"))
    assert db.migrate(conn) == 11
    assert db.migrate(conn) == 11
    names = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
    assert {"school", "klasse", "student", "app_user", "vp_fetch", "vp_day", "vp_row", "period_time",
            "plan_version", "plan_entry", "course_alias", "enrollment", "manual_entry", "art_mapping",
            "setting"} <= names


def test_foreign_keys_enabled(tmp_path):
    conn = db.connect(str(tmp_path / "t.sqlite"))
    assert conn.execute("pragma foreign_keys").fetchone()[0] == 1


def test_create_app_runs_migrations(tmp_path):
    create_app({"DATA_DIR": str(tmp_path), "KEY_FILE": str(tmp_path / "k"), "SECRET_KEY": "x",
                "SCHEDULER_ENABLED": False, "TESTING": True})
    assert (tmp_path / "schulausfall.sqlite").exists()
    assert (tmp_path / "k").exists()


def test_instance_id_created_once(tmp_path):
    conn = db.connect(str(tmp_path / "t.sqlite"))
    db.migrate(conn)
    iid = conn.execute("select value from setting where key='instance_id'").fetchone()[0]
    db.migrate(conn)
    assert len(iid) == 36
    assert conn.execute("select value from setting where key='instance_id'").fetchone()[0] == iid


def test_existing_klasse_gets_schuljahr(tmp_path, monkeypatch):
    conn = db.connect(str(tmp_path / "t.sqlite"))
    monkeypatch.setattr(db, "_migrations", lambda real=db._migrations: [m for m in real() if m[0] <= 2])
    db.migrate(conn)
    conn.execute("insert into school(id,name,lanis_school_id) values (1,'S','1')")
    conn.execute("insert into klasse(id,school_id,name) values (1,1,'09a')")
    conn.commit()
    monkeypatch.undo()
    assert db.migrate(conn) == 11
    assert conn.execute("select schuljahr from klasse").fetchone()[0] == "2026/27"


def test_art_mapping_seeded(tmp_path):
    conn = db.connect(str(tmp_path / "t.sqlite"))
    db.migrate(conn)
    m = dict(conn.execute("select art, kategorie from art_mapping"))
    assert m["Eigenverantwortliches Arbeiten"] == "ausfall" and m["Betreuung"] == "ausfall" and m["Vertretung"] == "vertretung" and m["Raumänderung"] == "findet_statt" and m["Verlegung"] == "findet_statt"


def test_manual_entry_scope_check(tmp_path):
    import sqlite3, pytest
    conn = db.connect(str(tmp_path / "t.sqlite"))
    db.migrate(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("""insert into manual_entry(scope, datum_von, datum_bis, art, grund)
                        values ('klasse','2026-12-10','2026-12-10','ausfall','x')""")


def test_migration_keeps_custom_art_mapping(tmp_path):
    conn = db.connect(tmp_path / "m.db")
    db.migrate(conn, upto=4)
    conn.execute("insert into art_mapping(art,kategorie,geprueft) values ('Sonder','findet_statt',0)")
    conn.commit()
    db.migrate(conn)
    row = conn.execute("select kategorie, geprueft from art_mapping where art='Sonder'").fetchone()
    assert tuple(row) == ("findet_statt", 0)
    conn.execute("insert into art_mapping(art,kategorie) values ('X','vertretung')")
