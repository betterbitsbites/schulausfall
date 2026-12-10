"""Fester Fachkatalog und Vorschlag Kurskürzel → Fach (vergleichbar über Schulen hinweg)."""
import re

FAECHER = {
    "deutsch": "Deutsch", "englisch": "Englisch", "franzoesisch": "Französisch", "spanisch": "Spanisch",
    "latein": "Latein", "chinesisch": "Chinesisch", "mathematik": "Mathematik", "biologie": "Biologie",
    "chemie": "Chemie", "physik": "Physik", "informatik": "Informatik", "geschichte": "Geschichte",
    "erdkunde": "Erdkunde/Geographie", "powi": "Politik und Wirtschaft", "religion_ev": "Religion (ev.)",
    "religion_kath": "Religion (kath.)", "ethik": "Ethik", "kunst": "Kunst", "musik": "Musik",
    "sport": "Sport", "darstellendes_spiel": "Darstellendes Spiel", "wahlunterricht": "Wahlunterricht",
    "sonstiges": "Sonstiges",
}

# (Muster auf norm_kurs ohne Zahlen-Präfix, Fach) – Reihenfolge zählt
_ENTHAELT = [("latein", "latein"), ("chinesisch", "chinesisch"), ("informatik", "informatik"),
             ("theater", "darstellendes_spiel"), ("franz", "franzoesisch"), ("spanisch", "spanisch"),
             ("astronomie", "wahlunterricht")]
_PRAEFIX = [("powi", "powi"), ("geo", "erdkunde"), ("ethi", "ethik"), ("eth", "ethik"), ("rev", "religion_ev"),
            ("rka", "religion_kath"), ("bio", "biologie"), ("spa", "spanisch"), ("spo", "sport"),
            ("ch", "chemie"), ("ph", "physik"), ("ku", "kunst"), ("mu", "musik"), ("ek", "erdkunde"),
            ("d", "deutsch"), ("e", "englisch"), ("m", "mathematik"), ("g", "geschichte"),
            ("f", "franzoesisch"), ("l", "latein")]


def norm_kurs(s: str) -> str:
    return re.sub(r"[\s_]+", "", (s or "").lower())


def vorschlag(kurs: str) -> tuple[str, bool]:
    n = norm_kurs(kurs)
    bili = "bili" in n
    core = re.sub(r"^\d{3}", "", n).replace("bili", "")
    for muster, fach in _ENTHAELT:
        if muster in core:
            return fach, bili
    if core.startswith(("wu", "wpu")):
        return "wahlunterricht", bili
    # Kürzel wie 'd01', 'e01', 'm', 'g', 'ph05', 'rkaacd02': Buchstabenpräfix bis zur ersten Ziffer
    letters = re.match(r"[a-zäöü]*", core).group(0)
    for p, fach in _PRAEFIX:
        if letters == p or (len(p) >= 2 and letters.startswith(p)):
            return fach, bili
    return "sonstiges", bili
