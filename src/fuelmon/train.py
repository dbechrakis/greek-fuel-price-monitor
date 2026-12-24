"""Backtest the forecast on the stored data, then train on everything and register the model.

    python -m fuelmon.train --out results/backtest.json            # backtest and registration
    python -m fuelmon.train --out results/backtest.json --no-register

Reads prices_silver, brent_daily and eurusd_daily from the store. The model is saved as a new version in
fuelmon.registry. It becomes the champion only when there is none yet. Replacing a champion is a later step
with its own rule (beat it on the last four weeks).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

import pandas as pd

from fuelmon import backtest, model, registry
from fuelmon.features import Causal, daily_panel, market_panel
from fuelmon.store import SCHEMA, Database


def load(db: Database) -> tuple[pd.DataFrame, pd.DataFrame]:
    # Sorted, so the order of the rows in the files cannot change a result.
    records = pd.DataFrame(db.sql(f"SELECT day, prefecture, fuel, price FROM {SCHEMA}.prices_silver ORDER BY 1, 2, 3"), columns=["day", "prefecture", "fuel", "price"])
    records["price"] = records["price"].astype(float)
    prices = daily_panel(records)
    brent = pd.DataFrame(db.sql(f"SELECT day, usd_per_barrel FROM {SCHEMA}.brent_daily ORDER BY 1"), columns=["day", "v"])
    eurusd = pd.DataFrame(db.sql(f"SELECT day, usd_per_eur FROM {SCHEMA}.eurusd_daily ORDER BY 1"), columns=["day", "v"])
    market = market_panel(pd.Series(brent["v"].astype(float).to_numpy(), index=pd.to_datetime(brent["day"])),
                          pd.Series(eurusd["v"].astype(float).to_numpy(), index=pd.to_datetime(eurusd["day"])),
                          prices.index)
    return prices, market


def register(db: Database, prices: pd.DataFrame, market: pd.DataFrame, summary: dict) -> dict:
    c = Causal(prices, market)
    cutoff = prices.index[-1]
    fitted = model.fit(backtest.training_rows(c, prices, cutoff))
    before = registry.read(db.root)["champion"]
    version = registry.register(db.root, fitted, "boosted", str(cutoff.date()),
                                {k: v for k, v in summary.items() if isinstance(v, float)}, promote=False)
    return {"registered_name": registry.NAME, "version": version, "champion": before or version,
            "set_as_champion": before is None}


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("results/backtest.json"))
    ap.add_argument("--no-register", action="store_true")
    args = ap.parse_args(argv)

    db = Database.open()
    prices, market = load(db)
    forecasts = backtest.run(prices, market)
    summary = backtest.summarise(forecasts)
    result = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "code_commit": os.environ.get("GITHUB_SHA", "local"),
        "data_first_day": str(prices.index[0].date()), "data_last_day": str(prices.index[-1].date()),
        "series": int(prices.shape[1]),
        "settings": {"test_days": backtest.TEST_DAYS, "origin_step_days": backtest.ORIGIN_STEP_DAYS,
                     "refit_days": backtest.REFIT_DAYS, "train_years": backtest.TRAIN_YEARS,
                     "tie": backtest.TIE, "bootstrap": backtest.BOOTSTRAP, "params": model.PARAMS},
        **summary,
    }
    if not args.no_register:
        result["registry"] = register(db, prices, market, summary)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("mae_naive", "mae_ets", "mae_model", "model_beats_naive")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
