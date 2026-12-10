"""Baselines: naive, seasonal naive and a damped trend exponential smoothing (ETS).

All take the causal panel and an origin, and return one forecast per row of the feature frame.
"""

from __future__ import annotations

import itertools

import numpy as np
import pandas as pd

from fuelmon.features import Causal

SEASON_DAYS = 7
ETS_WINDOW_DAYS = 120
ETS_GRID = {"alpha": (0.1, 0.3, 0.5, 0.8), "beta": (0.0, 0.05, 0.2), "phi": (0.8, 0.9, 0.98)}


def naive(rows: pd.DataFrame) -> np.ndarray:
    return rows["last"].to_numpy()


def seasonal_naive(c: Causal, rows: pd.DataFrame) -> np.ndarray:
    """The price one week before the target day. With horizons up to 7 that day is never after the origin."""
    day = rows["target_day"] - pd.Timedelta(days=SEASON_DAYS)
    idx = c.filled.index.get_indexer(day)
    out = np.full(len(rows), np.nan)
    ok = idx >= 0
    out[ok] = c.filled.to_numpy()[idx[ok], rows["series"].to_numpy()[ok]]
    return np.where(np.isnan(out), rows["last"].to_numpy(), out)


def _damped_holt(y: np.ndarray, alpha: float, beta: float, phi: float):
    """y: (time, series) without NaN. Returns one step squared error sum, final level and trend."""
    level, trend = y[0].copy(), np.zeros(y.shape[1])
    sse = np.zeros(y.shape[1])
    for t in range(1, len(y)):
        pred = level + phi * trend
        sse += (y[t] - pred) ** 2
        new_level = alpha * y[t] + (1 - alpha) * pred
        trend = beta * (new_level - level) + (1 - beta) * phi * trend
        level = new_level
    return sse, level, trend


def ets(c: Causal, rows: pd.DataFrame, origin: pd.Timestamp) -> np.ndarray:
    """Damped Holt per series, parameters picked from a small grid by in-sample one step error."""
    i = c.filled.index.get_loc(origin)
    window = c.filled.iloc[max(0, i - ETS_WINDOW_DAYS + 1): i + 1].to_numpy()
    window = pd.DataFrame(window).bfill().to_numpy()  # leading gaps take the first value seen
    best_sse = np.full(window.shape[1], np.inf)
    best = np.full((3, window.shape[1]), np.nan)  # level, trend, phi. A series with no data stays NaN.
    for a, b, p in itertools.product(*ETS_GRID.values()):
        sse, level, trend = _damped_holt(window, a, b, p)
        better = sse < best_sse
        best_sse = np.where(better, sse, best_sse)
        best[:, better] = np.vstack([level, trend, np.full(window.shape[1], p)])[:, better]
    level, trend, phi = best
    h = rows["horizon"].to_numpy()
    s = rows["series"].to_numpy()
    damp = phi[s] * (1 - phi[s] ** h) / (1 - phi[s])  # phi + phi^2 + ... + phi^h, with phi < 1
    out = level[s] + damp * trend[s]
    return np.where(np.isnan(out), rows["last"].to_numpy(), out)
