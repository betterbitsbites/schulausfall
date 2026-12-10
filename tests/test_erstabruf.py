from schulausfall import crypto
from schulausfall.fetcher import erstabruf


def test_erstabruf_schueler_ruft_alles_einmal(conn, key_file, monkeypatch):
    conn.execute("insert into school(id,name,lanis_school_id) values (1,'S','1')")
    conn.execute("insert into klasse(id,school_id,name) values (1,1,'09a')")
    conn.execute("insert into student(id,name,klasse_id,lanis_user,lanis_password_enc) values (1,'A',1,'u',?)",
                 (crypto.encrypt("pw", key_file),))
    conn.commit()
    aufrufe = []
    import schulausfall.fetcher as f
    monkeypatch.setattr(f, "_run_one", lambda name, conn, key_file, **kw: aufrufe.append((name, kw)))
    erstabruf(conn, key_file, student_id=1)
    assert [n for n, _ in aufrufe] == ["ferien", "kalender", "plan", "vp", "unterricht"]
    assert dict(aufrufe)["kalender"] == {"school_id": 1} and dict(aufrufe)["plan"] == {"klasse_id": 1}
    assert dict(aufrufe)["unterricht"] == {"student_id": 1}


def test_erstabruf_fehler_bricht_nicht_ab(conn, key_file, monkeypatch):
    conn.execute("insert into school(id,name,lanis_school_id) values (1,'S','1')")
    conn.commit()
    aufrufe = []
    import schulausfall.fetcher as f
    def run(name, conn, key_file, **kw):
        aufrufe.append(name)
        raise RuntimeError("Lanis down")
    monkeypatch.setattr(f, "_run_one", run)
    erstabruf(conn, key_file, school_id=1)
    assert aufrufe == ["ferien"]


def test_erstabruf_respektiert_fetch_enabled(conn, key_file, monkeypatch):
    conn.execute("insert into school(id,name,lanis_school_id) values (1,'S','1')")
    conn.execute("insert into klasse(id,school_id,name) values (1,1,'09a')")
    conn.execute("""insert into student(id,name,klasse_id,lanis_user,lanis_password_enc,fetch_enabled)
                    values (1,'A',1,'u',?,0)""", (crypto.encrypt("pw", key_file),))
    conn.commit()
    aufrufe = []
    import schulausfall.fetcher as f
    monkeypatch.setattr(f, "_run_one", lambda name, conn, key_file, **kw: aufrufe.append(name))
    erstabruf(conn, key_file, student_id=1)
    assert aufrufe == ["ferien"]


def test_erstabruf_wartet_auf_laufenden_abruf(conn, key_file, monkeypatch):
    import threading, time
    import schulausfall.fetcher as f
    conn.execute("insert into school(id,name,lanis_school_id) values (1,'S','1')")
    conn.commit()
    aufrufe = []
    monkeypatch.setattr(f, "_run_one", lambda name, conn, key_file, **kw: aufrufe.append(name))
    f.ABRUF_LOCK.acquire()
    try:
        t = threading.Thread(target=f.erstabruf, args=(conn, key_file), kwargs={"school_id": 1})
        t.start()
        time.sleep(0.2)
        assert aufrufe == []
    finally:
        f.ABRUF_LOCK.release()
    t.join(2)
    assert aufrufe == ["ferien"]
