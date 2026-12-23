#!/usr/bin/env python3
"""Quality gate: runs the checks from harness/gate.json.

Works from any agent hook, from CI or by hand:  python3 harness/gate.py [--force]

Exit codes
  0  all checks passed (or nothing changed since the last pass)
  2  a check failed; the reason is on stderr, the agent should fix it and retry
  1  a human is needed: MAX_ATTEMPTS failures in a row (see harness/FAILED),
     or a tool is missing / gate.json is broken

All messages go to stderr. stdout only gets "{}", because Codex accepts nothing
but JSON from a Stop hook, and Claude Code ignores exit 2 when stdout is empty
and stderr looks like a missing script ("No such file ...").

After a pass the counter starts again. While harness/FAILED exists, failures are
only reported (exit 1), so an agent cannot loop forever; it disappears with the
next pass, or delete it to allow new attempts.
"""
import hashlib
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

MAX_ATTEMPTS = 3
TIMEOUT = 540  # seconds per check; agent hooks often stop after 600
TAIL_LINES = 15

HARNESS = Path(__file__).resolve().parent
ROOT = HARNESS.parent
STATE = HARNESS / ".state.json"
FAILED = HARNESS / "FAILED"
LOG = HARNESS / "last.log"


def say(text):
    print(text, file=sys.stderr)


class SetupError(Exception):
    """The gate itself cannot run; retrying does not help."""


def python():
    """The project's virtual environment if there is one, else this Python."""
    venv = ROOT / ".venv" / "bin" / "python"
    return str(venv) if venv.exists() else sys.executable


def fingerprint():
    """Hash of commit, changes and new files; None outside of git."""
    def git(*args):
        return subprocess.run(["git", "-C", str(ROOT), *args], check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
    try:
        digest = hashlib.sha256(git("rev-parse", "HEAD") + git("diff", "HEAD", "--binary"))
        for name in git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
            path = ROOT / os.fsdecode(name)
            if name and path.is_file():
                digest.update(name + b"\0" + path.read_bytes())
        return digest.hexdigest()
    except (OSError, subprocess.CalledProcessError):
        return None


def load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def run(check):
    """Run one check, return (exit code, output)."""
    cmd = [python() if part == "{python}" else part for part in check["cmd"]]
    try:
        proc = subprocess.Popen(cmd, cwd=ROOT / check.get("cwd", "."), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                start_new_session=True)
    except OSError as err:
        raise SetupError(f"{check['name']}: cannot start {cmd[0]} ({err.strerror})")
    try:
        out = proc.communicate(timeout=TIMEOUT)[0].decode(errors="replace")
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        out = proc.communicate()[0].decode(errors="replace")
        return 124, f"{out}\ntimeout after {TIMEOUT} s"
    if "-m" in cmd and f"No module named {cmd[cmd.index('-m') + 1]}" in out:
        raise SetupError(f"{check['name']}: {out.strip().splitlines()[-1]}")
    if proc.returncode in (126, 127):  # shell: command not executable / not found
        raise SetupError(f"{check['name']}: {(out.strip().splitlines() or ['command not found'])[-1]}")
    return proc.returncode, out


def main():
    try:
        checks = json.loads((HARNESS / "gate.json").read_text(encoding="utf-8"))["checks"]
    except (OSError, ValueError, KeyError, TypeError) as err:
        raise SetupError(f"harness/gate.json is not usable: {err}")

    state = load(STATE, {})
    before = fingerprint()
    if before and before == state.get("passed") and "--force" not in sys.argv:
        say("gate: unchanged since the last pass")
        return 0

    for check in checks:
        code, out = run(check)
        if code == 0:
            continue
        LOG.write_text(out, encoding="utf-8")
        attempt = state.get("attempts", 0) + 1
        tail = "\n".join(out.strip().splitlines()[-TAIL_LINES:])
        give_up = attempt >= MAX_ATTEMPTS or FAILED.exists()
        head = f"gate: {check['name']} failed (exit {code}, "
        head += "giving up, a human is needed)" if give_up else f"attempt {attempt} of {MAX_ATTEMPTS})"
        STATE.write_text(json.dumps({"attempts": 0 if give_up else attempt}), encoding="utf-8")
        if give_up:
            FAILED.write_text(f"{head}\n\n{tail}\n", encoding="utf-8")
        say(f"{head}\n{tail}\nFull output: harness/last.log")
        return 1 if give_up else 2

    STATE.write_text(json.dumps({"passed": before}), encoding="utf-8")
    FAILED.unlink(missing_ok=True)
    LOG.unlink(missing_ok=True)
    say(f"gate: {len(checks)} checks passed")
    return 0


if __name__ == "__main__":
    print("{}", flush=True)
    try:
        sys.exit(main())
    except SetupError as err:
        say(f"gate: not run - {err}")
        sys.exit(1)
