"""Weekly retraining: train a challenger, compare it and ETS with the champion on the last 4 weeks, promote a winner.

    python -m fuelmon.retrain --out results/retrain.json
    python -m fuelmon.retrain --out results/retrain.json --no-promote

The window is the last 4 weekly origins whose 7 forecast days all have a price. The challenger is trained only on
rows whose target day is on or before the first origin, so the window is new to it. The champion must also have
been trained to that day or earlier, or the comparison is not fair and nothing is promoted. A candidate replaces
the champion only under the rule of VALIDATION.md entry 17. The promoted model is the one that was compared, not a
refit, so the next comparison stays fair.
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

from fuelmon import backtest, model
from fuelmon.features import Causal, attach_actuals

WINDOW_WEEKS = 4
MIN_WEEKS_BETTER = 3


def window_origins(prices: pd.DataFrame) -> pd.DatetimeIndex:
    last = prices.index[-1] - pd.Timedelta(days=7)
    return pd.date_range(last - pd.Timedelta(days=7 * (WINDOW_WEEKS - 1)), last, freq="7D")


def evaluate(c: Causal, prices: pd.DataFrame, origins: pd.DatetimeIndex, models: dict) -> dict:
    """MAE over the window and per week, for each named model."""
    weekly = {name: [] for name in models}
    errors = {name: [] for name in models}
    for o in origins:
        rows = attach_actuals(c.at(o), prices).dropna(subset=["actual"])
        for name, fitted in models.items():
            e = np.abs(model.forecast(fitted, c, rows, o) - rows["actual"].to_numpy())
            weekly[name].append(float(e.mean()))
            errors[name].append(e)
    return {name: {"mae": float(np.concatenate(errors[name]).mean()), "weekly_mae": weekly[name]} for name in models}


def decide(scores: dict, champion_comparable: bool) -> dict:
    """The rule of entry 17. A candidate must have a lower MAE than the champion over the window and be better in at
    least MIN_WEEKS_BETTER of the WINDOW_WEEKS weeks. Of those that pass, the lowest MAE wins."""
    if not champion_comparable:
        return {"promote": None, "reason": "the champion was trained on part of the window, so no fair comparison"}
    champ = scores["champion"]
    passing = []
    for name, s in scores.items():
        if name == "champion":
            continue
        weeks = sum(a < b for a, b in zip(s["weekly_mae"], champ["weekly_mae"]))
        s["weeks_better"] = int(weeks)
        if s["mae"] < champ["mae"] and weeks >= MIN_WEEKS_BETTER:
            passing.append(name)
    if not passing:
        return {"promote": None, "reason": "no candidate beat the champion by the rule"}
    best = min(passing, key=lambda n: scores[n]["mae"])
    return {"promote": best, "reason": f"{best} beat the champion by the rule"}


def run(prices: pd.DataFrame, market: pd.DataFrame, champion, champion_trained_to: dt.date | None) -> tuple[dict, dict]:
    c = Causal(prices, market)
    origins = window_origins(prices)
    cutoff = origins[0]
    challenger = model.fit(backtest.training_rows(c, prices, cutoff))
    models = {"champion": champion, "challenger": challenger, "ets": model.EtsForecaster()}
    scores = evaluate(c, prices, origins, models)
    comparable = champion_trained_to is not None and champion_trained_to <= cutoff.date()
    decision = decide(scores, comparable)
    result = {
        "data_last_day": str(prices.index[-1].date()),
        "window_origins": [str(o.date()) for o in origins],
        "challenger_trained_to": str(cutoff.date()),
        "champion_trained_to": str(champion_trained_to) if champion_trained_to else None,
        "champion_comparable": comparable,
        "scores": scores,
        **decision,
    }
    return result, {"challenger": challenger, "ets": models["ets"]}


def champion_info(client, name: str, alias: str):
    """The champion's version, kind and training cutoff. Version 1 has no tags, so the cutoff comes from its run."""
    v = client.get_model_version_by_alias(name, alias)
    trained_to = (v.tags or {}).get("trained_to") or client.get_run(v.run_id).data.params.get("trained_to")
    return v.version, (v.tags or {}).get("kind", "boosted"), dt.date.fromisoformat(trained_to) if trained_to else None


def promote(fitted, kind: str, trained_to: str, result: dict) -> str:
    import mlflow
    from mlflow import MlflowClient

    from fuelmon.train import ALIAS, EXPERIMENT, REGISTERED_NAME

    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=f"{kind} promoted, trained to {trained_to}"):
        mlflow.log_params({"kind": kind, "trained_to": trained_to, **(model.PARAMS if kind == "boosted" else {})})
        mlflow.log_metrics({f"window_mae_{k}": v["mae"] for k, v in result["scores"].items()})
        info = mlflow.sklearn.log_model(fitted, name="model", registered_model_name=REGISTERED_NAME)
    client = MlflowClient()
    version = info.registered_model_version
    client.set_model_version_tag(REGISTERED_NAME, version, "kind", kind)
    client.set_model_version_tag(REGISTERED_NAME, version, "trained_to", trained_to)
    client.set_registered_model_alias(REGISTERED_NAME, ALIAS, version)
    return str(version)


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("results/retrain.json"))
    ap.add_argument("--no-promote", action="store_true")
    args = ap.parse_args(argv)
    import mlflow
    from mlflow import MlflowClient

    from fuelmon.databricks import Client, normalise_host
    from fuelmon.train import ALIAS, REGISTERED_NAME, load

    client = Client.from_env()
    os.environ["DATABRICKS_HOST"] = normalise_host(os.environ["DATABRICKS_HOST"])
    prices, market = load(client)
    version, kind, trained_to = champion_info(MlflowClient(), REGISTERED_NAME, ALIAS)
    champion = mlflow.sklearn.load_model(f"models:/{REGISTERED_NAME}@{ALIAS}")
    result, candidates = run(prices, market, champion, trained_to)
    result = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
              "code_commit": os.environ.get("GITHUB_SHA", "local"), "rule": "VALIDATION.md entry 17",
              "champion_version": str(version), "champion_kind": kind, **result}
    if result["promote"] and not args.no_promote:
        name = result["promote"]
        result["new_champion_version"] = promote(candidates[name], "ets" if name == "ets" else "boosted",
                                                 result["challenger_trained_to"], result)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: result.get(k) for k in ("champion_version", "champion_comparable", "promote", "reason",
                                                 "new_champion_version")}, indent=2))
    print(json.dumps({k: round(v["mae"] * 100, 3) for k, v in result["scores"].items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
