"""Lanis-Zusatzverschlüsselung (jCryption/CryptoJS-kompatibel): OpenSSL „Salted__“, AES-256-CBC, MD5-KDF.

Nur zur Kompatibilität mit Lanis (vgl. liblanis); die eigentliche Sicherheit liefert TLS.
"""
import base64
import os
import re
from hashlib import md5

from cryptography.hazmat.primitives import padding as sympad
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


def evp_bytes_to_key(password: bytes, salt: bytes, n: int) -> bytes:
    d, last = b"", b""
    while len(d) < n:
        last = md5(last + password + salt).digest()
        d += last
    return d[:n]


def _cipher(secret: bytes, salt: bytes) -> Cipher:
    kiv = evp_bytes_to_key(secret, salt, 48)
    return Cipher(algorithms.AES(kiv[:32]), modes.CBC(kiv[32:]))


def aes_encrypt(text: str, secret: bytes) -> str:
    salt = os.urandom(8)
    p = sympad.PKCS7(128).padder()
    data = p.update(text.encode()) + p.finalize()
    e = _cipher(secret, salt).encryptor()
    return base64.b64encode(b"Salted__" + salt + e.update(data) + e.finalize()).decode()


def aes_decrypt(b64: str, secret: bytes) -> str:
    raw = base64.b64decode(b64)
    if raw[:8] != b"Salted__":
        raise ValueError("kein OpenSSL-Format")
    d = _cipher(secret, raw[8:16]).decryptor()
    data = d.update(raw[16:]) + d.finalize()
    u = sympad.PKCS7(128).unpadder()
    return (u.update(data) + u.finalize()).decode()


def rsa_encrypt(pubkey_pem: str, data: bytes) -> str:
    key = serialization.load_pem_public_key(pubkey_pem.encode())
    return base64.b64encode(key.encrypt(data, padding.PKCS1v15())).decode()


def decrypt_encoded(html: str, secret: bytes) -> str:
    """Ersetzt <encoded>…</encoded> durch Klartext; nicht entschlüsselbar -> leer."""
    def repl(m):
        try:
            return aes_decrypt(m.group(1), secret) if m.group(1).strip() else ""
        except (ValueError, UnicodeDecodeError):
            return ""
    return re.sub(r"<encoded>(.*?)</encoded>", repl, html, flags=re.S)


def new_secret() -> bytes:
    return base64.b64encode(os.urandom(48))
