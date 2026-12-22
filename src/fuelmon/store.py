"""Delta tables in Databricks and how rows get into them.

Rows are written as a CSV file into a Unity Catalog volume, then loaded with
one SQL statement that reads the file. One upload and one statement per batch
is much faster than many INSERT statements, and the file stays in the volume as
a record of what was loaded.

Tables (catalog `workspace`, schema `fuel`):

* bulletin_runs: one row per bulletin and attempt, passed or failed, with the
  validation errors and warnings. Failed bulletins get a row here and nothing else.
* bulletin_bronze: every parsed cell of every bulletin that passed, as read,
  including empty cells. Appended on each load.
* prices_silver: one price per day, prefecture and fuel, empty cells dropped.
  Merged on the key, so loading a day twice keeps one row.
* brent_daily, eurusd_daily: market series, merged on the day.
* refinery_daily: ex refinery price per day, fuel and refinery, in the published
  unit, merged on the key. The source column says backend or mirror.
* forecasts_served: every forecast the API served, one row per origin day, target
  day, prefecture and fuel, with the naive forecast and the model version. Merged
  on the key, so recording a snapshot twice keeps one row.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import uuid
from decimal import Decimal
from typing import Iterable

from fuelmon.databricks import Client

SCHEMA = "workspace.fuel"
VOLUME = "/Volumes/workspace/fuel/landing"
PARSER_VERSION = "1"

DDL = [
    f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}",
    f"CREATE VOLUME IF NOT EXISTS {SCHEMA}.landing",
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.bulletin_runs (
        day DATE, pdf_sha256 STRING, source_url STRING, status STRING,
        errors STRING, warnings STRING, parser_version STRING, run_id STRING, checked_at TIMESTAMP)""",
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.bulletin_bronze (
        day DATE, prefecture STRING, fuel STRING, price DECIMAL(5,3),
        pdf_sha256 STRING, source_url STRING, run_id STRING, ingested_at TIMESTAMP)""",
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.prices_silver (
        day DATE, prefecture STRING, fuel STRING, price DECIMAL(5,3),
        pdf_sha256 STRING, run_id STRING, ingested_at TIMESTAMP)""",
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.brent_daily (
        day DATE, usd_per_barrel DECIMAL(8,3), run_id STRING, ingested_at TIMESTAMP)""",
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.eurusd_daily (
        day DATE, usd_per_eur DECIMAL(8,5), run_id STRING, ingested_at TIMESTAMP)""",
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.refinery_daily (
        day DATE, fuel STRING, vendor STRING, value DECIMAL(9,3), unit STRING,
        source STRING, run_id STRING, ingested_at TIMESTAMP)""",
    f"""CREATE TABLE IF NOT EXISTS {SCHEMA}.forecasts_served (
        origin DATE, horizon INT, target_day DATE, prefecture STRING, fuel STRING,
        price DECIMAL(6,3), naive DECIMAL(6,3), model_version STRING, run_id STRING, recorded_at TIMESTAMP)""",
]

_CSV_OPTIONS = "format => 'csv', header => true, escape => '\"', multiLine => true"


def new_run_id() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8]


def to_csv(header: list[str], rows: Iterable[list]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, quoting=csv.QUOTE_ALL, lineterminator="\n")
    w.writerow(header)
    for row in rows:
        w.writerow(["" if v is None else v.isoformat() if isinstance(v, (dt.date, dt.datetime)) else v for v in row])
    return buf.getvalue().encode("utf-8")


def _read(path: str, schema: str) -> str:
    # The path is built from our own run id, never from data.
    return f"read_files('{path}', {_CSV_OPTIONS}, schema => '{schema}')"


class Store:
    def __init__(self, client: Client, run_id: str | None = None):
        self.client = client
        self.run_id = run_id or new_run_id()
        self._batch = 0

    def ensure_tables(self) -> None:
        for statement in DDL:
            self.client.sql(statement)

    def _upload(self, kind: str, header: list[str], rows: list[list]) -> str:
        self._batch += 1
        path = f"{VOLUME}/{kind}/{self.run_id}-{self._batch:04d}.csv"
        self.client.put_file(path, to_csv(header, rows))
        return path

    def write_runs(self, runs: list[dict]) -> None:
        """runs: dicts with day, pdf_sha256, source_url, status, errors, warnings."""
        if not runs:
            return
        now = dt.datetime.now(dt.timezone.utc)
        rows = [[r["day"], r["pdf_sha256"], r["source_url"], r["status"], json.dumps(r["errors"], ensure_ascii=False),
                 json.dumps(r["warnings"], ensure_ascii=False), PARSER_VERSION, self.run_id, now] for r in runs]
        header = ["day", "pdf_sha256", "source_url", "status", "errors", "warnings", "parser_version", "run_id", "checked_at"]
        path = self._upload("runs", header, rows)
        schema = ("day DATE, pdf_sha256 STRING, source_url STRING, status STRING, errors STRING, warnings STRING, "
                  "parser_version STRING, run_id STRING, checked_at TIMESTAMP")
        self.client.sql(f"INSERT INTO {SCHEMA}.bulletin_runs SELECT * FROM {_read(path, schema)}")

    def write_prices(self, records: list[dict]) -> int:
        """records: dicts with day, prefecture, fuel, price, pdf_sha256, source_url. Returns rows merged."""
        if not records:
            return 0
        now = dt.datetime.now(dt.timezone.utc)
        rows = [[r["day"], r["prefecture"], r["fuel"], None if r["price"] is None else str(r["price"]),
                 r["pdf_sha256"], r["source_url"], self.run_id, now] for r in records]
        header = ["day", "prefecture", "fuel", "price", "pdf_sha256", "source_url", "run_id", "ingested_at"]
        path = self._upload("bulletins", header, rows)
        schema = ("day DATE, prefecture STRING, fuel STRING, price DECIMAL(5,3), pdf_sha256 STRING, "
                  "source_url STRING, run_id STRING, ingested_at TIMESTAMP")
        self.client.sql(f"INSERT INTO {SCHEMA}.bulletin_bronze SELECT * FROM {_read(path, schema)}")
        self.client.sql(f"""
            MERGE INTO {SCHEMA}.prices_silver t
            USING (SELECT day, prefecture, fuel, price, pdf_sha256, run_id, ingested_at
                   FROM {_read(path, schema)} WHERE price IS NOT NULL) s
            ON t.day = s.day AND t.prefecture = s.prefecture AND t.fuel = s.fuel
            WHEN MATCHED THEN UPDATE SET *
            WHEN NOT MATCHED THEN INSERT *""")
        return sum(1 for r in records if r["price"] is not None)

    def write_series(self, table: str, column: str, kind: str, points: list[tuple[dt.date, Decimal]]) -> None:
        if table not in ("brent_daily", "eurusd_daily"):
            raise ValueError(table)
        if not points:
            return
        now = dt.datetime.now(dt.timezone.utc)
        path = self._upload(kind, ["day", column, "run_id", "ingested_at"],
                            [[d, str(v), self.run_id, now] for d, v in points])
        decimal_type = "DECIMAL(8,3)" if table == "brent_daily" else "DECIMAL(8,5)"
        schema = f"day DATE, {column} {decimal_type}, run_id STRING, ingested_at TIMESTAMP"
        self.client.sql(f"""
            MERGE INTO {SCHEMA}.{table} t USING (SELECT * FROM {_read(path, schema)}) s
            ON t.day = s.day
            WHEN MATCHED THEN UPDATE SET *
            WHEN NOT MATCHED THEN INSERT *""")

    def write_refinery(self, points: list, source: str) -> int:
        """points: refinery.Point. Merged on day, fuel and vendor. Returns rows written."""
        if source not in ("backend", "mirror"):
            raise ValueError(source)
        if not points:
            return 0
        now = dt.datetime.now(dt.timezone.utc)
        header = ["day", "fuel", "vendor", "value", "unit", "source", "run_id", "ingested_at"]
        path = self._upload("refinery", header,
                            [[p.day, p.fuel, p.vendor, str(p.value), p.unit, source, self.run_id, now] for p in points])
        schema = ("day DATE, fuel STRING, vendor STRING, value DECIMAL(9,3), unit STRING, "
                  "source STRING, run_id STRING, ingested_at TIMESTAMP")
        self.client.sql(f"""
            MERGE INTO {SCHEMA}.refinery_daily t USING (SELECT * FROM {_read(path, schema)}) s
            ON t.day = s.day AND t.fuel = s.fuel AND t.vendor = s.vendor
            WHEN MATCHED THEN UPDATE SET *
            WHEN NOT MATCHED THEN INSERT *""")
        return len(points)

    def write_forecasts(self, rows: list[list]) -> int:
        """rows: [origin, horizon, target_day, prefecture, fuel, price, naive, model_version]. Returns rows written."""
        if not rows:
            return 0
        now = dt.datetime.now(dt.timezone.utc)
        header = ["origin", "horizon", "target_day", "prefecture", "fuel", "price", "naive", "model_version",
                  "run_id", "recorded_at"]
        path = self._upload("forecasts", header, [[*r, self.run_id, now] for r in rows])
        schema = ("origin DATE, horizon INT, target_day DATE, prefecture STRING, fuel STRING, price DECIMAL(6,3), "
                  "naive DECIMAL(6,3), model_version STRING, run_id STRING, recorded_at TIMESTAMP")
        self.client.sql(f"""
            MERGE INTO {SCHEMA}.forecasts_served t USING (SELECT * FROM {_read(path, schema)}) s
            ON t.origin = s.origin AND t.target_day = s.target_day AND t.prefecture = s.prefecture AND t.fuel = s.fuel
            WHEN MATCHED THEN UPDATE SET *
            WHEN NOT MATCHED THEN INSERT *""")
        return len(rows)

    def last_ok_day(self) -> dt.date | None:
        rows = self.client.sql(f"SELECT max(day) FROM {SCHEMA}.bulletin_runs WHERE status IN ('ok', 'ok_llm')")
        return dt.date.fromisoformat(rows[0][0]) if rows and rows[0][0] else None

    def last_refinery_day(self) -> dt.date | None:
        rows = self.client.sql(f"SELECT max(day) FROM {SCHEMA}.refinery_daily")
        return dt.date.fromisoformat(rows[0][0]) if rows and rows[0][0] else None

    def prices_before(self, day: dt.date) -> tuple[dt.date | None, dict[str, dict[str, Decimal]]]:
        """The latest stored day before `day` and its prices, for the day over day check."""
        rows = self.client.sql(
            f"""SELECT day, prefecture, fuel, price FROM {SCHEMA}.prices_silver
                WHERE day = (SELECT max(day) FROM {SCHEMA}.prices_silver WHERE day < :d)""",
            [{"name": "d", "value": day.isoformat(), "type": "DATE"}],
        )
        out: dict[str, dict[str, Decimal]] = {}
        last = None
        for d, prefecture, fuel, price in rows:
            last = dt.date.fromisoformat(d)
            out.setdefault(prefecture, {})[fuel] = Decimal(price)
        return last, out
