"""Ferien und Feiertage je Bundesland aus OpenHolidays (https://openholidaysapi.org)."""
import logging
from datetime import date

import requests

log = logging.getLogger(__name__)
API = "https://openholidaysapi.org"


def fetch_holidays(bundesland: str, von: date, bis: date) -> list[tuple[date, date, str]]:
    sub = f"DE-{bundesland}"
    params = {"countryIsoCode": "DE", "subdivisionCode": sub, "languageIsoCode": "DE",
              "validFrom": von.isoformat(), "validTo": bis.isoformat()}
    out = []
    try:
        for ep in ("SchoolHolidays", "PublicHolidays"):
            r = requests.get(f"{API}/{ep}", params=params, timeout=20,
                             headers={"User-Agent": "schulausfall", "Accept": "application/json"})
            r.raise_for_status()
            for h in r.json():
                if ep == "PublicHolidays" and not h.get("nationwide") and \
                        sub not in {s.get("code") for s in h.get("subdivisions", [])}:
                    continue
                name = next((n["text"] for n in h.get("name", []) if n.get("language") == "DE"),
                            h.get("name", [{}])[0].get("text", "Ferien"))
                out.append((date.fromisoformat(h["startDate"]), date.fromisoformat(h["endDate"]), name))
    except (requests.RequestException, ValueError, KeyError, IndexError) as e:
        log.warning("Ferien für %s nicht abrufbar: %s", bundesland, e)
        return []
    return out


def sync_holidays(conn, bundesland: str, schuljahr_start: date) -> int:
    """Ersetzt API-Einträge im Schuljahr ab schuljahr_start (1.8.) und im Folgejahr; manuelle bleiben."""
    von = schuljahr_start
    bis = date(von.year + 2, 7, 31)
    got = fetch_holidays(bundesland, von, bis)
    if not got:
        return 0
    with conn:
        conn.execute("delete from holiday where quelle='api' and bundesland=? and datum_bis>=? and datum_von<=?",
                     (bundesland, von.isoformat(), bis.isoformat()))
        conn.executemany("insert into holiday(bundesland, datum_von, datum_bis, name, quelle) values (?,?,?,?,'api')",
                         [(bundesland, a.isoformat(), b.isoformat(), n) for a, b, n in got])
    return len(got)


def is_schulfrei(conn, bundesland: str, day: date, school_id: int | None = None) -> str | None:
    """Name des Ferien-/Feiertags; schulbezogene Einträge (Lanis-Kalender, school_id) nur für diese Schule."""
    row = conn.execute("""select name from holiday where bundesland=? and datum_von<=? and datum_bis>=?
                          and (school_id is null or school_id=?)
                          order by school_id is null, quelle desc limit 1""",
                       (bundesland, day.isoformat(), day.isoformat(), school_id)).fetchone()
    return row[0] if row else None


def sync_all(conn, today: date) -> None:
    start = date(today.year if today.month >= 8 else today.year - 1, 8, 1)
    for (bl,) in conn.execute("select distinct bundesland from school").fetchall():
        sync_holidays(conn, bl, start)
