from datetime import datetime

import pytest

from schulausfall.schedule import DEFAULT_WINDOWS, is_due, parse_windows

W = parse_windows(DEFAULT_WINDOWS)


@pytest.mark.parametrize("ts,due", [
    ("2026-12-10 06:25", False),   # Do vor Beginn
    ("2026-12-10 06:30", True),
    ("2026-12-10 06:35", True),
    ("2026-12-10 13:30", True),
    ("2026-12-10 13:35", False),   # Lücke bis 14:00
    ("2026-12-10 14:00", True),
    ("2026-12-10 14:15", False),
    ("2026-12-10 14:30", True),
    ("2026-12-10 22:00", True),
    ("2026-12-10 22:30", False),
    ("2026-12-12 08:00", False),   # Samstag: kein 5-Minuten-Takt
    ("2026-12-13 18:00", True),    # Sonntag abends: Plan für Montag
])
def test_default_windows(ts, due):
    assert is_due(datetime.strptime(ts, "%Y-%m-%d %H:%M"), W) is due


def test_parse_windows_rejects_garbage():
    with pytest.raises(ValueError):
        parse_windows("mo-fr 06:30/5")
