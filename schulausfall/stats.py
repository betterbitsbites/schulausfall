"""Statistik je Fach (Spec 5.5): Quote = ausgefallen / (geplant − unbekannt); Vertretung zählt als stattgefunden."""
from dataclasses import dataclass, field
from datetime import date

from .faecher import FAECHER
from .status import lessons_range


@dataclass
class FachStat:
    fach_key: str
    kurse: set = field(default_factory=set)
    geplant: int = 0
    stattgefunden: int = 0
    vertretung: int = 0
    ausgefallen: int = 0
    gefehlt: int = 0
    unbekannt: int = 0

    @property
    def name(self) -> str:
        return FAECHER.get(self.fach_key, self.fach_key)

    @property
    def quote(self) -> float | None:
        basis = self.geplant - self.unbekannt
        return self.ausgefallen / basis if basis else None


def stats(conn, klasse_id: int, von: date, bis: date, student_id: int | None = None,
          grund: str | None = None) -> list[FachStat]:
    return aggregate(lessons_range(conn, klasse_id, von, bis, student_id), grund)


def aggregate(lessons, grund: str | None = None) -> list[FachStat]:
    by: dict[str, FachStat] = {}
    for l in lessons:
        f = by.setdefault(l.fach_key, FachStat(l.fach_key))
        f.kurse.add(l.kurs)
        f.geplant += 1
        if l.status == "ausgefallen":
            if grund is None or l.grund == grund:
                f.ausgefallen += 1
        else:
            setattr(f, l.status, getattr(f, l.status) + 1)
    return sorted(by.values(), key=lambda f: f.name.lower())


def summe(rows: list[FachStat]) -> FachStat:
    t = FachStat("summe")
    for r in rows:
        for a in ("geplant", "stattgefunden", "vertretung", "ausgefallen", "gefehlt", "unbekannt"):
            setattr(t, a, getattr(t, a) + getattr(r, a))
    return t
