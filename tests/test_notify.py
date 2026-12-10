from datetime import date

import pytest

from schulausfall import notify


class Post:
    def __init__(self, status=200):
        self.calls, self.status = [], status

    def __call__(self, url, json=None, timeout=None):
        self.calls.append((url, json))
        return type("R", (), {"status_code": self.status, "ok": 200 <= self.status < 300})()


@pytest.fixture
def n(conn, monkeypatch):
    c = conn
    c.execute("insert into school(id,name,lanis_school_id) values (1,'S','1')")
    c.execute("insert into klasse(id,school_id,name,tracking_start) values (1,1,'09a','2026-12-01')")
    c.execute("insert into student(id,name,klasse_id) values (1,'Anna',1)")
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (1,1,'2026-12-01')")
    c.executemany("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (1,?,?,'M')",
                  [(d, s) for d in range(5) for s in (1, 2)])
    c.execute("insert into enrollment values (1,1,'M')")
    c.execute("insert into setting(key,value) values ('ha_webhook_url','http://ha.local/api/webhook/x')")
    c.commit()
    monkeypatch.setattr(notify, "heute", lambda: date(2026, 12, 10))
    return c


def fetch(c, rows_morgen, fid):
    c.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok) values (?,1,'2026-12-10T07:00',1)", (fid,))
    c.execute("insert into vp_day(id,fetch_id,day,relative) values (?,?,'2026-12-11','morgen')", (fid, fid))
    for st, art in rows_morgen:
        c.execute("insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach) values (?,?,?,'09a',?,'M')",
                  (fid, st, st, art))
    c.commit()


def test_new_ausfall_sends_once(n):
    p = Post()
    fetch(n, [(1, "Entfall")], 1)
    assert notify.notify_changes(n, post=p) == 1
    url, j = p.calls[0]
    assert url.endswith("/webhook/x")
    assert (j["schueler"], j["datum"], j["relativ"]) == ("Anna", "2026-12-11", "morgen")
    assert j["neu"] == [{"stunde": 1, "fach": "Mathematik", "kurs": "M", "grund": "Entfall"}] and j["entfallen"] == []
    assert notify.notify_changes(n, post=p) == 0


def test_entfallen_sends(n):
    p = Post()
    fetch(n, [(1, "Entfall"), (2, "Entfall")], 1)
    notify.notify_changes(n, post=p)
    fetch(n, [(1, "Entfall")], 2)
    assert notify.notify_changes(n, post=p) == 1
    j = p.calls[-1][1]
    assert j["neu"] == [] and [x["stunde"] for x in j["entfallen"]] == [2] and len(j["ausfaelle"]) == 1


def test_failed_post_retries_next_run(n):
    fetch(n, [(1, "Entfall")], 1)
    assert notify.notify_changes(n, post=Post(500)) == 0
    assert notify.notify_changes(n, post=Post()) == 1

    def boom(*a, **k):
        raise OSError("down")
    fetch(n, [(1, "Entfall"), (2, "Entfall")], 2)
    assert notify.notify_changes(n, post=boom) == 0


def test_no_url_noop(n):
    n.execute("delete from setting where key='ha_webhook_url'")
    n.commit()
    fetch(n, [(1, "Entfall")], 1)
    p = Post()
    assert notify.notify_changes(n, post=p) == 0 and p.calls == []


def test_no_message_for_day_without_ausfall(n):
    fetch(n, [], 1)
    p = Post()
    assert notify.notify_changes(n, post=p) == 0


def test_payload_text(n):
    p = Post()
    fetch(n, [(1, "Entfall"), (2, "Betreuung")], 1)
    notify.notify_changes(n, post=p)
    assert p.calls[0][1]["text"] == "Anna, morgen (Fr 11.12.): fällt aus 1. Mathematik (Entfall), 2. Mathematik (Betreuung)"


def test_settings_page(eltern, conn_app, base_data, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "_post", lambda url, json=None, timeout=None: sent.append(json) or
                        type("R", (), {"ok": True, "status_code": 200})())
    eltern.post("/einstellungen/benachrichtigung", data={"url": "http://ha:8123/api/webhook/abc"})
    assert conn_app.execute("select value from setting where key='ha_webhook_url'").fetchone()[0].endswith("/abc")
    html = eltern.post("/einstellungen/benachrichtigung/test").get_data(as_text=True)
    assert sent and sent[0]["test"] is True and "gesendet" in html
    assert eltern.post("/einstellungen/benachrichtigung", data={"url": "ftp://x"}).status_code == 400


def test_reason_change_is_update_not_entfallen(n):
    p = Post()
    fetch(n, [(1, "Entfall")], 1)
    notify.notify_changes(n, post=p)
    fetch(n, [(1, "Betreuung")], 2)
    assert notify.notify_changes(n, post=p) == 1
    j = p.calls[-1][1]
    assert j["entfallen"] == [] and [x["grund"] for x in j["geaendert"]] == ["Betreuung"]
    assert "findet wieder statt" not in j["text"]


def test_resend_after_exception(n):
    def boom(*a, **k):
        raise OSError("down")
    fetch(n, [(1, "Entfall")], 1)
    assert notify.notify_changes(n, post=boom) == 0
    assert notify.notify_changes(n, post=Post()) == 1


def test_morgen_skips_holidays(n):
    n.execute("insert into holiday(bundesland,datum_von,datum_bis,name,quelle) values ('HE','2026-12-11','2026-12-14','x','manuell')")
    n.commit()
    p = Post()
    n.execute("insert into vp_fetch(id,klasse_id,fetched_at,ok) values (1,1,'2026-12-10T07:00',1)")
    n.execute("insert into vp_day(id,fetch_id,day,relative) values (1,1,'2026-12-15','morgen')")
    n.execute("insert into vp_row(vp_day_id,stunde_von,stunde_bis,klassen,art,fach) values (1,1,1,'09a','Entfall','M')")
    n.commit()
    notify.notify_changes(n, post=p)
    assert p.calls[0][1]["datum"] == "2026-12-15"


def test_webhook_feld_vorbelegt_ohne_id(eltern, conn_app):
    html = eltern.get("/einstellungen/benachrichtigung").get_data(as_text=True)
    assert 'value="http://homeassistant.local:8123/api/webhook/"' in html
    r = eltern.post("/einstellungen/benachrichtigung", data={"url": "http://homeassistant.local:8123/api/webhook/"})
    assert "Webhook-ID" in r.get_data(as_text=True)
    assert notify.webhook_url(conn_app) is None
    eltern.post("/einstellungen/benachrichtigung", data={"url": "http://ha:8123/api/webhook/schulausfall-x1"})
    assert notify.webhook_url(conn_app) == "http://ha:8123/api/webhook/schulausfall-x1"


def test_webhook_ohne_schraegstrich_am_ende(eltern, conn_app):
    eltern.post("/einstellungen/benachrichtigung", data={"url": "http://ha:8123/api/webhook/abc-1/ "})
    assert notify.webhook_url(conn_app) == "http://ha:8123/api/webhook/abc-1"
    conn_app.execute("update setting set value='http://ha:8123/api/webhook/abc-1/' where key='ha_webhook_url'")
    conn_app.commit()
    assert notify.webhook_url(conn_app) == "http://ha:8123/api/webhook/abc-1"   # schon gespeicherte Adressen


def test_test_senden_speichert_feld(eltern, conn_app, monkeypatch):
    gesendet = []
    class R:
        ok, status_code = True, 200
    monkeypatch.setattr(notify, "_post", lambda url, **kw: gesendet.append(url) or R())
    conn_app.execute("insert into setting(key,value) values ('ha_webhook_url','http://ha:8123/api/webhook/alt')")
    conn_app.commit()
    r = eltern.post("/einstellungen/benachrichtigung/test", data={"url": "http://ha:8123/api/webhook/neu/"})
    assert gesendet == ["http://ha:8123/api/webhook/neu"] and "Test gesendet" in r.get_data(as_text=True)
    assert notify.webhook_url(conn_app) == "http://ha:8123/api/webhook/neu"
    assert 'value="http://ha:8123/api/webhook/neu"' in r.get_data(as_text=True)
