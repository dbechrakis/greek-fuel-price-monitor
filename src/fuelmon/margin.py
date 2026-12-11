"""Where the retail margin is persistently high: question 2.

The margin of a prefecture on a day is the pump price before VAT minus the ex refinery price
(mean of ELPE and Motor Oil, which already includes excise). It is a gross margin for
transport, wholesale and retail, not a profit.

The ex refinery price is one national price. So when a prefecture is compared with its peers on
the same day, the refinery price cancels and so does any measure applied at every pump, such as
a national subsidy. That comparison, the relative margin, is what the flags use:

    relative margin = margin of the prefecture - median margin of its peer group that day

A prefecture and fuel is flagged only if, over the last 90 days of data, its relative margin is
both high against its peers and higher than its own usual relative position. The rule is fixed
in VALIDATION.md entry 14. The margin level itself is reported for unleaded 95 and diesel, where
the units allow it. Autogas is flagged on the relative margin only, which needs no density.

    python -m fuelmon.margin --out results/margin.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from fuelmon.passthrough import group_members, refinery_series

VAT = 0.24
FUELS = ("u95", "diesel", "autogas")
LEVEL_FUELS = ("u95", "diesel")  # refinery price in EUR per litre
WINDOW_DAYS = 90
HISTORY_DAYS = 3 * 365
MIN_WINDOW_DAYS = 60
MIN_HISTORY_DAYS = 365
PEER_GAP = 0.03       # EUR per litre before VAT, mean over the window
PEER_SHARE = 0.80     # share of window days with a relative margin above zero
OWN_GAP = 0.02        # EUR per litre before VAT, window mean above the history mean


def net_of_vat(pump: pd.DataFrame) -> pd.DataFrame:
    return pump / (1 + VAT)


def relative_margin(prices: pd.DataFrame, fuel: str, prefectures: list[str]) -> pd.DataFrame:
    """Relative margin per day and prefecture, against the median of the peer group (mainland or
    islands) that day. The refinery price is the same for all, so it cancels and is not needed."""
    net = net_of_vat(prices[[(p, fuel) for p in prefectures if (p, fuel) in prices.columns]])
    net.columns = [p for p, _ in net.columns]
    out = pd.DataFrame(index=net.index, columns=net.columns, dtype=float)
    for group in ("mainland", "islands"):
        members = [p for p in group_members(group, prefectures) if p in net.columns]
        block = net[members]
        out[members] = block.sub(block.median(axis=1), axis=0)
    return out


def margin_level(prices: pd.DataFrame, refinery: pd.Series, fuel: str, prefectures: list[str]) -> pd.DataFrame:
    """Margin in EUR per litre before VAT: pump before VAT minus the refinery price in force."""
    net = net_of_vat(prices[[(p, fuel) for p in prefectures if (p, fuel) in prices.columns]])
    net.columns = [p for p, _ in net.columns]
    return net.sub(refinery, axis=0)


def flag(rel: pd.Series, last_day: pd.Timestamp) -> dict:
    """The rule of entry 14 for one prefecture and fuel."""
    window = rel[(rel.index > last_day - pd.Timedelta(days=WINDOW_DAYS)) & (rel.index <= last_day)].dropna()
    hist_end = last_day - pd.Timedelta(days=WINDOW_DAYS)
    history = rel[(rel.index > hist_end - pd.Timedelta(days=HISTORY_DAYS)) & (rel.index <= hist_end)].dropna()
    enough = len(window) >= MIN_WINDOW_DAYS and len(history) >= MIN_HISTORY_DAYS
    w_mean = float(window.mean()) if len(window) else float("nan")
    h_mean = float(history.mean()) if len(history) else float("nan")
    share = float((window > 0).mean()) if len(window) else float("nan")
    high_vs_peers = enough and w_mean >= PEER_GAP and share >= PEER_SHARE
    high_vs_own = enough and (w_mean - h_mean) >= OWN_GAP
    return {
        "window_days": int(len(window)), "history_days": int(len(history)), "enough_data": bool(enough),
        "relative_margin_window": w_mean, "relative_margin_history": h_mean,
        "share_of_days_above_peers": share,
        "high_vs_peers": bool(high_vs_peers), "high_vs_own_history": bool(high_vs_own),
        "flagged": bool(high_vs_peers and high_vs_own),
    }


def run(prices: pd.DataFrame, refinery_rows: pd.DataFrame) -> dict:
    prices = prices.sort_index()
    last_day = prices.index.max()
    prefectures = sorted({p for p, _ in prices.columns})
    out: dict = {"last_day": str(last_day.date()),
                 "window": [str((last_day - pd.Timedelta(days=WINDOW_DAYS - 1)).date()), str(last_day.date())],
                 "flags": {}, "flagged": [], "margin_level": {}}
    for fuel in FUELS:
        rel = relative_margin(prices, fuel, prefectures)
        out["flags"][fuel] = {p: flag(rel[p], last_day) for p in rel.columns}
        out["flagged"] += [{"prefecture": p, "fuel": fuel, "relative_margin_window": r["relative_margin_window"],
                            "relative_margin_history": r["relative_margin_history"]}
                           for p, r in out["flags"][fuel].items() if r["flagged"]]
    for fuel in LEVEL_FUELS:
        ref = refinery_series(refinery_rows, fuel, prices.index)
        level = margin_level(prices, ref, fuel, prefectures)
        national = level.median(axis=1)
        yearly = national.groupby(national.index.year).mean().dropna()
        window = level[level.index > last_day - pd.Timedelta(days=WINDOW_DAYS)]
        out["margin_level"][fuel] = {
            "national_median_by_year": {str(y): float(v) for y, v in yearly.items()},
            "window_mean_by_prefecture": {p: float(v) for p, v in window.mean().dropna().items()},
        }
    out["flagged"].sort(key=lambda r: -r["relative_margin_window"])
    return out


def load_inputs(client):
    from fuelmon.passthrough import load_inputs as lp
    prices, _, refinery_rows = lp(client)
    return prices, refinery_rows


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("results/margin.json"))
    args = ap.parse_args(argv)
    from fuelmon.databricks import Client

    prices, refinery_rows = load_inputs(Client.from_env())
    result = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "code_commit": os.environ.get("GITHUB_SHA", "local"),
        "rule": "VALIDATION.md entry 14",
        "settings": {"vat": VAT, "window_days": WINDOW_DAYS, "history_days": HISTORY_DAYS,
                     "min_window_days": MIN_WINDOW_DAYS, "min_history_days": MIN_HISTORY_DAYS,
                     "peer_gap": PEER_GAP, "peer_share": PEER_SHARE, "own_gap": OWN_GAP},
        **run(prices, refinery_rows),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result["flagged"], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
