import json

import responses

from schulausfall.schools import SCHOOLLIST_URL, lookup_school

LIST = [{"Id": "7", "Name": "Bezirk", "Schulen": [{"Id": "4387", "Name": "Muster-Gymnasium", "Ort": "Musterstadt"}]}]


@responses.activate
def test_lookup_known_school():
    responses.add(responses.GET, SCHOOLLIST_URL, body=json.dumps(LIST))
    assert lookup_school("4387") == {"name": "Muster-Gymnasium", "ort": "Musterstadt"}


@responses.activate
def test_lookup_unknown_or_unreachable_returns_none():
    responses.add(responses.GET, SCHOOLLIST_URL, body=json.dumps(LIST))
    assert lookup_school("1") is None
    responses.replace(responses.GET, SCHOOLLIST_URL, status=500)
    assert lookup_school("4387") is None
