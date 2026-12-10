"""Öffentliche Schulliste des Schulportals Hessen (Name/Ort zur Schulnummer)."""
import requests

SCHOOLLIST_URL = "https://startcache.schulportal.hessen.de/exporteur.php?a=schoollist"


def lookup_school(school_id: str) -> dict | None:
    try:
        r = requests.get(SCHOOLLIST_URL, timeout=20, headers={"User-Agent": "schulausfall"})
        r.raise_for_status()
        for bezirk in r.json():
            for s in bezirk.get("Schulen", []):
                if str(s.get("Id")) == str(school_id).strip():
                    return {"name": s.get("Name", ""), "ort": s.get("Ort", "")}
    except (requests.RequestException, ValueError):
        return None
    return None
