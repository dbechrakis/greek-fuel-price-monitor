"""Ex refinery prices of ELPE and Motor Oil, as published by the Ministry of Development.

Prices include excise and duties and exclude VAT. Fuels are in EUR per cubic metre,
autogas (LPG AUTO) in EUR per metric ton. Values are stored in the published unit.

Two sources:

* The Ministry backend behind oil.mindev.gov.gr. Without a login it returns only the
  last 10 posts, so it is read each day and those posts are merged.
* The mirror github.com/akosiaris/greek-oil-refinery-prices, for the history from
  2018-12-15. Only its data file is read, at a pinned commit. None of its code is used.

The backend also returns the user names of Ministry staff. They are never kept.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from fuelmon.reachability import REFINERY_API, fetch

MIRROR_COMMIT = "a48c091266e1a883549071e3899b520c47ca3993"
MIRROR_URL = f"https://raw.githubusercontent.com/akosiaris/greek-oil-refinery-prices/{MIRROR_COMMIT}/fuels.csv"

UNITS = {"u95": "m3", "u100": "m3", "diesel": "m3", "heating": "m3", "autogas": "t"}
RANGES = {"m3": (Decimal("300"), Decimal("3000")), "t": (Decimal("300"), Decimal("3000"))}
BACKEND_VENDORS = {1: "elpe", 2: "motoroil"}
MIRROR_VENDORS = {"elpePrice": "elpe", "motoroilPrice": "motoroil"}


class RefineryError(ValueError):
    pass


@dataclass(frozen=True)
class Point:
    day: dt.date
    fuel: str
    vendor: str
    value: Decimal

    @property
    def unit(self) -> str:
        return UNITS[self.fuel]


def fuel_of(product: str) -> str | None:
    """Our fuel code for a published product name, or None for products we do not use.

    Names changed over time: 'UNLEADED 95' became 'UNLEADED 95 BIO' in 2019, and heating
    gasoil has a winter and a summer name. The diesel name carries a Greek capital E.
    """
    name = product.strip().upper()
    if name.startswith("UNLEADED 95"):
        return "u95"
    if name.startswith("UNLEADED 100"):
        return "u100"
    if name.startswith("DI") and name.endswith(("SEL AUTO", "SEL AUTO BIO")):
        return "diesel"
    if name.startswith("HEATING GASOIL"):
        return "heating"
    if name == "LPG AUTO":
        return "autogas"
    return None


def _value(raw) -> Decimal | None:
    if raw is None:
        return None
    try:
        v = Decimal(str(raw).strip())
    except InvalidOperation:
        return None
    return v if v.is_finite() else None


def _keep(day: dt.date, fuel: str, value: Decimal | None, today: dt.date, dropped: Counter) -> bool:
    if value is None:
        return False
    if day > today:
        dropped["day after the fetch day"] += 1
        return False
    low, high = RANGES[UNITS[fuel]]
    if not low <= value <= high:
        dropped["value out of range"] += 1
        return False
    return True


def parse_backend(body: bytes, today: dt.date) -> tuple[list[Point], Counter]:
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict) or not {"posts", "postDetails"} <= data.keys():
        raise RefineryError("unexpected backend answer")
    days = {p["id"]: dt.date.fromisoformat(p["postDate"][:10]) for p in data["posts"]}
    points: dict[tuple, Point] = {}
    dropped: Counter = Counter()
    for d in data["postDetails"]:
        fuel = fuel_of(d.get("productName") or "")
        vendor = BACKEND_VENDORS.get(d.get("iD_Vendor"))
        day = days.get(d.get("iD_Post"))
        if fuel is None or vendor is None or day is None:
            continue
        value = _value(d.get("value"))
        if _keep(day, fuel, value, today, dropped):
            points[(day, fuel, vendor)] = Point(day, fuel, vendor, value)
    return sorted(points.values(), key=lambda p: (p.day, p.fuel, p.vendor)), dropped


def parse_mirror(body: bytes, today: dt.date) -> tuple[list[Point], Counter]:
    """Rows of a day are sometimes published twice, the later one filling a missing vendor.
    The last value in file order wins for each day, fuel and vendor."""
    reader = csv.DictReader(io.StringIO(body.decode("utf-8")))
    if not reader.fieldnames or not {"date", "fuel", *MIRROR_VENDORS} <= set(reader.fieldnames):
        raise RefineryError(f"unexpected mirror header {reader.fieldnames}")
    points: dict[tuple, Point] = {}
    dropped: Counter = Counter()
    for row in reader:
        fuel = fuel_of(row["fuel"])
        if fuel is None:
            continue
        day = dt.date.fromisoformat(row["date"][:10])
        for column, vendor in MIRROR_VENDORS.items():
            value = _value(row[column])
            if _keep(day, fuel, value, today, dropped):
                points[(day, fuel, vendor)] = Point(day, fuel, vendor, value)
    return sorted(points.values(), key=lambda p: (p.day, p.fuel, p.vendor)), dropped


def backend(today: dt.date | None = None) -> tuple[list[Point], Counter]:
    points, dropped = parse_backend(fetch(REFINERY_API), today or dt.date.today())
    if not points:
        raise RefineryError("the backend returned no usable refinery price")
    return points, dropped


def mirror(today: dt.date | None = None) -> tuple[list[Point], Counter]:
    points, dropped = parse_mirror(fetch(MIRROR_URL), today or dt.date.today())
    if not points:
        raise RefineryError("the mirror returned no usable refinery price")
    return points, dropped
