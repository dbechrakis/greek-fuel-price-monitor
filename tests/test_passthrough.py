import datetime as dt
import json

import numpy as np
import pandas as pd
import pytest

from fuelmon import passthrough as pt


def _ecm(l_up, l_down, rise0=0.0, fall0=0.0):
    k = pt.LAGS_X + 1
    coef = np.zeros(1 + 2 * k + pt.LAGS_Y + 2)
    coef[1], coef[2] = rise0, fall0
    coef[1 + 2 * k + pt.LAGS_Y] = l_up
    coef[2 + 2 * k + pt.LAGS_Y] = l_down
    return pt.Ecm(coef)


def test_simulate_partial_adjustment_has_the_known_path():
    share = pt.simulate(_ecm(-0.2, -0.2), b=0.5, step=1.0)
    assert share[0] == 0.0
    assert share[1:6] == pytest.approx([1 - 0.8 ** h for h in range(1, 6)])
    assert pt.half_life(share) == 4  # 1 - 0.8**3 = 0.488, 1 - 0.8**4 = 0.590


def test_simulate_reads_the_sign_of_the_gap():
    ecm = _ecm(l_up=-0.5, l_down=-0.1)  # below the long run level it is pulled up fast
    up, down = pt.simulate(ecm, 1.0, 1.0), pt.simulate(ecm, 1.0, -1.0)
    assert up[1] == pytest.approx(0.5) and down[1] == pytest.approx(0.1)
    assert pt.summarise_response(ecm, 1.0)["asymmetry_day7"] > 0


def _synthetic(n, l_up, l_down, seed=1):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2019-01-01", periods=n, freq="D")
    x = 0.5 + np.cumsum(rng.normal(0, 0.01, n))
    y = np.empty(n)
    y[0] = 0.3 + 0.8 * x[0]
    for t in range(1, n):
        u = y[t - 1] - 0.3 - 0.8 * x[t - 1]
        y[t] = y[t - 1] + l_up * min(u, 0) + l_down * max(u, 0) + rng.normal(0, 0.002)
    return pd.Series(y, idx), pd.Series(x, idx)


def test_estimate_finds_rockets_and_feathers_in_data_built_with_them(monkeypatch):
    monkeypatch.setattr(pt, "REGIMES", {})
    y, x = _synthetic(1500, l_up=-0.4, l_down=-0.05)
    r = pt.estimate(y, x, main=True, bootstrap=200)
    assert r["long_run_b"] == pytest.approx(0.8, abs=0.05)
    assert r["cointegrated"]
    assert r["verdict"] == "rises pass through faster"
    assert r["intervals_95"]["asymmetry_day7"][0] > 0


def test_estimate_finds_no_asymmetry_in_symmetric_data(monkeypatch):
    monkeypatch.setattr(pt, "REGIMES", {})
    y, x = _synthetic(1500, l_up=-0.2, l_down=-0.2, seed=3)
    r = pt.estimate(y, x, main=True, bootstrap=200)
    lo, hi = r["intervals_95"]["asymmetry_day7"]
    assert lo < 0 < hi and r["verdict"] == "no asymmetry found at 7 days"


def test_adf_tells_a_random_walk_from_a_stationary_series():
    rng = np.random.default_rng(0)
    walk = np.cumsum(rng.normal(size=2000))
    ar = np.zeros(2000)
    for t in range(1, 2000):
        ar[t] = 0.5 * ar[t - 1] + rng.normal()
    ok = np.ones(2000, dtype=bool)
    assert pt.adf_t(walk, ok) > pt.ADF_CRITICAL_5
    assert pt.adf_t(ar, ok) < pt.ADF_CRITICAL_5


def test_regime_rows_and_rows_that_reach_back_into_them_are_left_out():
    idx = pd.date_range("2022-02-01", "2023-02-28", freq="D")
    keep = pt.regime_mask(idx)
    assert not keep[idx.get_loc(pd.Timestamp("2022-02-24"))] and keep[idx.get_loc(pd.Timestamp("2023-01-01"))]
    y = np.linspace(1, 2, len(idx))
    x = np.linspace(0.5, 1, len(idx))
    _, _, rows = pt.design(y, x, np.zeros(len(idx)), keep)
    first_after = idx[rows[rows > idx.get_loc(pd.Timestamp("2022-02-24"))][0]]
    assert first_after == pd.Timestamp("2023-01-01") + pd.Timedelta(days=max(pt.LAGS_X, pt.LAGS_Y + 1) + 1)
    assert pt.regime_mask(pd.date_range("2026-02-27", "2026-12-09"))[1:].sum() == 0  # open ended


def test_pump_series_needs_most_of_the_group():
    idx = pd.date_range("2025-01-01", periods=2)
    cols = pd.MultiIndex.from_tuples([(p, "u95") for p in "ABCDE"])
    prices = pd.DataFrame([[1.0, 2.0, 3.0, 4.0, 5.0], [1.0, np.nan, np.nan, 4.0, 5.0]], idx, cols)
    s = pt.pump_series(prices, "u95", list("ABCDE"))
    assert s.iloc[0] == 3.0 and np.isnan(s.iloc[1])  # 3 of 5 is below 80%


def test_refinery_series_means_vendors_carries_forward_and_converts_units():
    idx = pd.date_range("2025-01-01", periods=3)
    rows = pd.DataFrame({"day": ["2025-01-01", "2025-01-01", "2025-01-03"], "fuel": "u95",
                         "vendor": ["elpe", "motoroil", "elpe"], "value": [1000.0, 1100.0, 1200.0], "unit": "m3"})
    assert pt.refinery_series(rows, "u95", idx).tolist() == [1.05, 1.05, 1.2]
    lpg = rows.assign(fuel="autogas", unit="t")
    assert pt.refinery_series(lpg, "autogas", idx).tolist() == [1050.0, 1050.0, 1200.0]


def test_groups_split_the_prefectures():
    names = ["ΑΤΤΙΚΗΣ", "ΚΥΚΛΑΔΩΝ", "ΧΑΝΙΩΝ", "ΕΥΒΟΙΑΣ"]
    assert pt.group_members("islands", names) == ["ΚΥΚΛΑΔΩΝ", "ΧΑΝΙΩΝ"]
    assert pt.group_members("mainland", names) == ["ΑΤΤΙΚΗΣ", "ΕΥΒΟΙΑΣ"]
    assert len(pt.ISLANDS) == 13


def test_main_runs_end_to_end_on_built_data(tmp_path, monkeypatch):
    y, x = _synthetic(900, -0.3, -0.3, seed=5)
    idx = y.index
    prefs = ["ΑΤΤΙΚΗΣ", "ΚΥΚΛΑΔΩΝ"]
    cols = pd.MultiIndex.from_tuples([(p, f) for p in prefs for f in pt.FUELS])
    prices = pd.DataFrame(np.repeat(y.to_numpy()[:, None], len(cols), axis=1), idx, cols)
    brent = pd.Series(x.to_numpy() * pt.LITRES_PER_BARREL, idx)
    ref = pd.DataFrame([{"day": d, "fuel": f, "vendor": "elpe", "value": v * 1000, "unit": "t" if f == "autogas" else "m3"}
                        for d, v in zip(idx.date, x) for f in pt.FUELS])
    monkeypatch.setattr(pt, "load_inputs", lambda client: (prices, brent, ref))
    monkeypatch.setattr("fuelmon.databricks.Client.from_env", classmethod(lambda cls: None))
    out = tmp_path / "p.json"
    assert pt.main(["--out", str(out), "--bootstrap", "20"]) == 0
    r = json.loads(out.read_text(encoding="utf-8"))
    assert set(r["primary"]) == {"stage2 u95 national", "stage2 diesel national"}
    assert set(r["stage2"]["u95"]) == {"national", "mainland", "islands"}
    assert r["settings"]["regimes"]["2026"] == ["2026-02-28", None]
