import datetime as dt
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fuelmon import api, backtest, features, model, monitor, snapshot
from test_forecast import ORIGIN, SERIES, synthetic

FIXTURE = Path(__file__).parent / "fixtures" / "snapshot.json"
NOW = dt.datetime(2023, 3, 1, tzinfo=dt.timezone.utc)


@pytest.fixture(scope="module")
def snap():
    prices, market = synthetic()
    prices = prices.loc[:ORIGIN]
    c = features.Causal(prices, market)
    fitted = model.fit(backtest.training_rows(c, prices, ORIGIN))
    return snapshot.build(prices, market, fitted, {"name": "test", "alias": "champion", "version": "7"}, now=NOW)


@pytest.fixture()
def client(snap, tmp_path):
    p = tmp_path / "snap.json"
    p.write_text(json.dumps(snap), encoding="utf-8")
    return TestClient(api.create_app(api.Store(str(p), None)))


def test_snapshot_has_history_and_seven_horizons(snap):
    pref, fuel = SERIES[0]
    s = snap["series"][pref][fuel]
    assert [f["horizon"] for f in s["forecast"]] == list(range(1, 8))
    assert s["history"][-1][0] == ORIGIN.date().isoformat() and len(s["history"]) <= snapshot.HISTORY_DAYS
    assert s["forecast"][0]["day"] == (ORIGIN + dt.timedelta(days=1)).date().isoformat()
    assert snap["data_last_day"] == ORIGIN.date().isoformat()
    api.check(snap)


def test_health_reports_model_and_data_age(client):
    h = client.get("/health").json()
    assert h["status"] == "stale" and h["model"]["version"] == "7" and h["data_last_day"] == ORIGIN.date().isoformat()
    assert h["data_age_days"] == (dt.datetime.now(dt.timezone.utc).date() - ORIGIN.date()).days


@pytest.mark.parametrize(("age", "status"), [(1, "ok"), (monitor.STALE_DAYS, "ok"), (monitor.STALE_DAYS + 1, "stale")])
def test_health_says_when_the_data_is_old(snap, tmp_path, age, status):
    last = dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=age)
    p = tmp_path / "snap.json"
    p.write_text(json.dumps({**snap, "data_last_day": last.isoformat()}), encoding="utf-8")
    r = TestClient(api.create_app(api.Store(str(p), None))).get("/health")
    assert r.status_code == 200 and r.json()["status"] == status and r.json()["data_age_days"] == age


def test_the_api_and_the_monitor_call_the_same_data_stale():
    assert api.STALE_DAYS == monitor.STALE_DAYS


def test_forecast_and_history(client):
    pref, fuel = SERIES[0]
    r = client.get("/forecast", params={"prefecture": pref.lower(), "fuel": fuel.upper(), "horizon": 3})
    assert r.status_code == 200
    body = r.json()
    assert [f["horizon"] for f in body["forecast"]] == [3] and body["model_version"] == "7"
    assert 0.5 < body["forecast"][0]["price"] < 3
    hist = client.get("/history", params={"prefecture": pref, "fuel": fuel, "days": 10}).json()
    assert len(hist["prices"]) == 10
    assert set(client.get("/prefectures").json()) == {p for p, _ in SERIES}


def test_bad_requests(client):
    pref, fuel = SERIES[0]
    assert client.get("/forecast", params={"prefecture": "ATLANTIS", "fuel": fuel}).status_code == 404
    assert client.get("/forecast", params={"prefecture": pref, "fuel": "kerosene"}).status_code == 404
    assert client.get("/forecast", params={"prefecture": pref, "fuel": fuel, "horizon": 8}).status_code == 422
    assert client.get("/history", params={"prefecture": pref, "fuel": fuel, "days": 0}).status_code == 422


def test_no_snapshot_means_503_not_a_crash(tmp_path):
    c = TestClient(api.create_app(api.Store(str(tmp_path / "missing.json"), None)))
    h = c.get("/health")
    assert h.status_code == 503 and "FileNotFoundError" in h.json()["error"]
    assert c.get("/prefectures").status_code == 503


def test_a_bad_snapshot_never_replaces_a_good_one(snap, tmp_path, monkeypatch):
    p = tmp_path / "snap.json"
    p.write_text(json.dumps(snap), encoding="utf-8")
    store = api.Store(str(p), None)
    assert store.get() is not None
    p.write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
    monkeypatch.setattr(api, "REFRESH_SECONDS", -1)
    assert store.get()["data_last_day"] == snap["data_last_day"]
    assert "schema" in store.last_error


def test_the_committed_fixture_is_a_valid_snapshot():
    # The release workflow runs the image against this file.
    api.check(json.loads(FIXTURE.read_text(encoding="utf-8")))
