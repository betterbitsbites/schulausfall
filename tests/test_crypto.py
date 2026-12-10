import os
from schulausfall import crypto


def test_encrypt_roundtrip_and_key_perms(tmp_path):
    kf = str(tmp_path / "k")
    crypto.ensure_key(kf)
    assert oct(os.stat(kf).st_mode & 0o777) == "0o600"
    t = crypto.encrypt("geheim", kf)
    assert "geheim" not in t and crypto.decrypt(t, kf) == "geheim"


def test_ensure_key_keeps_existing(tmp_path):
    kf = str(tmp_path / "k")
    crypto.ensure_key(kf)
    first = open(kf).read()
    crypto.ensure_key(kf)
    assert open(kf).read() == first
