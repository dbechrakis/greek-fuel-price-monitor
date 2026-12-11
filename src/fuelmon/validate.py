"""Checks a parsed bulletin must pass before any row is written.

Errors stop the pipeline. Warnings are logged and kept with the run.
The limits are fixed here and recorded in VALIDATION.md. They were set from the
national series of 2017 to 2026, whose largest daily move is about 6 cents.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from fuelmon import prefectures
from fuelmon.parse_bulletin import AUTOGAS, DIESEL, HEATING, SUPER, U95, U100, Bulletin

CORE_FUELS = (U95, U100, DIESEL)

# EUR per litre, including VAT. Wide on purpose: they catch decimal and column errors, not real moves.
PRICE_RANGE: dict[str, tuple[Decimal, Decimal]] = {
    U95: (Decimal("0.90"), Decimal("3.50")),
    U100: (Decimal("0.90"), Decimal("3.80")),
    SUPER: (Decimal("0.90"), Decimal("3.80")),
    DIESEL: (Decimal("0.70"), Decimal("3.50")),
    AUTOGAS: (Decimal("0.40"), Decimal("2.00")),
    HEATING: (Decimal("0.50"), Decimal("2.50")),
}

MAX_MISSING_PREFECTURES = 2  # a missing row is a gap, not wrong data
MIN_REPORTED = 45  # prefectures with a price for unleaded 95 and diesel
JUMP_WARN = Decimal("0.10")  # day over day, one prefecture and fuel
JUMP_ERROR = Decimal("0.30")
MAX_ORDER_BREAKS = 2  # prefectures where the usual order between fuels does not hold
# Diesel over unleaded 95 sits near 0.85 in 2017 to 2025 and near 1.0 in the 2026 shock.
# Autogas moved into the diesel column gives about 0.5.
DIESEL_RATIO = (Decimal("0.65"), Decimal("1.25"))


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def validate(b: Bulletin, previous: Bulletin | None = None) -> Report:
    """Check a bulletin. A jump in a non core fuel sets that one cell to None in `b`, with a warning."""
    r = Report()

    if b.stated_day is None:
        r.errors.append("no price date found in the bulletin text")
    elif b.day_source == "issue" and b.stated_day == b.day:
        r.warnings.append("no price date printed: taken as the day before the issue date")
    elif b.stated_day != b.day:
        r.errors.append(f"bulletin says {b.stated_day}, listing says {b.day}")

    missing_fuels = [f for f in CORE_FUELS if f not in b.fuels]
    if missing_fuels:
        r.errors.append(f"missing fuel columns {missing_fuels}")
    if b.columns_source == "positions":
        r.warnings.append(f"no column header: columns read from price positions as {b.fuels}")
    if AUTOGAS not in b.fuels:
        r.warnings.append("no autogas column in this bulletin")

    if b.unknown_names:
        r.errors.append(f"unknown prefecture names {b.unknown_names}")
    if b.orphan_values:
        r.errors.append(f"price lines with no prefecture {b.orphan_values}")
    missing = [p for p in prefectures.PREFECTURES if p not in b.prices]
    if len(missing) > MAX_MISSING_PREFECTURES:
        r.errors.append(f"{len(missing)} prefectures missing")
    elif missing:
        r.warnings.append(f"prefectures missing {missing}")

    for fuel in (U95, DIESEL):
        reported = sum(1 for row in b.prices.values() if row.get(fuel) is not None)
        if reported < MIN_REPORTED:
            r.errors.append(f"{fuel} reported for only {reported} prefectures")

    for name, row in b.prices.items():
        for fuel, price in row.items():
            if price is None:
                continue
            lo, hi = PRICE_RANGE[fuel]
            if not lo <= price <= hi:
                r.errors.append(f"{name} {fuel} {price} outside {lo} to {hi}")

    breaks = [name for name, row in b.prices.items() if _order_broken(row)]
    if len(breaks) > MAX_ORDER_BREAKS:
        r.errors.append(f"price order broken in {len(breaks)} prefectures, first {breaks[:3]}")
    elif breaks:
        r.warnings.append(f"price order broken in {breaks}")

    if previous is not None:
        for name, row in b.prices.items():
            before = previous.prices.get(name, {})
            for fuel, price in list(row.items()):
                old = before.get(fuel)
                if price is None or old is None:
                    continue
                jump = abs(price - old)
                if jump > JUMP_ERROR and fuel in CORE_FUELS:
                    r.errors.append(f"{name} {fuel} moved {jump} since {previous.day}")
                elif jump > JUMP_ERROR:
                    # Super, autogas and heating are sold by few stations in a prefecture, so one cell
                    # can jump (2022-05 to 2022-07, 2025-07-28). The cell is dropped, the day is kept.
                    row[fuel] = None
                    r.warnings.append(f"{name} {fuel} moved {jump} since {previous.day}: cell dropped")
                elif jump > JUMP_WARN:
                    r.warnings.append(f"{name} {fuel} moved {jump} since {previous.day}")
    return r


def _order_broken(row: dict[str, Decimal | None]) -> bool:
    u95, u100, diesel, autogas = (row.get(f) for f in (U95, U100, DIESEL, AUTOGAS))
    if _lt(u100, u95) or _lt(u95, autogas) or _lt(diesel, autogas):
        return True
    if u95 and diesel is not None:
        lo, hi = DIESEL_RATIO
        return not lo <= diesel / u95 <= hi
    return False


def _lt(a: Decimal | None, b: Decimal | None) -> bool:
    return a is not None and b is not None and a < b
