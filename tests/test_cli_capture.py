from schulausfall import cli


class FakeClient:
    def __init__(self, school_id, user, password):
        self.password = password
    def login(self): pass
    def get_vertretungsplan_html(self): return '<div data-tag="10.12.2026"></div>'
    def get_vertretungsplan_json(self, tag): return '[{"Stunde":"1"}]'
    def get_klassenplan_html(self, klasse): return "<table>" + klasse + "</table>"
    def get_page(self, path): return ""
    def logout(self): pass


def test_capture_writes_files(app, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "LanisClient", FakeClient)
    monkeypatch.setattr(cli, "getpass", lambda prompt="": "pw")
    out = tmp_path / "cap"
    res = app.test_cli_runner().invoke(args=["capture", "--school-id", "1", "--user", "u",
                                              "--klasse", "09a", "--out", str(out)])
    assert res.exit_code == 0, res.output
    assert (out / "vertretungsplan.html").read_text().startswith("<div")
    assert (out / "klassenplan.html").read_text() == "<table>09a</table>"
    assert (out / "vp_10.12.2026.json").exists()
    assert "pw" not in res.output


def test_capture_saves_meinunterricht_and_courses(app, tmp_path, monkeypatch):
    from schulausfall import cli

    class F(FakeClient):
        def get_page(self, path):
            if path == "/meinunterricht.php":
                return ('<a href="meinunterricht.php?a=sus_view&id=11">Bio</a>'
                        '<a href="meinunterricht.php?a=sus_view&amp;id=12">D</a>'
                        '<a href="meinunterricht.php?a=sus_view&id=11">Bio</a>')
            return "<h1>Kurs " + path + "</h1>"

    monkeypatch.setattr(cli, "LanisClient", F)
    monkeypatch.setattr(cli, "getpass", lambda prompt="": "pw")
    out = tmp_path / "cap"
    res = app.test_cli_runner().invoke(args=["capture", "--school-id", "1", "--user", "u", "--klasse", "07d",
                                              "--out", str(out)])
    assert res.exit_code == 0, res.output
    assert (out / "meinunterricht.html").exists()
    assert sorted(p.name for p in out.glob("kurs_*.html")) == ["kurs_11.html", "kurs_12.html"]


def test_capture_saves_kalender(app, tmp_path, monkeypatch):
    from schulausfall import cli

    class F(FakeClient):
        def get_kalender_json(self, start, end):
            assert start < end
            return '[{"title": "Beweglicher Ferientag"}]'

    monkeypatch.setattr(cli, "LanisClient", F)
    monkeypatch.setattr(cli, "getpass", lambda prompt="": "pw")
    out = tmp_path / "cap"
    res = app.test_cli_runner().invoke(args=["capture", "--school-id", "1", "--user", "u", "--klasse", "07d",
                                              "--out", str(out)])
    assert res.exit_code == 0, res.output
    assert "Beweglicher" in (out / "kalender.json").read_text(encoding="utf-8")
