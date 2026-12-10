"""Parser für den Lanis-Klassenstundenplan (stundenplan.php?a=detail_klasse), Tabelle in ``#all``."""
import re
from dataclasses import dataclass, field
from datetime import date

from bs4 import BeautifulSoup, NavigableString


class PlanParseError(Exception):
    pass


@dataclass
class PlanEntryData:
    wochentag: int
    stunde: int
    kurs: str
    raum: str = ""
    lehrkraft: str = ""
    lerngruppe: str = ""


@dataclass
class KlassenPlan:
    gueltig_ab: date | None
    zeiten: dict[int, tuple[str, str]] = field(default_factory=dict)
    entries: list[PlanEntryData] = field(default_factory=list)


def _t(s) -> str:
    return " ".join(str(s).split())


def _entry(div, tag: int, stunde: int) -> PlanEntryData:
    b = div.find("b")
    kurs = _t(b.get_text()) if b else ""
    raum = ""
    if b:
        for sib in b.next_siblings:
            if isinstance(sib, NavigableString) and _t(sib):
                raum = _t(sib)
                break
            if getattr(sib, "name", None) in ("br", "small"):
                break
    small = div.find("small")
    m = re.search(r"\(([^()]*)\)\s*$", div.get("title", "").strip())
    return PlanEntryData(tag, stunde, kurs, raum, _t(small.get_text()) if small else "", m[1] if m else "")


def parse_klassenplan(html: str) -> KlassenPlan:
    soup = BeautifulSoup(html, "lxml")
    container = soup.select_one("#all")
    table = container.find("table") if container else None
    if table is None:
        raise PlanParseError("Gesamtplan-Tabelle nicht gefunden")
    m = re.search(r"gültig\s+ab\s+(\d{2})\.(\d{2})\.(\d{4})", container.get_text(" "))
    plan = KlassenPlan(gueltig_ab=date(int(m[3]), int(m[2]), int(m[1])) if m else None)

    busy: dict[int, int] = {}  # wochentag -> belegt bis einschließlich Stunde
    for tr in table.select("tbody > tr"):
        cells = tr.find_all("td", recursive=False)
        if not cells:
            continue
        num = re.search(r"(\d+)\.", cells[0].get_text(" "))
        if not num:
            continue  # Leerzeile
        stunde = int(num[1])
        zeit = re.search(r"(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})", cells[0].get_text(" "))
        if zeit:
            plan.zeiten[stunde] = (zeit[1].zfill(5), zeit[2].zfill(5))
        it = iter(cells[1:])
        for tag in range(5):
            if busy.get(tag, 0) >= stunde:
                continue
            td = next(it, None)
            if td is None:
                break
            span = int(td.get("rowspan", 1) or 1)
            busy[tag] = stunde + span - 1
            for div in td.select("div.stunde"):
                for s in range(stunde, stunde + span):
                    plan.entries.append(_entry(div, tag, s))
    if not plan.zeiten:
        raise PlanParseError("Keine Stunden im Gesamtplan erkannt")
    return plan
