import pytest
import responses

from schulausfall.lanis import LanisClient, LanisLoginError, LOGIN_URL, CONNECT_URL, START

PW = "SuperGeheim1"


def _mock_login(rsps, sid=True):
    rsps.add(responses.POST, LOGIN_URL, body="ok")
    rsps.add(responses.HEAD, CONNECT_URL, status=302, headers={"Location": START + "/index.php?i=1234"})
    headers = {"Set-Cookie": "sid=abc123; Path=/; Domain=start.schulportal.hessen.de"} if sid else {}
    rsps.add(responses.HEAD, START + "/index.php", status=200, headers=headers)


@responses.activate
def test_login_success_sets_sid():
    _mock_login(responses)
    c = LanisClient("1234", "max", "pw")
    c.login()
    assert c.session.cookies.get("sid") == "abc123"
    body = responses.calls[0].request.body
    assert "user=1234.max" in body and "user2=max" in body


@responses.activate
def test_login_failure_raises_without_password_in_message():
    _mock_login(responses, sid=False)
    with pytest.raises(LanisLoginError) as e:
        LanisClient("1234", "max", PW).login()
    assert PW not in str(e.value)


def test_repr_hides_password():
    assert PW not in repr(LanisClient("1", "u", PW))


@responses.activate
def test_page_that_is_login_form_raises():
    responses.add(responses.GET, START + "/vertretungsplan.php",
                  body='<form action="https://login.schulportal.hessen.de/"><input name="password"></form>')
    with pytest.raises(LanisLoginError):
        LanisClient("1", "u", PW).get_vertretungsplan_html()


@responses.activate
def test_klassenplan_url():
    responses.add(responses.GET, START + "/stundenplan.php", body="<table>plan</table>")
    html = LanisClient("1", "u", PW).get_klassenplan_html("09a")
    assert "plan" in html
    assert "k=09a" in responses.calls[0].request.url and "a=detail_klasse" in responses.calls[0].request.url
