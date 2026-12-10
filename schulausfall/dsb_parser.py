"""Vertretungsplan-Seiten aus DSBmobile (Untis-HTML-Export „Info-Stundenplan“).

Gelesen werden nur Datum, Stand, betroffene Klassen und je Zeile Klasse, Stunde, Art und das
geplante Fach. Vertreter, Raum und Text werden gar nicht erst übernommen (Lehrerkürzel, Freitext).
Untis schreibt Änderungen als „<s>alt</s>?neu“, Entfall als „<s>alt</s>“; maßgeblich ist das alte Fach."""
import re
from dataclasses import dataclass, field
from datetime import date, datetime

from bs4 import BeautifulSoup


@dataclass(frozen=True)
class Zeile:
    klasse: str
    stunde: int
    art: str
    fach: str


@dataclass
class Seite:
    datum: date
    stand: datetime | None
    betroffene: list[str] = field(default_factory=list)
    zeilen: list[Zeile] = field(default_factory=list)


def _text(el) -> str:
    return el.get_text(" ", strip=True).replace("\xa0", " ").strip()


def _geplantes_fach(td) -> str:
    s = td.find("s")
    if s is not None:
        return _text(s)
    return _text(td).split("?")[0].strip()


def _stunden(text: str) -> list[int]:
    zahlen = [int(x) for x in re.findall(r"\d+", text)]
    if len(zahlen) == 2 and zahlen[0] <= zahlen[1] <= zahlen[0] + 12:
        return list(range(zahlen[0], zahlen[1] + 1))
    return zahlen[:1]


def _spalten(liste) -> dict[str, int]:
    """Spaltenindex aus der Kopfzeile (Untis-Spalten sind je Schule konfigurierbar)."""
    namen = [_text(th).lower() for th in liste.find_all("th")]
    idx: dict[str, int] = {}
    for i, n in enumerate(namen):
        if n == "art":
            idx["art"] = i
        elif n == "stunde":
            idx["stunde"] = i
        elif n == "(fach)":
            idx["fach_alt"] = i
        elif n == "fach":
            idx["fach"] = i
        elif n.startswith("klasse"):
            idx["klasse"] = i
    if not {"art", "stunde"} <= idx.keys() or not ({"fach", "fach_alt"} & idx.keys()):
        raise ValueError("Untis-Tabelle ohne Spalten Art/Stunde/Fach")
    return idx


def _klassen(text: str) -> list[str]:
    return list(dict.fromkeys(text.replace(",", " ").split()))


def _tag(titel, liste, info, stand) -> Seite:
    m = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", _text(titel))
    if not m:
        raise ValueError("Datum fehlt")
    idx = _spalten(liste)
    betroffene: list[str] = []
    for tr in (info.find_all("tr") if info is not None else []):
        tds = tr.find_all("td")
        if len(tds) == 2 and _text(tds[0]).startswith("Betroffene Klassen"):
            betroffene = [k.strip() for k in _text(tds[1]).split(",") if k.strip()]
    zeilen: list[Zeile] = []
    klassen: list[str] = []
    for tr in liste.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) == 1 and "inline_header" in (tds[0].get("class") or []):
            klassen = _klassen(_text(tds[0]))  # „05b  05b“ (Kurz- und Langname) oder „05a, 05b“
            continue
        if len(tds) <= max(idx.values()):
            continue
        zk = _klassen(_text(tds[idx["klasse"]])) if "klasse" in idx else klassen
        if not zk:
            continue
        fach = _geplantes_fach(tds[idx["fach_alt"]]) if "fach_alt" in idx else ""
        if not fach and "fach" in idx:
            fach = _geplantes_fach(tds[idx["fach"]])
        art = _text(tds[idx["art"]])
        for stunde in _stunden(_text(tds[idx["stunde"]])):
            zeilen.extend(Zeile(k, stunde, art, fach) for k in zk)
    return Seite(date(int(m[3]), int(m[2]), int(m[1])), stand, betroffene, zeilen)


def parse_seiten(html: bytes | str) -> list[Seite]:
    """Alle Tage einer Datei (Untis kann heute und morgen in eine Datei schreiben). Zeichensatz aus <meta>."""
    soup = BeautifulSoup(html, "lxml")
    stand = None
    kopf = soup.find("table", class_="mon_head")
    if kopf:
        ms = re.search(r"Stand:\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\s+(\d{1,2}):(\d{2})", _text(kopf))
        if ms:
            stand = datetime(int(ms[3]), int(ms[2]), int(ms[1]), int(ms[4]), int(ms[5]))
    seiten: list[Seite] = []
    titel = info = None
    for el in soup.find_all(["div", "table"]):
        klassen = el.get("class") or []
        if "mon_title" in klassen:
            titel, info = el, None
        elif el.name == "table" and "info" in klassen:
            info = el
        elif el.name == "table" and "mon_list" in klassen and titel is not None:
            seiten.append(_tag(titel, el, info, stand))
            titel = info = None
    if not seiten:
        raise ValueError("keine Untis-Vertretungsplanseite")
    return seiten


def parse_seite(html: bytes | str) -> Seite:
    """Erster (meist einziger) Tag einer Datei."""
    return parse_seiten(html)[0]
