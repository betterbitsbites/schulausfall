"""Abrufzeitfenster, z. B. ``"mo-fr 06:30-13:30/5; mo-so 14:00-22:00/30"``."""
import re
from dataclasses import dataclass
from datetime import datetime

DEFAULT_WINDOWS = "mo-fr 06:30-13:30/5; mo-so 14:00-22:00/30"
_DAYS = ["mo", "di", "mi", "do", "fr", "sa", "so"]
_RE = re.compile(r"^(\w\w)(?:-(\w\w))?\s+(\d\d):(\d\d)-(\d\d):(\d\d)/(\d+)$")


@dataclass(frozen=True)
class Window:
    days: frozenset[int]
    start: int  # Minuten seit Mitternacht
    end: int
    step: int


def parse_windows(spec: str) -> list[Window]:
    out = []
    for part in filter(None, (p.strip().lower() for p in spec.split(";"))):
        m = _RE.match(part)
        if not m or m[1] not in _DAYS or (m[2] and m[2] not in _DAYS) or int(m[7]) <= 0:
            raise ValueError(f"Ungültiges Abrufzeitfenster: {part!r}")
        a = _DAYS.index(m[1])
        b = _DAYS.index(m[2]) if m[2] else a
        tage = range(a, b + 1) if b >= a else [*range(a, 7), *range(0, b + 1)]  # z. B. so-do
        out.append(Window(frozenset(tage), int(m[3]) * 60 + int(m[4]),
                          int(m[5]) * 60 + int(m[6]), int(m[7])))
    return out


def is_due(now: datetime, windows: list[Window]) -> bool:
    minute = now.hour * 60 + now.minute
    return any(now.weekday() in w.days and w.start <= minute <= w.end and (minute - w.start) % w.step == 0
               for w in windows)
