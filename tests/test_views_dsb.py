import json
from datetime import datetime
from pathlib import Path

from schulausfall import crypto, dsb

FIX = (Path(__file__).parent / "fixtures" / "dsb" / "subst_001.htm").read_bytes()


def _schule(conn):
    conn.execute("insert into school(id,name,lanis_school_id,schulform) values (1,'Musterschule','9999','Gymnasium')")
    conn.commit()


def test_zugang_speichern_verschluesselt(app, eltern, conn_app):
    _schule(conn_app)
    r = eltern.post("/einstellungen/dsb/1", data={"aktion": "speichern", "user": "muster", "passwort": "pw1",
                                                  "kreis": "06999"})
    assert r.status_code == 302
    s = conn_app.execute("select dsb_user, dsb_password_enc, kreis from school where id=1").fetchone()
    assert s["dsb_user"] == "muster" and s["kreis"] == "06999"
    assert crypto.decrypt(s["dsb_password_enc"], app.config["KEY_FILE"]) == "pw1"
    # leeres Passwort behält das alte
    eltern.post("/einstellungen/dsb/1", data={"aktion": "speichern", "user": "muster2", "passwort": "", "kreis": ""})
    s = conn_app.execute("select dsb_user, dsb_password_enc, kreis from school where id=1").fetchone()
    assert s["dsb_user"] == "muster2" and s["kreis"] is None
    assert crypto.decrypt(s["dsb_password_enc"], app.config["KEY_FILE"]) == "pw1"
    html = eltern.get("/einstellungen/dsb").get_data(as_text=True)
    assert "muster2" in html and "pw1" not in html
    eltern.post("/einstellungen/dsb/1", data={"aktion": "entfernen"})
    assert conn_app.execute("select dsb_user from school where id=1").fetchone()[0] is None


def test_zugang_fremde_herkunft_und_falscher_kreis(eltern, conn_app):
    _schule(conn_app)
    r = eltern.post("/einstellungen/dsb/1", data={"aktion": "speichern", "user": "x", "passwort": "y"},
                    headers={"Origin": "https://boese.example"})
    assert r.status_code == 403
    r = eltern.post("/einstellungen/dsb/1", data={"aktion": "speichern", "user": "x", "passwort": "y", "kreis": "abc"})
    assert r.status_code == 400


def test_nur_eltern(app, conn_app):
    _schule(conn_app)
    c = app.test_client()
    assert c.get("/einstellungen/dsb").status_code in (302, 401, 403)
    assert c.get("/schule/1").status_code in (302, 401, 403)


def test_schulseite_und_meldung(eltern, conn_app):
    _schule(conn_app)
    heute = datetime.now()
    seite = dsb.parse_seite(FIX)
    seite.datum = heute.date()
    dsb.speichern(conn_app, 1, [seite], heute)
    html = eltern.get("/schule/1").get_data(as_text=True)
    assert "08a" in html and "08b" in html and "Ausfall + Vertretung" in html
    assert "Sonderveranstaltung" in eltern.get("/einstellungen/dsb/zuordnung").get_data(as_text=True)
    m = json.loads(eltern.get("/schule/1/meldung.json").get_data(as_text=True))
    assert m["schema"] == 2 and any(k["name"] == "08a" for k in m["klassen"])


def test_zuordnung_aendern(eltern, conn_app):
    _schule(conn_app)
    dsb.speichern(conn_app, 1, [dsb.parse_seite(FIX)], datetime(2026, 12, 11, 7, 0))
    eltern.post("/einstellungen/dsb/zuordnung", data={"art": "Sonderveranstaltung", "kategorie": "nicht_melden"})
    assert tuple(conn_app.execute("select kategorie, geprueft from dsb_art where art='Sonderveranstaltung'")
                 .fetchone()) == ("nicht_melden", 1)
    eltern.post("/einstellungen/dsb/zuordnung", data={"school_id": "1", "code": "REV", "fach": "ethik"})
    assert tuple(conn_app.execute("select fach, geprueft from dsb_fach where code='REV'").fetchone()) == ("ethik", 1)
    r = eltern.post("/einstellungen/dsb/zuordnung", data={"art": "Vertretung", "kategorie": "quatsch"})
    assert r.status_code == 400


def test_schule_loeschen_entfernt_dsb_daten(eltern, conn_app):
    _schule(conn_app)
    dsb.speichern(conn_app, 1, [dsb.parse_seite(FIX)], datetime(2026, 12, 11, 7, 0))
    eltern.post("/setup/schule/1/loeschen", data={"bestaetigt": "1"})
    for t in ("dsb_eintrag", "dsb_tag", "dsb_klasse", "dsb_fach"):
        assert conn_app.execute(f"select count(*) from {t}").fetchone()[0] == 0


def test_fach_ignorieren_waehlbar(eltern, conn_app):
    _schule(conn_app)
    dsb.speichern(conn_app, 1, [dsb.parse_seite(FIX)], datetime(2026, 12, 11, 7, 0))
    eltern.post("/einstellungen/dsb/zuordnung", data={"school_id": "1", "code": "M", "fach": "ignorieren"})
    assert conn_app.execute("select fach from dsb_fach where code='M'").fetchone()[0] == "ignorieren"
