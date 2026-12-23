#!/usr/bin/env python3
"""Generate the tool-specific files from the neutral ones.

  AGENTS.md               ->  CLAUDE.md (only "@AGENTS.md")
  .agents/skills/<name>/  ->  .claude/skills/<name>/
  harness/gate.py         ->  Stop hook in .claude/settings.json and .codex/hooks.json

Codex reads AGENTS.md and .agents/skills/ directly. In the two hook files only
the entry for harness/gate.py is generated, everything else in them is kept.
Edit only the neutral files, then run:  python3 harness/sync.py
With --check nothing is written; exit 1 means the generated files are outdated.

Another tool that needs its own files gets its own step in main().
"""
import filecmp
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / ".agents" / "skills"
TARGET = ROOT / ".claude" / "skills"
MANIFEST = TARGET / ".synced.json"  # names of the skills this script created
GATE = "harness/gate.py"
TIMEOUT = 600  # seconds, a little more than TIMEOUT in gate.py
HOOKS = {
    ".claude/settings.json": f'python3 "$CLAUDE_PROJECT_DIR"/{GATE}',
    ".codex/hooks.json": f'python3 "$(git rev-parse --show-toplevel)"/{GATE}',
}
FIELDS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}


def problems(skill):
    """Check SKILL.md against the open format (https://agentskills.io/specification)."""
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    match = re.match(r"---\n(.*?)\n---(\n|$)", text, re.S)
    if not match:
        return ["no frontmatter"]
    fields = dict(re.findall(r"^([\w-]+):[ \t]*(.*)$", match[1], re.M))
    found = [f"field '{key}' is not neutral" for key in sorted(fields.keys() - FIELDS)]
    if fields.get("name", "").strip("\"' ") != skill.name:
        found.append("'name' must match the folder name")
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", skill.name) or len(skill.name) > 64:
        found.append("folder name: only a-z, 0-9 and single hyphens, max. 64 characters")
    if not fields.get("description", "").strip("\"' "):
        found.append("'description' is missing")
    return found


def same(a, b):
    """True if both folders have the same files with the same content."""
    files = [{p.relative_to(d) for p in d.rglob("*") if p.is_file()} for d in (a, b)]
    return files[0] == files[1] and all(filecmp.cmp(a / f, b / f, shallow=False) for f in files[0])


def with_gate(path, command):
    """Return the hook file's text with exactly one Stop entry for the gate."""
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    entry = {"hooks": [{"type": "command", "command": command, "timeout": TIMEOUT}]}
    stop = data.setdefault("hooks", {}).setdefault("Stop", [])
    if entry not in stop or sum(GATE in json.dumps(group) for group in stop) != 1:
        for group in stop:
            group["hooks"] = [h for h in group.get("hooks", []) if GATE not in json.dumps(h)]
        data["hooks"]["Stop"] = [g for g in stop if g["hooks"]] + [entry]
    elif path.exists():
        return path.read_text(encoding="utf-8")
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def main():
    check = "--check" in sys.argv
    if not (ROOT / "AGENTS.md").is_file():
        sys.exit("sync: AGENTS.md is missing")

    skills = sorted(p.parent for p in SOURCE.glob("*/SKILL.md"))
    names = [s.name for s in skills]
    old = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else []

    # First look for errors, so that nothing is written halfway.
    errors = [f"{s.name}: {p}" for s in skills for p in problems(s)]
    errors += [f"{n}: .claude/skills/{n} was not created by sync, move it to .agents/skills first"
               for n in names if n not in old and (TARGET / n).exists() and not same(SOURCE / n, TARGET / n)]
    hooks = {}
    for name, command in HOOKS.items():
        try:
            hooks[name] = with_gate(ROOT / name, command)
        except (ValueError, AttributeError, TypeError) as err:
            errors.append(f"{name}: not usable ({err})")
    if errors:
        sys.exit("sync: nothing written\n  " + "\n  ".join(errors))

    changed = []
    claude = ROOT / "CLAUDE.md"
    if not claude.exists() or claude.read_text(encoding="utf-8") != "@AGENTS.md\n":
        changed.append("CLAUDE.md")
        if not check:
            claude.write_text("@AGENTS.md\n", encoding="utf-8")

    for name in names:
        if not (TARGET / name).is_dir() or not same(SOURCE / name, TARGET / name):
            changed.append(f".claude/skills/{name}")
            if not check:
                shutil.rmtree(TARGET / name, ignore_errors=True)
                shutil.copytree(SOURCE / name, TARGET / name)
    for name in set(old) - set(names):
        changed.append(f".claude/skills/{name} (removed)")
        if not check:
            shutil.rmtree(TARGET / name, ignore_errors=True)
    if names != old and not check:
        TARGET.mkdir(parents=True, exist_ok=True)
        MANIFEST.write_text(json.dumps(names) + "\n", encoding="utf-8")

    for name, text in hooks.items():
        path = ROOT / name
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            changed.append(name)
            if not check:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")

    print("sync: " + (", ".join(changed) if changed else "up to date"))
    return 1 if check and changed else 0


if __name__ == "__main__":
    sys.exit(main())
