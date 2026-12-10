"""Zugriff auf das Schulportal Hessen (Lanis).

Login-Ablauf nach lanis-mobile/liblanis-for-python (core/session.py).
"""
import requests

LOGIN_URL = "https://login.schulportal.hessen.de/"
CONNECT_URL = "https://connect.schulportal.hessen.de/"
START = "https://start.schulportal.hessen.de"
TIMEOUT = 20

try:
    from importlib.metadata import version as _v
    USER_AGENT = f"schulausfall/{_v('schulausfall')}"
except Exception:  # pragma: no cover
    USER_AGENT = "schulausfall"


class LanisError(Exception):
    pass


class LanisLoginError(LanisError):
    pass


def _is_login_page(html: str) -> bool:
    return "login.schulportal.hessen.de" in html and 'name="password"' in html


class LanisClient:
    def __init__(self, school_id: str, user: str, password: str, session: requests.Session | None = None):
        self.school_id = str(school_id)
        self.user = user
        self._password = password
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.secret: bytes | None = None

    def enable_decryption(self) -> None:
        """Schlüsselaustausch mit Lanis, danach werden <encoded>-Inhalte entschlüsselt. Fehler -> LanisError."""
        import random
        from . import lanis_crypt
        secret = lanis_crypt.new_secret()
        try:
            pem = self.session.get(START + "/ajax.php", params={"f": "rsaPublicKey"}, timeout=TIMEOUT).json()["publickey"]
            r = self.session.post(START + "/ajax.php", params={"f": "rsaHandshake", "s": str(random.randint(0, 2000))},
                                  data={"key": lanis_crypt.rsa_encrypt(pem, secret)}, timeout=TIMEOUT)
            ok = lanis_crypt.aes_decrypt(r.json()["challenge"], secret).encode() == secret
        except (requests.RequestException, ValueError, KeyError, TypeError) as e:
            raise LanisError(f"Lanis-Schlüsselaustausch fehlgeschlagen: {type(e).__name__}") from None
        if not ok:
            raise LanisError("Lanis-Schlüsselaustausch fehlgeschlagen: Challenge stimmt nicht")
        self.secret = secret

    def __repr__(self) -> str:
        return f"LanisClient(school_id={self.school_id!r}, user={self.user!r})"

    def login(self) -> None:
        try:
            self.session.post(LOGIN_URL, params={"i": self.school_id}, timeout=TIMEOUT, data={
                "user": f"{self.school_id}.{self.user}", "user2": self.user, "password": self._password})
            r = self.session.head(CONNECT_URL, allow_redirects=False, timeout=TIMEOUT)
            location = r.headers.get("Location")
            if not location:
                raise LanisLoginError("Login fehlgeschlagen: keine Weiterleitung von connect")
            self.session.head(location, allow_redirects=False, timeout=TIMEOUT)
        except requests.RequestException as e:
            raise LanisLoginError(f"Login fehlgeschlagen: {type(e).__name__}") from None
        if not self.session.cookies.get("sid"):
            raise LanisLoginError("Login fehlgeschlagen: keine Sitzung (Zugangsdaten prüfen)")

    def _get(self, path: str, params: dict | None = None) -> str:
        try:
            r = self.session.get(START + path, params=params, timeout=TIMEOUT)
            r.raise_for_status()
        except requests.RequestException as e:
            raise LanisError(f"Abruf {path} fehlgeschlagen: {type(e).__name__}") from None
        r.encoding = r.encoding or "utf-8"
        if _is_login_page(r.text):
            raise LanisLoginError(f"Abruf {path}: nicht angemeldet")
        if self.secret:
            from .lanis_crypt import decrypt_encoded
            return decrypt_encoded(r.text, self.secret)
        return r.text

    def get_page(self, path: str) -> str:
        """Beliebige Seite unter start.schulportal.hessen.de, z. B. '/meinunterricht.php?a=sus_view&id=1'."""
        if not path.startswith("/"):
            path = "/" + path
        return self._get(path)

    def get_kalender_json(self, start: str, end: str) -> str:
        """Schulkalender (JSON-Liste) zwischen start und end (JJJJ-MM-TT)."""
        try:
            self.session.get(START + "/kalender.php", timeout=TIMEOUT)
            r = self.session.post(START + "/kalender.php", params={"f": "getEvents", "s": "", "start": start, "end": end},
                                  data={"f": "getEvents", "start": start, "end": end, "s": ""}, timeout=TIMEOUT)
            r.raise_for_status()
        except requests.RequestException as e:
            raise LanisError(f"Kalender fehlgeschlagen: {type(e).__name__}") from None
        return r.text

    def get_vertretungsplan_html(self) -> str:
        return self._get("/vertretungsplan.php")

    def get_vertretungsplan_json(self, tag: str) -> str:
        """AJAX-Variante (manche Schulen): tag = 'dd.mm.yyyy'."""
        try:
            r = self.session.post(START + "/vertretungsplan.php", params={"ganzerPlan": "true", "tag": tag},
                                  data={"tag": tag, "ganzerPlan": "true"}, timeout=TIMEOUT)
            r.raise_for_status()
        except requests.RequestException as e:
            raise LanisError(f"Abruf VP {tag} fehlgeschlagen: {type(e).__name__}") from None
        return r.text

    def get_klassenplan_html(self, klasse: str) -> str:
        return self._get("/stundenplan.php", {"a": "detail_klasse", "e": "1", "k": klasse})

    def logout(self) -> None:
        try:
            self.session.get(START + "/index.php", params={"logout": "all"}, timeout=TIMEOUT)
        except requests.RequestException:
            pass
