"""Parser für den HTML-Vertretungsplan des Schulportals Hessen.

Struktur (Stand 12/2026, vgl. liblanis): je Tag ein ``div#tagDD_MM_YYYY`` mit
Überschrift (heute/morgen) und ``table#vtableDD_MM_YYYY``; Spalten über ``th[data-field]``.
"""
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

from bs4 import BeautifulSoup

log = logging.getLogger(__name__)


class VpParseError(Exception):
    pass


@dataclass
class VpRow:
    stunde_von: int
    stunde_bis: int
    klassen: list[str]
    vertretung: str = ""
    lehrkraft: str = ""
    art: str = ""
    fach: str = ""
    fach_alt: str = ""
    raum: str = ""
    hinweis: str = ""


@dataclass
class VpDay:
    day: date
    relative: Literal["heute", "morgen"] | None
    last_updated: datetime | None
    rows: list[VpRow] = field(default_factory=list)


# data-field bzw. Kopfzeilentext -> Attribut
_FIELDS = {
    "stunde": "stunde", "klasse": "klasse", "vertreter": "vertretung", "vertretung": "vertretung",
    "lehrer": "lehrkraft", "lehrkraft": "lehrkraft", "art": "art", "fach": "fach",
    "fach_alt": "fach_alt", "raum": "raum", "hinweis": "hinweis",
}
_UPDATED = re.compile(r"Letzte Aktualisierung:\s*(\d{2}\.\d{2}\.\d{4})\s*um\s*(\d{1,2}:\d{2}(?::\d{2})?)")


def _text(el) -> str:
    return " ".join(el.get_text(" ").split())


def parse_stunde(s: str) -> tuple[int, int]:
    nums = [int(n) for n in re.findall(r"\d+", s)]
    if not nums or len(nums) > 2:
        raise VpParseError(f"Unbekannte Stundenangabe: {s!r}")
    return nums[0], nums[-1]


def _parse_table(table) -> list[VpRow]:
    keys = []
    for th in table.select("thead th"):
        raw = (th.get("data-field") or _text(th)).strip().lower()
        keys.append(_FIELDS.get(raw))
    if "stunde" not in keys:
        raise VpParseError("Spalte 'Stunde' fehlt")
    rows = []
    for tr in table.select("tbody tr"):
        if tr.select("td[colspan]"):
            continue  # „Keine Einträge“
        tds = tr.find_all("td")
        values = {k: _text(td) for k, td in zip(keys, tds) if k}
        if not values.get("stunde"):
            continue
        try:
            von, bis = parse_stunde(values.pop("stunde"))
        except VpParseError as e:
            log.warning("VP-Zeile übersprungen: %s", e)
            continue
        klassen = [k.strip() for k in values.pop("klasse", "").split(",") if k.strip()]
        rows.append(VpRow(stunde_von=von, stunde_bis=bis, klassen=klassen, **values))
    return rows


def parse_vp(html: str) -> list[VpDay]:
    soup = BeautifulSoup(html, "lxml")
    panels = soup.select("div[id^=tag]")
    days = []
    for panel in panels:
        m = re.fullmatch(r"tag(\d{2})_(\d{2})_(\d{4})", panel["id"])
        if not m:
            continue
        day = date(int(m[3]), int(m[2]), int(m[1]))
        heading = panel.select_one(".panel-heading")
        htext = _text(heading).lower() if heading else ""
        relative = "heute" if "heute" in htext else "morgen" if "morgen" in htext else None
        upd = _UPDATED.search(_text(panel))
        last_updated = None
        if upd:
            t = upd[2] if upd[2].count(":") == 2 else upd[2] + ":00"
            last_updated = datetime.strptime(f"{upd[1]} {t}", "%d.%m.%Y %H:%M:%S")
        table = panel.select_one("table[id^=vtable]")
        rows = _parse_table(table) if table else []
        days.append(VpDay(day=day, relative=relative, last_updated=last_updated, rows=rows))
    if not days:
        h1 = soup.find("h1")
        if h1 and "vertretungsplan" in _text(h1).lower():
            return []  # gültige Seite ohne Tage (z. B. Ferien)
        raise VpParseError("Keine Tagesstruktur im Vertretungsplan gefunden")
    return days
