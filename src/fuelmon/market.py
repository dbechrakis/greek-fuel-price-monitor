"""Brent (FRED series DCOILBRENTEU) and EUR/USD (ECB reference rate).

FRED is tried three times. If it still fails, Brent is read from a mirror of the same EIA series on GitHub,
which on 2026-12-13 matched FRED on every day from 2017.

Both are small, so the whole history from 2017 is reloaded each day and merged
on the day. Days with no value (holidays) are dropped, not filled.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import time
from decimal import Decimal, InvalidOperation

from fuelmon.reachability import BRENT_MIRROR, ECB_EURUSD, FRED_BRENT, fetch

START = dt.date(2017, 1, 1)
BRENT_RANGE = (Decimal("5"), Decimal("300"))  # USD per barrel
EURUSD_RANGE = (Decimal("0.5"), Decimal("2.0"))  # USD per EUR

FRED_ATTEMPTS = 3
FRED_PAUSE = 15.0  # seconds between attempts
ECB_HISTORY = ECB_EURUSD.replace("lastNObservations=5", f"startPeriod={START.isoformat()}&detail=dataonly")


class MarketDataError(ValueError):
    pass


def parse_fred(body: bytes, start: dt.date = START) -> list[tuple[dt.date, Decimal]]:
    rows = list(csv.reader(io.StringIO(body.decode("utf-8"))))
    if not rows or rows[0][:2] != ["observation_date", "DCOILBRENTEU"]:
        raise MarketDataError(f"unexpected FRED header {rows[0] if rows else None}")
    return _clean(((r[0], r[1]) for r in rows[1:] if len(r) >= 2), start, BRENT_RANGE, "Brent")


def parse_mirror(body: bytes, start: dt.date = START) -> list[tuple[dt.date, Decimal]]:
    rows = list(csv.reader(io.StringIO(body.decode("utf-8"))))
    if not rows or rows[0][:2] != ["Date", "Price"]:
        raise MarketDataError(f"unexpected Brent mirror header {rows[0] if rows else None}")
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


def brent(fetcher=fetch, sleep=time.sleep) -> tuple[list[tuple[dt.date, Decimal]], str]:
    """The series and where it came from."""
    last: Exception | None = None
    for attempt in range(FRED_ATTEMPTS):
        try:
            return parse_fred(fetcher(FRED_BRENT)), "FRED"
        except (OSError, MarketDataError) as exc:  # a timeout is an OSError
            last = exc
            if attempt < FRED_ATTEMPTS - 1:
                sleep(FRED_PAUSE)
    reason = f"FRED failed {FRED_ATTEMPTS} times, last {type(last).__name__}: {last}"
    try:
        return parse_mirror(fetcher(BRENT_MIRROR)), f"the GitHub mirror, as {reason}"
    except (OSError, MarketDataError) as exc:
        raise MarketDataError(f"{reason}, and the mirror failed with {type(exc).__name__}: {exc}") from exc


def eurusd(fetcher=fetch) -> list[tuple[dt.date, Decimal]]:
    return parse_ecb(fetcher(ECB_HISTORY))
