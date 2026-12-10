"""Parser für Lanis „mein Unterricht“: Kursliste und Kursmappe (Historie). Hausaufgaben werden ignoriert."""
import re
from dataclasses import dataclass
from datetime import date, datetime

from bs4 import BeautifulSoup

from .faecher import FAECHER, vorschlag


@dataclass
class LanisKursInfo:
    lanis_id: int
    name: str
    lehrkraft: str


@dataclass
class EintragInfo:
    datum: date
    stunde_von: int | None
    stunde_bis: int | None
    thema: str
    anker: str
    anwesenheit: str | None


def _text(el) -> str:
    return " ".join(el.get_text(" ").split()) if el else ""


def parse_uebersicht(html: str) -> list[LanisKursInfo]:
    out = []
    for tr in BeautifulSoup(html or "", "lxml").select("tr.printable"):
        a = tr.select_one('a[href*="a=sus_view"]')
        m = re.search(r"id=(\d+)", a["href"]) if a else None
        if not m:
            continue
        name = _text(tr.select_one("span.name")) or _text(a)
        kuerzel = ""
        for b in tr.select("button[title]"):
            km = re.search(r"\((\w+)\)\s*$", b["title"])
            if km:
                kuerzel = km.group(1)
                break
        out.append(LanisKursInfo(int(m.group(1)), name, kuerzel))
    return out


def parse_kurs(html: str) -> list[EintragInfo]:
    soup = BeautifulSoup(html or "", "lxml")
    hist = soup.select_one("#history")
    out = []
    for tr in hist.select("table tbody tr") if hist else []:
        tds = tr.find_all("td", recursive=False)
        if len(tds) < 2:
            continue
        m = re.search(r"(\d\d\.\d\d\.\d{4})", _text(tds[0]))
        if not m:
            continue
        sm = re.search(r"(\d+)\.\s*(?:-\s*(\d+)\.\s*)?Stunde", _text(tds[0].find("small")))
        von = int(sm.group(1)) if sm else None
        bis = int(sm.group(2)) if sm and sm.group(2) else von
        anker = tds[0].select_one('a[id^="eintrag"]')
        anw = None
        if len(tds) > 2 and not tds[-1].find("encoded"):
            anw = anwesenheit_text(_text(tds[-1]))
        out.append(EintragInfo(datetime.strptime(m.group(1), "%d.%m.%Y").date(), von, bis,
                               _text(tds[1].find("b")), anker["id"] if anker else "", anw))
    return out


def anwesenheit_text(raw: str | None) -> str | None:
    """Lanis setzt eine 32-stellige Kennung vor den Status ('99eda… anwesend') – nur den Status behalten."""
    t = re.sub(r"\b[0-9a-f]{32}\b", " ", raw or "")
    return " ".join(t.split()) or None


_NAMEN = {"geographie": "erdkunde", "erdkunde": "erdkunde", "politik": "powi", "evangelisch": "religion_ev",
          "katholisch": "religion_kath", "sport": "sport", "darstellendes": "darstellendes_spiel",
          "französisch": "franzoesisch"}


def fach_aus_name(name: str) -> str:
    """Fach aus dem Lanis-Kursnamen (‚Biologie 07d‘, ‚Religion - evangelisch 7‘, ‚SPO 07d‘)."""
    low = name.lower()
    for wort, fach in _NAMEN.items():
        if wort in low:
            return fach
    for key, label in FAECHER.items():
        if low.startswith(label.lower()):
            return key
    return vorschlag(re.split(r"[\s(]", name.strip())[0])[0]
