"""Brent (FRED series DCOILBRENTEU) and EUR/USD (ECB reference rate).

Both are small, so the whole history from 2017 is reloaded each day and merged
on the day. Days with no value (holidays) are dropped, not filled.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
from decimal import Decimal, InvalidOperation

from fuelmon.reachability import ECB_EURUSD, FRED_BRENT, fetch

START = dt.date(2017, 1, 1)
BRENT_RANGE = (Decimal("5"), Decimal("300"))  # USD per barrel
EURUSD_RANGE = (Decimal("0.5"), Decimal("2.0"))  # USD per EUR

ECB_HISTORY = ECB_EURUSD.replace("lastNObservations=5", f"startPeriod={START.isoformat()}&detail=dataonly")


class MarketDataError(ValueError):
    pass


def parse_fred(body: bytes, start: dt.date = START) -> list[tuple[dt.date, Decimal]]:
    rows = list(csv.reader(io.StringIO(body.decode("utf-8"))))
    if not rows or rows[0][:2] != ["observation_date", "DCOILBRENTEU"]:
        raise MarketDataError(f"unexpected FRED header {rows[0] if rows else None}")
    return _clean(((r[0], r[1]) for r in rows[1:] if len(r) >= 2), start, BRENT_RANGE, "Brent")


def parse_ecb(body: bytes, start: dt.date = START) -> list[tuple[dt.date, Decimal]]:
    reader = csv.DictReader(io.StringIO(body.decode("utf-8")))
    if not reader.fieldnames or not {"TIME_PERIOD", "OBS_VALUE"} <= set(reader.fieldnames):
        raise MarketDataError(f"unexpected ECB header {reader.fieldnames}")
    return _clean(((r["TIME_PERIOD"], r["OBS_VALUE"]) for r in reader), start, EURUSD_RANGE, "EUR/USD")


def _clean(pairs, start, value_range, name) -> list[tuple[dt.date, Decimal]]:
    out: dict[dt.date, Decimal] = {}
    lo, hi = value_range
    for day_text, value_text in pairs:
        day = dt.date.fromisoformat(day_text)
        if day < start:
            continue
        try:
            value = Decimal(value_text)
        except InvalidOperation:
            continue  # FRED writes "." or an empty cell on holidays
        if not lo <= value <= hi:
            raise MarketDataError(f"{name} {value} on {day} outside {lo} to {hi}")
        out[day] = value
    if not out:
        raise MarketDataError(f"no {name} values since {start}")
    return sorted(out.items())


def brent(fetcher=fetch) -> list[tuple[dt.date, Decimal]]:
    return parse_fred(fetcher(FRED_BRENT))


def eurusd(fetcher=fetch) -> list[tuple[dt.date, Decimal]]:
    return parse_ecb(fetcher(ECB_HISTORY))
