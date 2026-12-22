"""The forecast API. It serves the daily snapshot built by fuelmon.snapshot and holds no other state.

    SNAPSHOT_URL=https://.../snapshot.json uvicorn fuelmon.api:app      # the release asset, refreshed hourly
    SNAPSHOT_PATH=tests/fixtures/snapshot.json uvicorn fuelmon.api:app  # a local file, for tests and the image check

GET /health                                   model version, last data day and its age, "stale" after 3 days
GET /prefectures                              prefectures and their fuels
GET /forecast?prefecture=&fuel=&horizon=      1 to 7 day forecast, with the naive forecast beside it
GET /history?prefecture=&fuel=&days=          recent prices
"""

from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
import urllib.request
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse

DEFAULT_URL = "https://github.com/dbechrakis/greek-fuel-price-monitor/releases/download/snapshot/snapshot.json"
REFRESH_SECONDS = 3600
SCHEMA_VERSION = 1
STALE_DAYS = 3  # the same limit as fuelmon.monitor, which is not in the API image. A test keeps them equal.


class SnapshotError(ValueError):
    pass


def check(snap: Any) -> dict:
    """Reject a snapshot that is not the shape the endpoints expect, so a bad file never replaces a good one."""
    if not isinstance(snap, dict) or snap.get("schema_version") != SCHEMA_VERSION:
        raise SnapshotError("unknown snapshot schema")
    for key in ("generated_at", "data_last_day", "model", "series"):
        if key not in snap:
            raise SnapshotError(f"snapshot has no {key}")
    dt.date.fromisoformat(snap["data_last_day"])
    if not isinstance(snap["series"], dict) or not snap["series"]:
        raise SnapshotError("snapshot has no series")
    return snap


class Store:
    def __init__(self, path: str | None, url: str | None):
        self.path, self.url = path, url
        self.snap: dict | None = None
        self.loaded_at = 0.0
        self.last_error: str | None = None
        self.lock = threading.Lock()

    def _read(self) -> dict:
        if self.path:
            with open(self.path, encoding="utf-8") as f:
                return check(json.load(f))
        req = urllib.request.Request(self.url, headers={"User-Agent": "greek-fuel-price-monitor-api/1"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            return check(json.loads(resp.read()))

    def get(self) -> dict | None:
        if self.snap is None or time.monotonic() - self.loaded_at > REFRESH_SECONDS:
            with self.lock:
                if self.snap is None or time.monotonic() - self.loaded_at > REFRESH_SECONDS:
                    try:
                        self.snap, self.last_error = self._read(), None
                    except Exception as exc:  # keep serving the last good snapshot
                        self.last_error = f"{type(exc).__name__}: {exc}"[:300]
                    self.loaded_at = time.monotonic()
        return self.snap


def create_app(store: Store | None = None) -> FastAPI:
    store = store or Store(os.environ.get("SNAPSHOT_PATH"), os.environ.get("SNAPSHOT_URL", DEFAULT_URL))
    app = FastAPI(title="Greek fuel price monitor", version="1")

    def snapshot() -> dict:
        snap = store.get()
        if snap is None:
            raise HTTPException(503, "no snapshot loaded yet")
        return snap

    def series(prefecture: str, fuel: str) -> dict:
        snap = snapshot()
        by_fuel = snap["series"].get(prefecture.strip().upper())
        if by_fuel is None:
            raise HTTPException(404, f"unknown prefecture {prefecture!r}, see /prefectures")
        s = by_fuel.get(fuel.strip().lower())
        if s is None:
            raise HTTPException(404, f"no {fuel!r} prices for {prefecture!r}, see /prefectures")
        return s

    @app.get("/health")
    def health():
        snap = store.get()
        if snap is None:
            return JSONResponse({"status": "no snapshot", "error": store.last_error}, status_code=503)
        last = dt.date.fromisoformat(snap["data_last_day"])
        age = (dt.datetime.now(dt.timezone.utc).date() - last).days
        # Still 200 when stale: the service works and a restart would not bring newer data.
        return {
            "status": "stale" if age > STALE_DAYS else "ok", "model": snap["model"], "data_last_day": snap["data_last_day"],
            "data_age_days": age,
            "snapshot_generated_at": snap["generated_at"], "refresh_error": store.last_error,
        }

    @app.get("/prefectures")
    def prefectures():
        return {p: sorted(f) for p, f in sorted(snapshot()["series"].items())}

    @app.get("/forecast")
    def forecast(prefecture: str, fuel: str, horizon: int | None = Query(None, ge=1, le=7)):
        s = series(prefecture, fuel)
        rows = [r for r in s["forecast"] if horizon is None or r["horizon"] == horizon]
        if not rows:
            raise HTTPException(404, "no forecast for this series: its last price is too old")
        snap = snapshot()
        return {"prefecture": prefecture.strip().upper(), "fuel": fuel.strip().lower(), "unit": "EUR per litre",
                "data_last_day": snap["data_last_day"], "model_version": snap["model"].get("version"),
                "forecast": rows}

    @app.get("/history")
    def history(prefecture: str, fuel: str, days: int = Query(30, ge=1, le=90)):
        s = series(prefecture, fuel)
        return {"prefecture": prefecture.strip().upper(), "fuel": fuel.strip().lower(), "unit": "EUR per litre",
                "prices": [{"day": d, "price": p} for d, p in s["history"][-days:]]}

    return app


app = create_app()
