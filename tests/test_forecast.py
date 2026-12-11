"""Forecast tests on a small synthetic panel with known structure.

The leakage tests change every price and market value after a forecast origin and check that nothing
made at that origin changes: features, baselines, the model's training rows and its forecasts.
"""

import numpy as np
import pandas as pd
import pytest

from fuelmon import backtest, baselines, features, model
from fuelmon.prefectures import PREFECTURES

DAYS = pd.date_range("2022-01-01", periods=420, freq="D")
SERIES = pd.MultiIndex.from_product([PREFECTURES[:3], ["u95", "diesel"]], names=["prefecture", "fuel"])


def synthetic(seed=0):
    rng = np.random.default_rng(seed)
    brent_usd = pd.Series(80 + np.cumsum(rng.normal(0, 1.5, len(DAYS))), index=DAYS)
    eurusd = pd.Series(1.1 + np.cumsum(rng.normal(0, 0.002, len(DAYS))), index=DAYS)
    market = features.market_panel(brent_usd, eurusd, DAYS)
    # Pump prices follow Brent in EUR with a lag of 10 days, plus a level per series and a little noise.
    lagged = market["brent_eur"].ffill().shift(10).bfill().to_numpy()
    prices = pd.DataFrame(
        {s: 1.2 + 0.1 * i + 0.006 * lagged + rng.normal(0, 0.002, len(DAYS)) for i, s in enumerate(SERIES)},
        index=DAYS)
    prices.columns = SERIES
    prices.iloc[100:104] = np.nan  # a gap with no bulletins, as in 2023
    return prices.round(3), market


def perturb_after(prices, market, origin, seed=1):
    rng = np.random.default_rng(seed)
    p, m = prices.copy(), market.copy()
    later = p.index > origin
    p.loc[later] = rng.uniform(0.5, 3.0, p.loc[later].shape)
    m.loc[m.index > origin] = rng.uniform(10, 200, m.loc[m.index > origin].shape)
    return p, m


ORIGIN = DAYS[300]


def test_features_do_not_change_when_the_future_changes():
    prices, market = synthetic()
    a = features.Causal(prices, market).at(ORIGIN)
    b = features.Causal(*perturb_after(prices, market, ORIGIN)).at(ORIGIN)
    pd.testing.assert_frame_equal(a, b)
    assert set(a["target_day"]) == {ORIGIN + pd.Timedelta(days=h) for h in features.HORIZONS}


def test_training_rows_end_at_the_cutoff_and_ignore_the_future():
    prices, market = synthetic()
    a = backtest.training_rows(features.Causal(prices, market), prices, ORIGIN)
    p2, m2 = perturb_after(prices, market, ORIGIN)
    b = backtest.training_rows(features.Causal(p2, m2), p2, ORIGIN)
    assert a["target_day"].max() <= ORIGIN
    pd.testing.assert_frame_equal(a, b)


def test_forecasts_at_an_origin_ignore_the_future():
    prices, market = synthetic()
    c = features.Causal(prices, market)
    fitted = model.fit(backtest.training_rows(c, prices, ORIGIN))
    a = backtest.forecast_at(c, ORIGIN, fitted)
    b = backtest.forecast_at(features.Causal(*perturb_after(prices, market, ORIGIN)), ORIGIN, fitted)
    pd.testing.assert_frame_equal(a, b)


def test_baselines_on_known_series():
    days = pd.date_range("2024-01-01", periods=60, freq="D")
    cols = pd.MultiIndex.from_tuples([(PREFECTURES[0], "u95"), (PREFECTURES[1], "u95")])
    flat = np.full(60, 1.5)
    trend = 1.0 + 0.001 * np.arange(60)
    prices = pd.DataFrame(np.c_[flat, trend], index=days, columns=cols)
    market = pd.DataFrame({"brent_eur": 70.0, "eurusd": 1.1}, index=days)
    c = features.Causal(prices, market)
    origin = days[-8]
    rows = c.at(origin)
    flat_rows = rows["series"] == 0
    assert np.allclose(baselines.naive(rows)[flat_rows], 1.5)
    assert np.allclose(baselines.seasonal_naive(c, rows)[flat_rows], 1.5)
    assert np.allclose(baselines.ets(c, rows, origin)[flat_rows], 1.5)
    # On a straight line the damped trend extends the line, a little short of it.
    t = rows[~flat_rows]
    expected = 1.0 + 0.001 * (len(days) - 8 + t["horizon"].to_numpy())
    got = baselines.ets(c, rows, origin)[~flat_rows]
    assert np.all(got > t["last"].to_numpy()) and np.all(np.abs(got - expected) < 0.002)
    # Seasonal naive: the value 7 days before the target day.
    sn = baselines.seasonal_naive(c, rows)[~flat_rows]
    assert np.allclose(sn, 1.0 + 0.001 * (len(days) - 8 + t["horizon"].to_numpy() - 7))


def test_a_series_with_an_old_last_price_is_not_forecast():
    prices, market = synthetic()
    prices.iloc[280:, 0] = np.nan
    rows = features.Causal(prices, market).at(ORIGIN)
    assert 0 not in set(rows["series"])


def test_summary_on_a_hand_built_frame():
    f = pd.DataFrame({
        "origin": pd.to_datetime(["2024-01-01"] * 2 + ["2024-01-08"] * 2),
        "horizon": [1, 2, 1, 2], "actual": [1.0, 1.0, 1.0, 1.0],
        "naive": [1.01, 1.02, 1.00, 1.00], "seasonal_naive": [1.0] * 4, "ets": [1.0] * 4,
        "model": [1.00, 1.03, 1.00, 1.0002],
    })
    s = backtest.summarise(f)
    assert s["mae_naive"] == pytest.approx(0.0075) and s["mae_model"] == pytest.approx(0.03 / 4 + 0.0002 / 4)
    assert (s["share_model_better"], s["share_model_worse"], s["share_tie"]) == (0.25, 0.25, 0.5)
    lo, hi = s["intervals_95"]["mae_naive"]
    assert lo <= s["mae_naive"] <= hi and s["origins"] == 2


def test_backtest_runs_and_the_model_learns_the_lag():
    prices, market = synthetic()
    f = backtest.run(prices, market, test_days=56, step=7, refit_days=28)
    assert (f["fitted_on"] <= f["origin"]).all()
    assert (f["target_day"] > f["origin"]).all() and f["actual"].notna().all()
    s = backtest.summarise(f)
    # Prices here follow Brent ten days late, which the model can see and naive cannot.
    assert s["mae_model"] < s["mae_naive"]


def test_load_reads_prices_one_year_per_statement():
    from fuelmon import train

    class Client:
        def __init__(self):
            self.statements = []

        def sql(self, statement, parameters=None):
            self.statements.append((statement, parameters))
            if "DISTINCT year" in statement:
                return [["2025"], ["2026"]]
            if "prices_silver" in statement:
                y = parameters[0]["value"]
                return [[f"{y}-01-0{d}", "ΑΤΤΙΚΗΣ", "u95", "1.700"] for d in (1, 2)]
            if "brent" in statement:
                return [["2024-12-01", "80.0"]]
            return [["2024-12-01", "1.10"]]

    c = Client()
    prices, market = train.load(c)
    years = [p[0]["value"] for s, p in c.statements if p]
    assert years == ["2025", "2026"] and len(prices.index) >= 2
