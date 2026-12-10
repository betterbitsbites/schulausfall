import os

from cryptography.fernet import Fernet


def ensure_key(key_file: str) -> None:
    if os.path.exists(key_file):
        return
    os.makedirs(os.path.dirname(key_file) or ".", exist_ok=True)
    fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(Fernet.generate_key())


def _fernet(key_file: str) -> Fernet:
    with open(key_file, "rb") as f:
        return Fernet(f.read().strip())


def encrypt(plain: str, key_file: str) -> str:
    return _fernet(key_file).encrypt(plain.encode()).decode()


def decrypt(token: str, key_file: str) -> str:
    return _fernet(key_file).decrypt(token.encode()).decode()
