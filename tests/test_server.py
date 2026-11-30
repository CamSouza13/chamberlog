import base64
import datetime as dt
import json
import threading
import urllib.error
import urllib.request

import pandas as pd
import pytest

from chamberlog import validate
from chamberlog.server import MAX_BODY_BYTES, Store, make_server

TOKEN = "test-token-0123456789"
LIMITS = {"co2": {"low": 400, "high": 1500}, "air_temperature": {"low": 18, "high": 28}}


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "db.sqlite"), LIMITS)
    yield s
    s.close()


@pytest.fixture
def base(store):
    server = make_server(store, TOKEN, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def call(url, body=None, auth=f"Bearer {TOKEN}", raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(url, data=data, headers={"Authorization": auth} if auth else {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), e.headers


MSG = {"chamber_id": "c1", "sensor_id": "n1", "time": "2026-11-30T10:00:00Z",
       "readings": {"co2": 820.5, "air_temperature": 23.1, "relative_humidity": None}}


def test_ingest_stores_canonical_rows(store):
    out = store.ingest(MSG)
    assert out == {"time": "2026-11-30T10:00:00Z", "stored": 3, "duplicates": 0, "alerts": []}
    df = store.readings()
    assert validate(df) == []
    assert dict(zip(df["variable"], df["qc"])) == {"air_temperature": "good", "co2": "good", "relative_humidity": "missing"}
    assert df.loc[df["variable"] == "co2", "unit"].item() == "ppm"


def test_repeated_message_is_ignored(store):
    store.ingest(MSG)
    assert store.ingest(MSG)["duplicates"] == 3
    assert len(store.readings()) == 3


def test_limits_raise_alerts_and_implausible_values_are_suspect(store):
    out = store.ingest({"chamber_id": "c1", "time": "2026-11-30T10:05:00Z",
                        "readings": {"co2": 2100, "air_temperature": 15.0, "o2": 140}})
    assert out["alerts"] == [{"variable": "co2", "value": 2100.0, "bound": "high", "limit": 1500.0},
                             {"variable": "air_temperature", "value": 15.0, "bound": "low", "limit": 18.0}]
    df = store.readings()
    assert df.loc[df["variable"] == "o2", "qc"].item() == "suspect"
    assert [a["variable"] for a in store.alerts("c1")] == ["air_temperature", "co2"]
    assert store.alerts("other") == []


def test_server_clock_is_used_when_time_is_absent(store):
    now = dt.datetime(2026, 11, 30, 12, 0, 0, tzinfo=dt.timezone.utc)
    assert store.ingest({"chamber_id": "c1", "readings": {"co2": 500}}, now=now)["time"] == "2026-11-30T12:00:00Z"


@pytest.mark.parametrize("payload, message", [
    ({"readings": {"co2": 1}}, "chamber_id is required"),
    ({"chamber_id": "c", "readings": {}}, "non-empty"),
    ({"chamber_id": "c", "readings": {"bananas": 1}}, "unknown variables"),
    ({"chamber_id": "c", "readings": {"co2": "high"}}, "must be a number"),
    ({"chamber_id": "c", "readings": {"co2": True}}, "must be a number"),
    ({"chamber_id": "c", "time": "yesterday", "readings": {"co2": 1}}, "UTC ISO 8601"),
    ([1, 2], "JSON object"),
])
def test_bad_messages_are_rejected(store, payload, message):
    with pytest.raises(ValueError, match=message):
        store.ingest(payload)
    assert store.readings().empty


def test_filters_by_chamber_and_time(store):
    for chamber, t in (("a", "2026-11-30T10:00:00Z"), ("a", "2026-11-30T11:00:00Z"), ("b", "2026-11-30T10:30:00Z")):
        store.ingest({"chamber_id": chamber, "time": t, "readings": {"co2": 600}})
    assert store.chambers() == ["a", "b"]
    assert len(store.readings("a")) == 2
    assert list(store.readings(start="2026-11-30T10:30:00Z")["chamber_id"]) == ["b", "a"]
    assert len(store.readings("a", end="2026-11-30T10:00:00Z")) == 1


def test_unknown_limit_variable_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="unknown variables"):
        Store(str(tmp_path / "x.sqlite"), {"bananas": {"low": 1}})


def test_short_token_is_rejected(store):
    with pytest.raises(ValueError, match="16 characters"):
        make_server(store, "short", port=0)


def test_http_round_trip(base):
    assert call(base + "/health", auth=None)[0] == 200
    status, body, _ = call(base + "/api/readings", MSG)
    assert status == 201 and json.loads(body)["stored"] == 3
    status, body, headers = call(base + "/api/readings.csv?chamber=c1")
    assert status == 200 and headers["Content-Type"].startswith("text/csv")
    lines = body.strip().splitlines()
    assert lines[0] == "time,chamber_id,variable,value,unit,sensor_id,qc" and len(lines) == 4
    assert json.loads(call(base + "/api/alerts")[1]) == {"alerts": []}


def test_http_requires_the_token(base):
    for auth in (None, "Bearer wrong-token-000000000", "Basic !!!", "Digest x"):
        status, _, headers = call(base + "/api/readings.csv", auth=auth)
        assert status == 401 and "Basic" in headers["WWW-Authenticate"]
    assert call(base + "/api/readings", MSG, auth=None)[0] == 401
    basic = "Basic " + base64.b64encode(f"operator:{TOKEN}".encode()).decode()
    assert call(base + "/api/readings.csv", auth=basic)[0] == 200


def test_http_rejects_bad_requests(base):
    assert call(base + "/api/readings", raw=b"{not json")[0] == 400
    status, body, _ = call(base + "/api/readings", {"chamber_id": "c", "readings": {"bananas": 1}})
    assert status == 400 and "unknown variables" in body
    assert call(base + "/api/readings", raw=b"x" * (MAX_BODY_BYTES + 1))[0] == 413
    assert call(base + "/nope")[0] == 404
    assert call(base + "/api/readings.csv?start=yesterday")[0] == 400
    assert call(base + "/report?hours=-1")[0] == 400


def test_http_report(base, store):
    assert call(base + "/report")[0] == 404
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    for k in range(6):
        t = (now - dt.timedelta(minutes=10 * k)).strftime("%Y-%m-%dT%H:%M:%SZ")
        store.ingest({"chamber_id": "c1", "time": t, "readings": {"co2": 800 + 200 * k, "air_temperature": 22.0}})
    status, body, headers = call(base + "/report?chamber=c1&hours=2")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    assert "c1: last 2 h" in body and "above the upper limit of 1500" in body
