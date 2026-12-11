"""Backtest the forecast on the stored data, then train on everything and register the model.

    python -m fuelmon.train --out results/backtest.json            # backtest and registration
    python -m fuelmon.train --out results/backtest.json --no-register

Reads prices_silver, brent_daily and eurusd_daily from Databricks. The registered model goes to the Unity
Catalog registry as workspace.fuel.price_forecast. The alias @champion is set only when no champion exists
yet. Replacing a champion is a later step with its own rule (beat it on the last four weeks).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

import pandas as pd

from fuelmon import backtest, model
from fuelmon.databricks import Client, normalise_host
from fuelmon.features import FEATURES, Causal, daily_panel, market_panel
from fuelmon.store import SCHEMA

REGISTERED_NAME = "workspace.fuel.price_forecast"
EXPERIMENT = "/Shared/greek-fuel-price-monitor"
ALIAS = "champion"


def load(client: Client) -> tuple[pd.DataFrame, pd.DataFrame]:
    # One year per statement: a whole table is over the 25 MB a statement may return inline.
    years = client.sql(f"SELECT DISTINCT year(day) FROM {SCHEMA}.prices_silver ORDER BY 1")
    rows: list[list] = []
    for (year,) in years:
        rows += client.sql(
            f"SELECT day, prefecture, fuel, price FROM {SCHEMA}.prices_silver WHERE year(day) = :y AND price IS NOT NULL",
            [{"name": "y", "value": str(year), "type": "INT"}],
        )
    records = pd.DataFrame(rows, columns=["day", "prefecture", "fuel", "price"])
    records["price"] = records["price"].astype(float)
    prices = daily_panel(records)
    brent = pd.DataFrame(client.sql(f"SELECT day, usd_per_barrel FROM {SCHEMA}.brent_daily"), columns=["day", "v"])
    eurusd = pd.DataFrame(client.sql(f"SELECT day, usd_per_eur FROM {SCHEMA}.eurusd_daily"), columns=["day", "v"])
    market = market_panel(pd.Series(brent["v"].astype(float).to_numpy(), index=pd.to_datetime(brent["day"])),
                          pd.Series(eurusd["v"].astype(float).to_numpy(), index=pd.to_datetime(eurusd["day"])),
                          prices.index)
    return prices, market


def register(prices: pd.DataFrame, market: pd.DataFrame, summary: dict) -> dict:
    import mlflow
    from mlflow import MlflowClient
    from mlflow.models import infer_signature

    c = Causal(prices, market)
    cutoff = prices.index[-1]
    rows = backtest.training_rows(c, prices, cutoff)
    fitted = model.fit(rows)
    X = rows[FEATURES].astype(float)
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=f"forecast trained to {cutoff.date()}"):
        mlflow.log_params({**model.PARAMS, "trained_to": str(cutoff.date()), "training_rows": len(rows),
                           "features": ",".join(FEATURES)})
        mlflow.log_metrics({k: v for k, v in summary.items() if isinstance(v, float)})
        info = mlflow.sklearn.log_model(fitted, name="model", signature=infer_signature(X.head(100), fitted.predict(X.head(100))),
                                        registered_model_name=REGISTERED_NAME)
    client = MlflowClient()
    version = info.registered_model_version
    try:
        current = client.get_model_version_by_alias(REGISTERED_NAME, ALIAS).version
    except Exception:  # no alias yet
        current = None
    if current is None:
        client.set_registered_model_alias(REGISTERED_NAME, ALIAS, version)
    return {"registered_name": REGISTERED_NAME, "version": str(version),
            "champion": str(current or version), "set_as_champion": current is None}


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("results/backtest.json"))
    ap.add_argument("--no-register", action="store_true")
    args = ap.parse_args(argv)

    client = Client.from_env()
    # MLflow reads DATABRICKS_HOST itself, so it gets the same cleaned value.
    os.environ["DATABRICKS_HOST"] = normalise_host(os.environ["DATABRICKS_HOST"])
    prices, market = load(client)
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
        result["registry"] = register(prices, market, summary)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("mae_naive", "mae_ets", "mae_model", "model_beats_naive")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
