"""Did the VAT cut on 19 islands reach the pump? A natural experiment, rules in VALIDATION.md entry 30.

From 1 January 2026 VAT fell from 24% to 17% on 19 small islands of the North Aegean, Samothrace and the
Dodecanese. The bulletins give one price per prefecture, and in each prefecture only some islands changed.
So the test is one of dose: a prefecture where 24% of the people live on such an island should fall more than
one with 3%, and one with none should not fall at all.

    change of log price = a + b * island + pass-through * share * log(1.17 / 1.24)

A pass-through of 1 means that the whole cut reached the pump, and 0 that none of it did.

    python -m fuelmon.island_vat --fetch cache/   # download the bulletins and write the price file
    python -m fuelmon.island_vat                  # results/island_vat.json
    python -m fuelmon.island_vat --check          # fail when the committed result does not follow from the prices
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from itertools import permutations
from pathlib import Path

import numpy as np
import pandas as pd

from fuelmon.passthrough import ISLANDS

PRICES = Path("results/island_vat_prices.csv")
OUT = Path("results/island_vat.json")
FUELS = ("u95", "diesel", "heating", "autogas")
MAIN_FUELS = ("u95", "diesel")
START = dt.date(2026, 1, 1)
FULL_CUT = float(np.log(1.17 / 1.24))
WINDOW = 28   # days in each window
SETTLE = 7    # days after the start that are left out, for stations to sell what they had
PERIODS = (  # the winter of the cut, the winter before it, and one year later
    (dt.date(2025, 10, 1), dt.date(2026, 2, 27)), (dt.date(2024, 10, 1), dt.date(2025, 2, 27)),
    (dt.date(2026, 11, 24), dt.date(2026, 12, 21)),
)

# Residents by island group, 2021 census (ELSTAT, permanent population). First the islands where VAT fell on
# 1 January 2026, from the annex of circular E.2113/2025 of the tax authority, then the rest of the prefecture.
# Lesbos, Kos, Samos, Chios and Leros had the lower rate already, so nothing changed there.
RESIDENTS = {
    "ΔΩΔΕΚΑΝΗΣΟΥ": ({"Kalymnos": 17752, "Karpathos": 6567, "Patmos": 3283, "Symi": 2603, "Astypalaia": 1376, "Kasos": 1223,
                     "Nisyros": 1048, "Leipsoi": 778, "Tilos": 746, "Kastellorizo": 584, "Halki": 475, "Agathonisi": 202},
                    {"Rhodes": 125113, "Kos": 37089, "Leros": 7992}),
    "ΛΕΣΒΟΥ": ({"Lemnos": 16411, "Agios Efstratios": 257}, {"Lesbos": 59034 + 24721}),
    "ΣΑΜΟΥ": ({"Ikaria": 8843, "Fournoi": 1343}, {"Samos": 20021 + 12621}),
    "ΧΙΟΥ": ({"Oinousses": 911, "Psara": 420}, {"Chios": 50361}),
    "ΕΒΡΟΥ": ({"Samothrace": 2596}, {"Mainland": 71751 + 16060 + 31686 + 11709}),
}
DOSE = {p: sum(new.values()) / (sum(new.values()) + sum(rest.values())) for p, (new, rest) in RESIDENTS.items()}


def fetch(cache: Path) -> pd.DataFrame:
    """Prices of the days needed, from the Ministry's bulletins. One request at a time."""
    from fuelmon.download import bulletins_by_day, cached
    from fuelmon.parse_bulletin import parse

    rows, failed = [], []
    listed = bulletins_by_day()
    for first, last in PERIODS:
        for day in sorted(d for d in listed if first <= d <= last):
            try:
                rows += parse(cached(listed[day], cache), day).records()
            except Exception as error:  # a bad bulletin is a missing day, and is named
                failed.append(f"{day}: {error}")
    print(f"{len(failed)} bulletins not read", *failed, sep="\n")
    long = pd.DataFrame(rows)
    long["price"] = long.price.astype(float)
    return long[long.fuel.isin(FUELS)].pivot_table(index=["day", "prefecture"], columns="fuel", values="price")[list(FUELS)]


def panel(table: pd.DataFrame, fuel: str) -> pd.DataFrame:
    """Log price, days by prefectures."""
    wide = np.log(table[fuel].unstack("prefecture"))
    wide.index = pd.to_datetime(wide.index)
    return wide


def change(prices: pd.DataFrame, start: dt.date, window: int = WINDOW, settle: int = SETTLE) -> pd.Series:
    """Mean log price in the window after start minus the window before it, where both have at least half their days."""
    day = pd.Timestamp(start)
    before = prices[(prices.index >= day - pd.Timedelta(days=window)) & (prices.index < day)]
    after = prices[(prices.index >= day + pd.Timedelta(days=settle)) & (prices.index < day + pd.Timedelta(days=settle + window))]
    enough = (before.notna().sum() >= window / 2) & (after.notna().sum() >= window / 2)
    return (after.mean() - before.mean())[enough]


def design(names: list[str], island: bool = True) -> tuple[np.ndarray, np.ndarray]:
    dose = np.array([DOSE.get(p, 0.0) for p in names]) * FULL_CUT
    columns = [np.ones(len(names))] + ([np.array([float(p in ISLANDS) for p in names])] if island else [])
    return np.column_stack(columns), dose


def slope(y: np.ndarray, x: np.ndarray, controls: np.ndarray) -> float:
    """Coefficient of x once the controls are taken out of both sides."""
    clean = x - controls @ np.linalg.lstsq(controls, x, rcond=None)[0]
    return float(clean @ y / (clean @ clean))


def pass_through(delta: pd.Series, island: bool = True) -> float:
    controls, dose = design(list(delta.index), island)
    return slope(delta.to_numpy(), dose, controls)


def shuffled(delta: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    """Two numbers for each way to hand the four island doses to other island prefectures: the slope of the changes
    and the slope of the true dose. The slope with a true pass-through of b is then the first minus b times the second."""
    names = list(delta.index)
    controls, dose = design(names)
    islands = [i for i, p in enumerate(names) if p in ISLANDS]
    treated = [i for i in islands if names[i] in DOSE]
    y, out = delta.to_numpy(), []
    for places in permutations(islands, len(treated)):
        fake = np.where(np.isin(np.arange(len(names)), islands), 0.0, dose)
        fake[list(places)] = dose[treated]
        out.append((slope(y, fake, controls), slope(dose, fake, controls)))
    first, second = np.array(out).T
    return first, second


def exact(delta: pd.Series) -> dict:
    """Two-sided permutation p value of no effect, and the 90% range of pass-through values that are not rejected."""
    estimate = pass_through(delta)
    first, second = shuffled(delta)

    def p(b: float) -> float:
        return float(np.mean(np.abs(first - b * second) >= abs(estimate - b) - 1e-12))

    kept = [b for b in np.round(np.arange(-3, 5.001, 0.02), 2) if p(b) > 0.10]
    return {"pass_through": estimate, "p_no_effect": p(0.0), "low": min(kept), "high": max(kept), "assignments": len(first)}


def fake_starts(prices: pd.DataFrame) -> dict[str, float]:
    """The same number for starts on which nothing happened: each Monday whose windows touch no day after the cut."""
    out = {}
    for first, last in ((PERIODS[0][0], START - dt.timedelta(days=1)), PERIODS[1]):
        for day in pd.date_range(first + dt.timedelta(days=WINDOW), last - dt.timedelta(days=SETTLE + WINDOW - 1), freq="W-MON"):
            delta = change(prices, day.date())
            if len(delta) > 40:
                out[str(day.date())] = pass_through(delta)
    return out


def one_year_later(prices: pd.DataFrame) -> pd.Series:
    """24 November to 21 December 2026 against the same days of 2025."""
    first, last = PERIODS[2]
    later = prices[(prices.index >= pd.Timestamp(first)) & (prices.index <= pd.Timestamp(last))]
    earlier = prices[(prices.index >= pd.Timestamp(first.replace(year=2025))) & (prices.index <= pd.Timestamp(last.replace(year=2025)))]
    enough = (later.notna().sum() >= WINDOW / 2) & (earlier.notna().sum() >= WINDOW / 2)
    return (later.mean() - earlier.mean())[enough]


def after_the_fact(prices: pd.DataFrame) -> dict:
    """Checks added once the result was seen, VALIDATION.md entry 31. A cut of 1 January should show in narrow windows
    around it, and should not show in a comparison of two windows that both end before it."""
    early = prices.loc["2025-12-18":"2025-12-31"].mean() - prices.loc["2025-11-20":"2025-12-17"].mean()
    return {"windows_of_7_days": exact(change(prices, START, 7, 3)), "windows_of_14_days": exact(change(prices, START, 14, 7)),
            "late_december_before_the_cut": exact(early.dropna())}


def weekly_gap(prices: pd.DataFrame, name: str) -> list[dict]:
    """Price of one prefecture against the mean of the islands with no dose, in percent, as a change from December 2025."""
    others = [p for p in prices.columns if p in ISLANDS and p not in DOSE]
    gap = (prices[name] - prices[others].mean(axis=1)).loc["2025-10-01":"2026-02-27"]
    gap -= gap.loc["2025-12-04":"2025-12-31"].mean()
    # Weeks are counted from the day of the cut, so that none mixes days before and after it
    week = ((gap.index - pd.Timestamp(START)).days // 7) * 7
    return [{"week": str((pd.Timestamp(START) + pd.Timedelta(days=int(w))).date()), "percent": float(100 * np.expm1(v))}
            for w, v in gap.groupby(week).mean().dropna().items()]


def run(table: pd.DataFrame) -> dict:
    result = {"rule": "VALIDATION.md entry 30", "dose": DOSE, "full_cut_percent": 100 * float(np.expm1(FULL_CUT)), "fuels": {}}
    for fuel in FUELS:
        prices = panel(table, fuel)
        delta = change(prices, START)
        fakes = fake_starts(prices)
        entry = exact(delta) | {
            "prefectures": len(delta),
            "fake_starts": fakes,
            "fake_starts_as_large": sum(v >= pass_through(delta) for v in fakes.values()),
            "without_island_control": pass_through(delta, island=False),
            "leave_one_out": {p: pass_through(delta.drop(p)) for p in DOSE if p in delta.index},
            "change_percent": {p: float(100 * np.expm1(v)) for p, v in delta.items() if p in ISLANDS or p in DOSE},
        }
        entry["after_the_fact"] = after_the_fact(prices)
        later = one_year_later(prices)
        if len(later) > 40:
            entry["one_year_later"] = exact(later)
        result["fuels"][fuel] = entry
    result["weekly_u95"] = {p: weekly_gap(panel(table, "u95"), p) for p in DOSE}
    return result


def rounded(value):
    if isinstance(value, dict):
        return {k: rounded(v) for k, v in value.items()}
    if isinstance(value, list):
        return [rounded(v) for v in value]
    return round(float(value), 3) if isinstance(value, (float, np.floating)) else value


def close(a, b) -> bool:
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(close(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(map(close, a, b))
    return abs(a - b) <= 0.0011 if isinstance(a, float) and isinstance(b, float) else a == b


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", type=Path, metavar="CACHE")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    if args.fetch:
        fetch(args.fetch).to_csv(PRICES, float_format="%.3f")
        return 0
    result = rounded(run(pd.read_csv(PRICES, index_col=["day", "prefecture"])))
    if args.check:
        same = close(json.loads(OUT.read_text(encoding="utf-8")), json.loads(json.dumps(result)))
        print("The committed result follows from the prices" if same else "The committed result does not follow from the prices")
        return 0 if same else 1
    OUT.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({f: {k: v for k, v in e.items() if k not in ("fake_starts",)} for f, e in result["fuels"].items()}, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
