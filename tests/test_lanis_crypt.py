import base64
import json
from urllib.parse import parse_qs

import pytest
import responses
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from schulausfall import lanis_crypt
from schulausfall.lanis import LanisClient, LanisError

AJAX = "https://start.schulportal.hessen.de/ajax.php"


def test_aes_decrypt_openssl_vector():
    # printf hallo | openssl enc -aes-256-cbc -md md5 -a -pass pass:secret
    assert lanis_crypt.aes_decrypt("U2FsdGVkX1/ENGZ6CfloJNFTNbv3T00V31oPYim93qY=", b"secret") == "hallo"


def test_aes_roundtrip():
    enc = lanis_crypt.aes_encrypt("Grüße <b>x</b>", b"k" * 40)
    assert base64.b64decode(enc)[:8] == b"Salted__"
    assert lanis_crypt.aes_decrypt(enc, b"k" * 40) == "Grüße <b>x</b>"


def test_decrypt_encoded_tags():
    secret = b"abc"
    html = f"<td><encoded>{lanis_crypt.aes_encrypt('entschuldigt', secret)}</encoded></td><td><encoded></encoded></td>"
    assert lanis_crypt.decrypt_encoded(html, secret) == "<td>entschuldigt</td><td></td>"
    assert lanis_crypt.decrypt_encoded("<encoded>kaputt!</encoded>", secret) == ""


def _server(challenge_ok=True):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.public_key().public_bytes(serialization.Encoding.PEM,
                                        serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    responses.add(responses.GET, AJAX, json={"publickey": pem})

    def hs(req):
        secret = key.decrypt(base64.b64decode(parse_qs(req.body)["key"][0]), padding.PKCS1v15())
        ch = lanis_crypt.aes_encrypt(secret.decode() if challenge_ok else "falsch", secret)
        return 200, {}, json.dumps({"challenge": ch})
    responses.add_callback(responses.POST, AJAX, callback=hs)


@responses.activate
def test_handshake_and_page_decryption():
    _server()
    c = LanisClient("1", "u", "pw")
    c.enable_decryption()
    assert c.secret
    enc = lanis_crypt.aes_encrypt("anwesend", c.secret)
    responses.add(responses.GET, "https://start.schulportal.hessen.de/meinunterricht.php",
                  body=f"<td><encoded>{enc}</encoded></td>")
    assert c.get_page("/meinunterricht.php") == "<td>anwesend</td>"


@responses.activate
def test_handshake_failure_raises_lanis_error():
    _server(challenge_ok=False)
    c = LanisClient("1", "u", "pw")
    with pytest.raises(LanisError):
        c.enable_decryption()
    assert c.secret is None


@responses.activate
def test_handshake_network_error():
    responses.add(responses.GET, AJAX, status=500)
    with pytest.raises(LanisError):
        LanisClient("1", "u", "pw").enable_decryption()
