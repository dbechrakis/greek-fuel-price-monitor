"""Rolling origin backtest.

Forecasts are made once a week over the last TEST_DAYS days. The model is refitted every REFIT_DAYS days
on rows whose target day is on or before the refit day, so it never sees a price after the origins it is
used for. Baselines need no fitting and use only data up to each origin.

Scores: MAE per method and horizon, and for each cell (prefecture, fuel, origin, horizon) whether the model
is closer than naive, further, or equal. Intervals come from resampling origins (weeks) with replacement,
which keeps the correlation between series on the same day.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from fuelmon import baselines, model
from fuelmon.features import Causal, attach_actuals

TEST_DAYS = 364
ORIGIN_STEP_DAYS = 7
REFIT_DAYS = 28
TRAIN_YEARS = 3
TRAIN_ORIGIN_STEP_DAYS = 3
TIE = 0.0005  # prices are printed to 0.001 EUR, closer than half of that is a tie
BOOTSTRAP = 1000
METHODS = ("naive", "seasonal_naive", "ets", "model")


def training_rows(c: Causal, prices: pd.DataFrame, cutoff: pd.Timestamp) -> pd.DataFrame:
    """Rows from origins before `cutoff` whose target day is on or before `cutoff`."""
    start = max(prices.index[0] + pd.Timedelta(days=28), cutoff - pd.DateOffset(years=TRAIN_YEARS))
    origins = pd.date_range(start, cutoff - pd.Timedelta(days=1), freq=f"{TRAIN_ORIGIN_STEP_DAYS}D")
    known = prices.loc[:cutoff]
    frames = []
    for o in origins:
        rows = c.at(o)
        rows = rows[rows["target_day"] <= cutoff]
        frames.append(attach_actuals(rows, known))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def origins_for(prices: pd.DataFrame, test_days: int = TEST_DAYS, step: int = ORIGIN_STEP_DAYS) -> pd.DatetimeIndex:
    last = prices.index[-1] - pd.Timedelta(days=7)
    return pd.date_range(last - pd.Timedelta(days=test_days - 1), last, freq=f"{step}D")


def forecast_at(c: Causal, origin: pd.Timestamp, fitted) -> pd.DataFrame:
    rows = c.at(origin)
    rows["naive"] = baselines.naive(rows)
    rows["seasonal_naive"] = baselines.seasonal_naive(c, rows)
    rows["ets"] = baselines.ets(c, rows, origin)
    rows["model"] = model.predict(fitted, rows)
    return rows


def run(prices: pd.DataFrame, market: pd.DataFrame, test_days: int = TEST_DAYS,
        step: int = ORIGIN_STEP_DAYS, refit_days: int = REFIT_DAYS) -> pd.DataFrame:
    c = Causal(prices, market)
    out, fitted, fitted_on = [], None, None
    for origin in origins_for(prices, test_days, step):
        if fitted is None or (origin - fitted_on).days >= refit_days:
            fitted, fitted_on = model.fit(training_rows(c, prices, origin)), origin
        rows = forecast_at(c, origin, fitted)
        rows["fitted_on"] = fitted_on
        out.append(attach_actuals(rows, prices))
    return pd.concat(out, ignore_index=True)


def _per_origin(f: pd.DataFrame) -> pd.DataFrame:
    """Sums per origin, so a bootstrap draw is a weighted sum instead of a new frame."""
    g = pd.DataFrame({"origin": f["origin"], "n": 1.0})
    for m in METHODS:
        g[m] = (f[m] - f["actual"]).abs()
    diff = g["model"] - g["naive"]
    g["better"], g["worse"], g["tie"] = (diff < -TIE) * 1.0, (diff > TIE) * 1.0, (diff.abs() <= TIE) * 1.0
    return g.groupby("origin").sum()


def _scores(sums: pd.DataFrame, weights: np.ndarray) -> dict:
    total = sums.to_numpy().T @ weights
    s = dict(zip(sums.columns, total))
    out = {f"mae_{m}": s[m] / s["n"] for m in METHODS}
    out["mae_model_minus_naive"] = out["mae_model"] - out["mae_naive"]
    out.update({"share_model_better": s["better"] / s["n"], "share_model_worse": s["worse"] / s["n"],
                "share_tie": s["tie"] / s["n"]})
    return {k: float(v) for k, v in out.items()}


def summarise(f: pd.DataFrame, seed: int = 0) -> dict:
    sums = _per_origin(f)
    point = _scores(sums, np.ones(len(sums)))
    rng = np.random.default_rng(seed)
    draws = [_scores(sums, np.bincount(rng.integers(0, len(sums), len(sums)), minlength=len(sums)).astype(float))
             for _ in range(BOOTSTRAP)]
    intervals = {k: [float(np.percentile([d[k] for d in draws], 2.5)), float(np.percentile([d[k] for d in draws], 97.5))]
                 for k in point}
    origins = sums.index
    by_h = {int(h): {f"mae_{m}": float((g[m] - g["actual"]).abs().mean()) for m in METHODS}
            for h, g in f.groupby("horizon")}
    return {
        "cells": int(len(f)), "origins": int(len(origins)),
        "first_origin": str(pd.Timestamp(origins.min()).date()), "last_origin": str(pd.Timestamp(origins.max()).date()),
        **point, "intervals_95": intervals, "by_horizon": by_h,
        "model_beats_naive": bool(intervals["mae_model_minus_naive"][1] < 0),
    }
