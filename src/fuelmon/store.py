"""The stored tables: Parquet files on disk, read and merged with DuckDB.

The files live in the `data` branch of this repository. A workflow checks that branch out into the folder
`store`, runs, and commits what changed, so each load is one commit that can be read, compared and undone.
The folder can be changed with FUEL_STORE.

Each table is a folder with one file per month, year or day. A load rewrites only the files whose rows changed,
each one in a single step, so a run that stops halfway leaves whole files behind.

Tables (schema `fuel`):

* bulletin_runs: one row per bulletin and attempt, passed or failed, with the
  validation errors and warnings. Failed bulletins get a row here and nothing else.
* prices_silver: one price per day, prefecture and fuel, empty cells dropped.
  Merged on the key, so loading a day twice keeps one row.
* brent_daily, eurusd_daily: market series, merged on the day.
* refinery_daily: ex refinery price per day, fuel and refinery, in the published
  unit, merged on the key. The source column says backend or mirror.
* forecasts_served: every forecast the API served, one row per origin day, target
  day, prefecture and fuel, with the naive forecast and the model version. Merged
  on the key, so recording a snapshot twice keeps one row.

A merge touches a stored row only when one of its values is different. run_id and the time next to it therefore
say which load the current value came from.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import tempfile
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import duckdb

SCHEMA = "fuel"
PARSER_VERSION = "1"
DEFAULT_ROOT = "store"

MONTH, YEAR, DAY = "%Y-%m", "%Y", "%Y-%m-%d"


class StoreError(RuntimeError):
    """The stored tables are missing or cannot be read."""


@dataclass(frozen=True)
class Table:
    columns: dict[str, str]
    key: tuple[str, ...]  # rows are merged on it. Empty: rows are only added
    values: tuple[str, ...]  # a stored row is replaced only when one of these differs
    part: str  # one file per month, year or day of the first column


TABLES = {
    "bulletin_runs": Table(
        {"day": "DATE", "pdf_sha256": "VARCHAR", "source_url": "VARCHAR", "status": "VARCHAR", "errors": "VARCHAR",
         "warnings": "VARCHAR", "parser_version": "VARCHAR", "run_id": "VARCHAR", "checked_at": "TIMESTAMP"},
        (), (), MONTH),
    "prices_silver": Table(
        {"day": "DATE", "prefecture": "VARCHAR", "fuel": "VARCHAR", "price": "DECIMAL(5,3)", "pdf_sha256": "VARCHAR",
         "run_id": "VARCHAR", "ingested_at": "TIMESTAMP"},
        ("day", "prefecture", "fuel"), ("price", "pdf_sha256"), MONTH),
    "brent_daily": Table(
        {"day": "DATE", "usd_per_barrel": "DECIMAL(8,3)", "run_id": "VARCHAR", "ingested_at": "TIMESTAMP"},
        ("day",), ("usd_per_barrel",), YEAR),
    "eurusd_daily": Table(
        {"day": "DATE", "usd_per_eur": "DECIMAL(8,5)", "run_id": "VARCHAR", "ingested_at": "TIMESTAMP"},
        ("day",), ("usd_per_eur",), YEAR),
    "refinery_daily": Table(
        {"day": "DATE", "fuel": "VARCHAR", "vendor": "VARCHAR", "value": "DECIMAL(9,3)", "unit": "VARCHAR",
         "source": "VARCHAR", "run_id": "VARCHAR", "ingested_at": "TIMESTAMP"},
        ("day", "fuel", "vendor"), ("value", "unit", "source"), YEAR),
    "forecasts_served": Table(
        {"origin": "DATE", "horizon": "INTEGER", "target_day": "DATE", "prefecture": "VARCHAR", "fuel": "VARCHAR",
         "price": "DECIMAL(6,3)", "naive": "DECIMAL(6,3)", "model_version": "VARCHAR", "run_id": "VARCHAR",
         "recorded_at": "TIMESTAMP"},
        ("origin", "target_day", "prefecture", "fuel"), ("horizon", "price", "naive", "model_version"), DAY),
}


def new_run_id() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:8]


def store_root() -> Path:
    return Path(os.environ.get("FUEL_STORE") or DEFAULT_ROOT)


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat(sep=" ", timespec="microseconds")


class Database:
    """The tables of a store folder, loaded into memory. `sql` reads them, only Store writes them back."""

    def __init__(self, root: Path):
        self.root = root
        # One thread, so the same rows always give the same file and an unchanged file is not a change in git.
        self.con = duckdb.connect(config={"threads": 1})
        self.con.execute(f"CREATE SCHEMA {SCHEMA}")
        for name, t in TABLES.items():
            self.con.execute(f"CREATE TABLE {SCHEMA}.{name} ({', '.join(f'{c} {kind}' for c, kind in t.columns.items())})")
            files = sorted(str(p) for p in (root / name).glob("*.parquet"))
            if files:
                self.con.execute(f"INSERT INTO {SCHEMA}.{name} BY NAME SELECT * FROM read_parquet($files)", {"files": files})

    @classmethod
    def open(cls, root: Path | None = None) -> Database:
        """The store folder must exist. An empty one is a new store, a missing one is a workflow without the data."""
        root = root or store_root()
        if not root.is_dir():
            raise StoreError(f"no store folder at {root}. Check out the `data` branch there, or set FUEL_STORE")
        try:
            return cls(root)
        except duckdb.Error as exc:
            raise StoreError(f"a table in {root} cannot be read: {exc}") from exc

    def sql(self, statement: str, parameters: dict | None = None) -> list[tuple]:
        return self.con.execute(statement, parameters or {}).fetchall()


class Store:
    def __init__(self, db: Database, run_id: str | None = None):
        self.db = db
        self.run_id = run_id or new_run_id()

    def _write(self, name: str, rows: Iterable[list]) -> None:
        """Merge rows, given in the order of the table's columns, and rewrite the files they changed."""
        t = TABLES[name]
        cols = list(t.columns)
        with tempfile.TemporaryDirectory() as tmp:
            # Through a CSV file: DuckDB reads one much faster than it inserts row by row.
            path = Path(tmp) / "rows.csv"
            with path.open("w", encoding="utf-8", newline="") as f:
                w = csv.writer(f, quoting=csv.QUOTE_ALL, lineterminator="\n")
                w.writerow(cols)
                w.writerows(["" if v is None else v for v in row] for row in rows)
            self.db.con.execute(
                "CREATE OR REPLACE TEMP TABLE staged AS SELECT * FROM read_csv($path, header = true, columns = $columns, "
                "quote = '\"', escape = '\"', nullstr = '', allow_quoted_nulls = true, parallel = false)",
                {"path": str(path), "columns": t.columns})
        if t.key:
            twice = self.db.sql(f"SELECT {', '.join(t.key)} FROM staged GROUP BY ALL HAVING count(*) > 1 LIMIT 1")
            if twice:  # DuckDB would keep one of the two without a word
                raise StoreError(f"{name}: two rows for {' '.join(str(v) for v in twice[0])} in one load")
        self.db.con.execute("BEGIN")
        try:
            if t.key:
                self.db.con.execute(f"""
                    MERGE INTO {SCHEMA}.{name} t USING staged s ON {' AND '.join(f't.{c} = s.{c}' for c in t.key)}
                    WHEN MATCHED AND ({' OR '.join(f't.{c} IS DISTINCT FROM s.{c}' for c in t.values)})
                        THEN UPDATE SET {', '.join(f'{c} = s.{c}' for c in cols if c not in t.key)}
                    WHEN NOT MATCHED THEN INSERT ({', '.join(cols)}) VALUES ({', '.join(f's.{c}' for c in cols)})""")
            else:
                self.db.con.execute(f"INSERT INTO {SCHEMA}.{name} SELECT * FROM staged")
            self.db.con.execute("COMMIT")
        except duckdb.Error:
            self.db.con.execute("ROLLBACK")
            raise
        part = f"strftime({cols[0]}, '{t.part}')"
        changed = self.db.sql(f"SELECT DISTINCT {part} FROM {SCHEMA}.{name} WHERE run_id = $run ORDER BY 1", {"run": self.run_id})
        for (p,) in changed:
            self._save(name, part, p)

    def _save(self, name: str, part: str, value: str) -> None:
        folder = self.db.root / name
        folder.mkdir(parents=True, exist_ok=True)
        target, tmp = folder / f"{value}.parquet", folder / f"{value}.tmp"
        self.db.con.execute(f"COPY (SELECT * FROM {SCHEMA}.{name} WHERE {part} = '{value}' ORDER BY ALL) "
                            f"TO '{str(tmp).replace(chr(39), chr(39) * 2)}' (FORMAT parquet, COMPRESSION zstd)")
        os.replace(tmp, target)

    def write_runs(self, runs: list[dict]) -> None:
        """runs: dicts with day, pdf_sha256, source_url, status, errors, warnings."""
        if not runs:
            return
        now = _now()
        self._write("bulletin_runs", [
            [r["day"], r["pdf_sha256"], r["source_url"], r["status"], json.dumps(r["errors"], ensure_ascii=False),
             json.dumps(r["warnings"], ensure_ascii=False), PARSER_VERSION, self.run_id, now] for r in runs])

    def write_prices(self, records: list[dict]) -> int:
        """records: dicts with day, prefecture, fuel, price, pdf_sha256. Returns the number of prices."""
        now = _now()
        rows = [[r["day"], r["prefecture"], r["fuel"], r["price"], r["pdf_sha256"], self.run_id, now]
                for r in records if r["price"] is not None]
        if rows:
            self._write("prices_silver", rows)
        return len(rows)

    def write_series(self, table: str, points: list[tuple[dt.date, Decimal]]) -> None:
        if table not in ("brent_daily", "eurusd_daily"):
            raise ValueError(table)
        if points:
            now = _now()
            self._write(table, [[d, v, self.run_id, now] for d, v in points])

    def write_refinery(self, points: list, source: str) -> int:
        """points: refinery.Point. Merged on day, fuel and vendor. Returns the number of points."""
        if source not in ("backend", "mirror"):
            raise ValueError(source)
        if points:
            now = _now()
            self._write("refinery_daily", [[p.day, p.fuel, p.vendor, p.value, p.unit, source, self.run_id, now] for p in points])
        return len(points)

    def write_forecasts(self, rows: list[list]) -> int:
        """rows: [origin, horizon, target_day, prefecture, fuel, price, naive, model_version]. Returns their number."""
        if rows:
            now = _now()
            self._write("forecasts_served", [[*r, self.run_id, now] for r in rows])
        return len(rows)

    def last_ok_day(self) -> dt.date | None:
        return self.db.sql(f"SELECT max(day) FROM {SCHEMA}.bulletin_runs WHERE status IN ('ok', 'ok_llm')")[0][0]

    def last_refinery_day(self) -> dt.date | None:
        return self.db.sql(f"SELECT max(day) FROM {SCHEMA}.refinery_daily")[0][0]

    def prices_before(self, day: dt.date) -> tuple[dt.date | None, dict[str, dict[str, Decimal]]]:
        """The latest stored day before `day` and its prices, for the day over day check."""
        rows = self.db.sql(
            f"""SELECT day, prefecture, fuel, price FROM {SCHEMA}.prices_silver
                WHERE day = (SELECT max(day) FROM {SCHEMA}.prices_silver WHERE day < $day)""", {"day": day})
        out: dict[str, dict[str, Decimal]] = {}
        for _, prefecture, fuel, price in rows:
            out.setdefault(prefecture, {})[fuel] = price
        return (rows[0][0] if rows else None), out
