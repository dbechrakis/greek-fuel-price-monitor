"""Agreement between this parser and the iMEdD prefecture dataset.

The rule was fixed in VALIDATION.md (entry 2) before the first run:
a cell is a prefecture, fuel and day that both sources report, and two cells
agree when the prices are equal to the third decimal.

Run on a sample of days, parsing the PDFs here:
    python -m fuelmon.agreement --imedd master_pref_upd.csv --every 10
Run on every day, against the prices stored in Databricks (VALIDATION.md entry 9):
    python -m fuelmon.agreement --imedd master_pref_upd.csv --stored --out results/imedd_agreement_full.json
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

from fuelmon import download, prefectures
from fuelmon.databricks import Client
from fuelmon.parse_bulletin import AUTOGAS, DIESEL, HEATING, SUPER, U95, U100, ParseError, parse
from fuelmon.store import SCHEMA
from fuelmon.validate import validate

IMEDD_FIRST_DAY = dt.date(2022, 7, 11)
IMEDD_COLUMNS = {
    "Αμόλυβδη 95": U95,
    "Αμόλυβδη 100": U100,
    "Diesel Κίνησης": DIESEL,
    "Autogas": AUTOGAS,
    "Diesel Θέρμανσης": HEATING,
    "Super": SUPER,
}

Cell = tuple[dt.date, str, str]  # day, prefecture, fuel


def read_imedd(path: Path) -> tuple[dict[Cell, Decimal], Counter]:
    """iMEdD prices keyed by cell. Rows whose name is not a known prefecture are counted, not used."""
    prices: dict[Cell, Decimal] = {}
    bad_names: Counter = Counter()
    with open(path, encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            printed = row["prefecture"].removeprefix("ΝΟΜΟΣ ").strip()
            name = prefectures.canonical(printed)
            if name is None:
                bad_names[row["prefecture"]] += 1
                continue
            day = dt.date.fromisoformat(row["date"])
            for column, fuel in IMEDD_COLUMNS.items():
                value = (row.get(column) or "").strip()
                if value and value != "-":
                    prices[(day, name, fuel)] = Decimal(value).quantize(Decimal("0.001"))
    return prices, bad_names


def sample_days(first: dt.date, last: dt.date, every: int) -> list[dt.date]:
    span = (last - first).days
    return [first + dt.timedelta(days=i) for i in range(0, span + 1, every)]


def compare(ours: dict[Cell, Decimal], theirs: dict[Cell, Decimal], days: set[dt.date]) -> dict:
    ours = {c: v for c, v in ours.items() if c[0] in days}
    theirs = {c: v for c, v in theirs.items() if c[0] in days}
    both = ours.keys() & theirs.keys()
    differ = sorted(c for c in both if ours[c] != theirs[c])
    by_fuel = Counter(c[2] for c in both)
    differ_by_fuel = Counter(c[2] for c in differ)
    return {
        "cells_compared": len(both),
        "cells_equal": len(both) - len(differ),
        "agreement_rate": round((len(both) - len(differ)) / len(both), 6) if both else None,
        "by_fuel": {
            f: {"compared": by_fuel[f], "differ": differ_by_fuel[f]} for f in sorted(by_fuel)
        },
        "days_with_a_difference": dict(sorted(Counter(c[0].isoformat() for c in differ).items())),
        "only_ours": len(ours.keys() - theirs.keys()),
        "only_imedd": len(theirs.keys() - ours.keys()),
        "only_ours_by_fuel": dict(sorted(Counter(c[2] for c in ours.keys() - theirs.keys()).items())),
        "only_imedd_by_fuel": dict(sorted(Counter(c[2] for c in theirs.keys() - ours.keys()).items())),
        "disagreements": [
            {"day": c[0].isoformat(), "prefecture": c[1], "fuel": c[2], "ours": str(ours[c]), "imedd": str(theirs[c])}
            for c in differ
        ],
    }


def stored_prices(client: Client, first: dt.date, last: dt.date) -> dict[Cell, Decimal]:
    """Prices in prices_silver from first to last. One year per statement, to stay under the inline limit."""
    rows: list[list] = []
    for year in range(first.year, last.year + 1):
        rows += client.sql(
            f"SELECT day, prefecture, fuel, price FROM {SCHEMA}.prices_silver"
            " WHERE year(day) = :y AND day BETWEEN :first AND :last AND price IS NOT NULL",
            [{"name": "y", "value": str(year), "type": "INT"},
             {"name": "first", "value": first.isoformat(), "type": "DATE"},
             {"name": "last", "value": last.isoformat(), "type": "DATE"}],
        )
    return {(dt.date.fromisoformat(str(d)[:10]), p, f): Decimal(str(v)).quantize(Decimal("0.001")) for d, p, f, v in rows}


def full_run(ours: dict[Cell, Decimal], theirs: dict[Cell, Decimal], last: dt.date) -> dict:
    """Every day from the first iMEdD day to last. Days that only one source has are listed, not compared."""
    ours_days = {c[0] for c in ours if IMEDD_FIRST_DAY <= c[0] <= last}
    theirs_days = {c[0] for c in theirs if IMEDD_FIRST_DAY <= c[0] <= last}
    both = ours_days & theirs_days
    return {
        "days_in_both": len(both),
        "days_only_stored": sorted(d.isoformat() for d in ours_days - theirs_days),
        "days_only_imedd": sorted(d.isoformat() for d in theirs_days - ours_days),
        **compare(ours, theirs, both),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--imedd", type=Path, required=True)
    ap.add_argument("--every", type=int, default=10)
    ap.add_argument("--last", type=dt.date.fromisoformat, default=dt.date(2026, 12, 8))
    ap.add_argument("--cache", type=Path, default=Path("data/raw/bulletins"))
    ap.add_argument("--out", type=Path, default=Path("results/imedd_agreement.json"))
    ap.add_argument("--stored", action="store_true", help="compare the prices stored in Databricks on every day")
    args = ap.parse_args(argv)

    theirs, bad_names = read_imedd(args.imedd)
    if args.stored:
        ours = stored_prices(Client.from_env(), IMEDD_FIRST_DAY, args.last)
        result = {
            "rule": "VALIDATION.md entries 2 and 9",
            "source": f"{SCHEMA}.prices_silver",
            "imedd_sha256": hashlib.sha256(args.imedd.read_bytes()).hexdigest(),
            "first": IMEDD_FIRST_DAY.isoformat(),
            "last": args.last.isoformat(),
            "imedd_rows_with_unknown_name": sum(bad_names.values()),
            **full_run(ours, theirs, args.last),
        }
        return _write(result, args.out)
    available = download.bulletins_by_day()
    wanted = sample_days(IMEDD_FIRST_DAY, args.last, args.every)

    ours: dict[Cell, Decimal] = {}
    parsed, no_bulletin, failed, invalid = [], [], {}, {}
    for day in wanted:
        if day not in available:
            no_bulletin.append(day.isoformat())
            continue
        try:
            b = parse(download.cached(available[day], args.cache), day)
        except (ParseError, ValueError) as exc:
            failed[day.isoformat()] = str(exc)
            continue
        report = validate(b)
        if not report.ok:
            invalid[day.isoformat()] = report.errors
        parsed.append(day)
        for rec in b.records():
            if rec["price"] is not None:
                ours[(day, rec["prefecture"], rec["fuel"])] = rec["price"]

    result = {
        "rule": "VALIDATION.md entry 2",
        "sample": {"first": IMEDD_FIRST_DAY.isoformat(), "last": args.last.isoformat(), "every_n_days": args.every},
        "days_in_sample": len(wanted),
        "days_parsed": len(parsed),
        "days_without_bulletin": no_bulletin,
        "days_parse_failed": failed,
        "days_failing_validation": invalid,
        "imedd_rows_with_unknown_name": sum(bad_names.values()),
        **compare(ours, theirs, set(parsed)),
    }
    return _write(result, args.out)


def _write(result: dict, out: Path) -> int:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "disagreements"}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
