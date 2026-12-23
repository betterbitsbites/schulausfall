import json

import responses

from schulausfall import crypto

URL = "http://192.0.2.10:8090"
TOKEN = "geheimes-token-123"


def _schule(conn):
    conn.execute("insert into school(id,name,lanis_school_id,schulform,kreis,dsb_user) "
                 "values (1,'Musterschule','9999','Gymnasium','06999','u')")
    conn.commit()


def _angemeldet(app, conn):
    conn.execute("update school set tracker_instanz='tr-1', tracker_token_enc=?, tracker_status='wartend', "
                 "tracker_url=? where id=1", (crypto.encrypt(TOKEN, app.config["KEY_FILE"]), URL))
    conn.commit()


def test_seite_braucht_login(app):
    assert app.test_client().get("/einstellungen/tracker").status_code in (302, 401, 403)


def test_adresse_und_kontakt_speichern(eltern, conn_app):
    r = eltern.post("/einstellungen/tracker", data={"url": URL + "/", "kontakt": "k@example.org"})
    assert r.status_code == 302
    werte = dict(conn_app.execute("select key, value from setting where key like 'tracker_%'").fetchall())
    assert werte == {"tracker_url": URL, "tracker_kontakt": "k@example.org"}
    assert eltern.post("/einstellungen/tracker", data={"url": "ftp://x"}).status_code == 400
    assert eltern.post("/einstellungen/tracker", data={"url": URL},
                       headers={"Origin": "https://boese.example"}).status_code == 403


def test_seite_zeigt_schule_und_fehlende_angaben(eltern, conn_app):
    _schule(conn_app)
    conn_app.execute("update school set kreis=null"); conn_app.commit()
    html = eltern.get("/einstellungen/tracker").get_data(as_text=True)
    assert "Musterschule" in html and "Kreis" in html and "nicht angemeldet" in html


def test_angaben_speichern(eltern, conn_app):
    _schule(conn_app)
    r = eltern.post("/einstellungen/tracker/1/angaben", data={"kreis": "06611", "schulform": "gesamtschule"})
    assert r.status_code == 302
    assert tuple(conn_app.execute("select kreis, schulform from school").fetchone()) == ("06611", "gesamtschule")
    assert eltern.post("/einstellungen/tracker/1/angaben", data={"kreis": "x", "schulform": "gymnasium"}).status_code == 400
    assert eltern.post("/einstellungen/tracker/1/angaben", data={"kreis": "06611", "schulform": "uni"}).status_code == 400


@responses.activate
def test_anmelden(eltern, conn_app):
    _schule(conn_app)
    conn_app.execute("insert into setting(key,value) values ('tracker_url', ?)", (URL,)); conn_app.commit()
    responses.post(f"{URL}/api/v2/anmeldung", status=201, json={"instanz": "tr-1", "token": TOKEN, "status": "wartend"})
    assert eltern.post("/einstellungen/tracker/1/anmelden").status_code == 302
    assert conn_app.execute("select tracker_instanz from school").fetchone()[0] == "tr-1"
    html = eltern.get("/einstellungen/tracker").get_data(as_text=True)
    assert "wartend" in html and TOKEN not in html


@responses.activate
def test_anmelden_fehler_wird_angezeigt(eltern, conn_app):
    _schule(conn_app)
    conn_app.execute("insert into setting(key,value) values ('tracker_url', ?)", (URL,)); conn_app.commit()
    responses.post(f"{URL}/api/v2/anmeldung", status=429, json={"fehler": "zu viele Anfragen"})
    r = eltern.post("/einstellungen/tracker/1/anmelden")
    assert r.status_code == 502 and "zu viele Anfragen" in r.get_data(as_text=True)


def test_vorschau_zeigt_meldung_ohne_token(app, eltern, conn_app):
    _schule(conn_app)
    _angemeldet(app, conn_app)
    html = eltern.get("/einstellungen/tracker/1/vorschau").get_data(as_text=True)
    assert "tr-1" in html and "&#34;erfassung&#34;: &#34;vp&#34;" in html or '"erfassung": "vp"' in html
    assert TOKEN not in html and "Zustimmen" in html


def test_zustimmung_an_aus(app, eltern, conn_app):
    _schule(conn_app)
    _angemeldet(app, conn_app)
    conn_app.execute("update school set tracker_gestoppt='Token ungültig'"); conn_app.commit()
    eltern.post("/einstellungen/tracker/1/zustimmung", data={"aktion": "an"})
    s = conn_app.execute("select tracker_zustimmung, tracker_gestoppt from school").fetchone()
    assert s[0] and s[1] is None
    eltern.post("/einstellungen/tracker/1/zustimmung", data={"aktion": "aus"})
    assert conn_app.execute("select tracker_zustimmung from school").fetchone()[0] is None


@responses.activate
def test_jetzt_senden(app, eltern, conn_app):
    _schule(conn_app)
    _angemeldet(app, conn_app)
    conn_app.execute("insert into setting(key,value) values ('tracker_url', ?)", (URL,))
    conn_app.execute("update school set tracker_zustimmung='2026-12-11T10:00:00'"); conn_app.commit()
    responses.post(f"{URL}/api/v2/meldung", json={"angenommen": 0, "abgelehnt": []})
    assert eltern.post("/einstellungen/tracker/1/senden").status_code == 302
    assert json.loads(responses.calls[0].request.body)["instanz"] == "tr-1"
    assert conn_app.execute("select ok from tracker_sendung").fetchone()[0] == 1


@responses.activate
def test_status_aktualisieren(app, eltern, conn_app):
    _schule(conn_app)
    _angemeldet(app, conn_app)
    conn_app.execute("insert into setting(key,value) values ('tracker_url', ?)", (URL,)); conn_app.commit()
    responses.get(f"{URL}/api/v2/status", json={"status": "frei"})
    eltern.post("/einstellungen/tracker/1/status")
    assert conn_app.execute("select tracker_status from school").fetchone()[0] == "frei"


def test_abmelden_loescht_token(app, eltern, conn_app):
    _schule(conn_app)
    _angemeldet(app, conn_app)
    eltern.post("/einstellungen/tracker/1/abmelden")
    s = conn_app.execute("select tracker_instanz, tracker_token_enc, tracker_zustimmung from school").fetchone()
    assert tuple(s) == (None, None, None)


def test_unbekannte_schule_404(eltern):
    assert eltern.post("/einstellungen/tracker/9/anmelden").status_code == 404


def test_schulform_freitext_wird_vorausgewaehlt(eltern, conn_app):
    _schule(conn_app)
    conn_app.execute("update school set schulform='Integrierte Gesamtschule'"); conn_app.commit()
    html = eltern.get("/einstellungen/tracker").get_data(as_text=True)
    assert '<option value="gesamtschule" selected>' in html



def test_vorschau_zeigt_plan_meldung(app, eltern, conn_app, monkeypatch):
    from datetime import date
    _schule(conn_app)
    _angemeldet(app, conn_app)
    c = conn_app
    c.execute("insert into klasse(id,school_id,name,tracking_start) values (5,1,'9a','2026-12-01')")
    c.execute("insert into plan_version(id,klasse_id,gueltig_ab) values (5,5,'2026-12-01')")
    c.execute("insert into plan_entry(plan_version_id,wochentag,stunde,kurs) values (5,4,1,'CH')")
    fid = c.execute("insert into vp_fetch(klasse_id,fetched_at,ok) values (5,'2026-12-11T07:00',1)").lastrowid
    c.execute("insert into vp_day(fetch_id,day,relative) values (?,'2026-12-11','heute')", (fid,))
    c.commit()
    monkeypatch.setattr("schulausfall.views_tracker.heute", lambda: date(2026, 12, 11))
    html = eltern.get("/einstellungen/tracker/1/vorschau").get_data(as_text=True)
    assert "&#34;plan&#34;" in html or '"plan"' in html
    assert "Lanis" in eltern.get("/einstellungen/tracker").get_data(as_text=True)


def test_zustimmung_setzt_auch_plan(app, eltern, conn_app):
    _schule(conn_app)
    _angemeldet(app, conn_app)
    eltern.post("/einstellungen/tracker/1/zustimmung", data={"aktion": "an"})
    assert conn_app.execute("select tracker_zustimmung_plan from school").fetchone()[0]
    eltern.post("/einstellungen/tracker/1/zustimmung", data={"aktion": "aus"})
    assert conn_app.execute("select tracker_zustimmung_plan from school").fetchone()[0] is None


def test_hinweis_bei_geaenderter_adresse(app, eltern, conn_app):
    _schule(conn_app)
    _angemeldet(app, conn_app)
    conn_app.execute("insert into setting(key,value) values ('tracker_url', 'http://198.51.100.7:8090')")
    conn_app.commit()
    html = eltern.get("/einstellungen/tracker").get_data(as_text=True)
    assert "Es wird nichts gesendet" in html
    conn_app.execute("update setting set value=? where key='tracker_url'", (URL + "/",))
    conn_app.commit()
    assert "Es wird nichts gesendet" not in eltern.get("/einstellungen/tracker").get_data(as_text=True)


# --- #9: E-Mail-Bestätigung beim Tracker ---

@responses.activate
def test_anmelden_mit_bestaetigungsmail_zeigt_offen(eltern, conn_app):
    _schule(conn_app)
    conn_app.execute("insert into setting(key,value) values ('tracker_url', ?)", (URL,)); conn_app.commit()
    responses.post(f"{URL}/api/v2/anmeldung", status=201,
                   json={"instanz": "tr-1", "token": TOKEN, "status": "wartend", "bestaetigung_gesendet": True})
    eltern.post("/einstellungen/tracker/1/anmelden")
    html = eltern.get("/einstellungen/tracker").get_data(as_text=True)
    assert "noch nicht bestätigt" in html and "Mail erneut senden" in html


@responses.activate
def test_status_uebernimmt_bestaetigung(eltern, app, conn_app):
    _schule(conn_app)
    _angemeldet(app, conn_app)
    conn_app.execute("insert into setting(key,value) values ('tracker_url', ?)", (URL,)); conn_app.commit()
    responses.get(f"{URL}/api/v2/status", json={"status": "wartend", "kontakt_bestaetigt": False,
                                                 "bestaetigung_moeglich": True, "bestaetigung_noetig": True})
    eltern.post("/einstellungen/tracker/1/status")
    html = eltern.get("/einstellungen/tracker").get_data(as_text=True)
    assert "noch nicht bestätigt" in html and "nicht freigegeben" in html
    responses.replace(responses.GET, f"{URL}/api/v2/status", json={"status": "frei", "kontakt_bestaetigt": True,
                                                                    "bestaetigung_moeglich": True})
    eltern.post("/einstellungen/tracker/1/status")
    assert "Adresse beim Tracker bestätigt" in eltern.get("/einstellungen/tracker").get_data(as_text=True)
    # älterer Tracker ohne Angaben: Stand bleibt
    responses.replace(responses.GET, f"{URL}/api/v2/status", json={"status": "frei"})
    eltern.post("/einstellungen/tracker/1/status")
    assert conn_app.execute("select tracker_bestaetigt from school").fetchone()[0] == 1


@responses.activate
def test_status_ohne_mailversand_zeigt_nichts(eltern, app, conn_app):
    _schule(conn_app)
    _angemeldet(app, conn_app)
    conn_app.execute("insert into setting(key,value) values ('tracker_url', ?)", (URL,)); conn_app.commit()
    responses.get(f"{URL}/api/v2/status", json={"status": "wartend", "kontakt_bestaetigt": False,
                                                 "bestaetigung_moeglich": False, "bestaetigung_noetig": False})
    eltern.post("/einstellungen/tracker/1/status")
    html = eltern.get("/einstellungen/tracker").get_data(as_text=True)
    assert "bestätigt" not in html.split("<h2>", 1)[1]


@responses.activate
def test_bestaetigung_erneut_anfordern(eltern, app, conn_app):
    _schule(conn_app)
    _angemeldet(app, conn_app)
    conn_app.execute("insert into setting(key,value) values ('tracker_url', ?)", (URL,)); conn_app.commit()
    responses.post(f"{URL}/api/v2/bestaetigung", json={"gesendet": True})
    r = eltern.post("/einstellungen/tracker/1/bestaetigung")
    assert r.status_code == 200 and "Bestätigungsmail gesendet" in r.get_data(as_text=True)
    assert responses.calls[0].request.headers["Authorization"] == f"Bearer {TOKEN}"
    responses.replace(responses.POST, f"{URL}/api/v2/bestaetigung", status=409, json={"fehler": "gerade erst gesendet"})
    r = eltern.post("/einstellungen/tracker/1/bestaetigung")
    assert r.status_code == 502 and "gerade erst gesendet" in r.get_data(as_text=True)
    responses.replace(responses.POST, f"{URL}/api/v2/bestaetigung", status=404)
    assert "keine E-Mail-Bestätigung" in eltern.post("/einstellungen/tracker/1/bestaetigung").get_data(as_text=True)
