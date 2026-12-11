import json

import numpy as np
import pandas as pd

from fuelmon import margin as mg

MAINLAND = ["ΑΤΤΙΚΗΣ", "ΑΡΓΟΛΙΔΟΣ", "ΑΡΚΑΔΙΑΣ", "ΑΡΤΗΣ", "ΑΧΑΪΑΣ"]
ISLANDS = ["ΚΥΚΛΑΔΩΝ", "ΧΑΝΙΩΝ", "ΧΙΟΥ"]


def _panel(days=1300, extra=None, seed=0):
    """Pump prices with a common path, small noise and per prefecture offsets in EUR per litre with VAT."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2023-01-01", periods=days, freq="D")
    common = 1.8 + np.cumsum(rng.normal(0, 0.003, days))
    cols, data = [], []
    for p in MAINLAND + ISLANDS:
        for f in mg.FUELS:
            off = (extra or {}).get((p, f), lambda i: 0.0)
            cols.append((p, f))
            data.append(common + np.array([off(i) for i in range(days)]) + rng.normal(0, 0.002, days))
    return pd.DataFrame(np.array(data).T, idx, pd.MultiIndex.from_tuples(cols))


def _refinery(idx):
    return pd.DataFrame([{"day": d, "fuel": f, "vendor": "elpe", "value": 1100.0, "unit": "m3"}
                         for d in idx.date[::7] for f in ("u95", "diesel")])


def test_a_prefecture_that_rose_above_its_peers_is_flagged():
    n = 1300
    jump = lambda i: 0.06 if i >= n - 90 else 0.0  # 6 cents with VAT, about 4.8 before VAT
    r = mg.run(_panel(n, {("ΑΡΤΗΣ", "u95"): jump}), _refinery(pd.date_range("2023-01-01", periods=n)))
    f = r["flags"]["u95"]["ΑΡΤΗΣ"]
    assert f["high_vs_peers"] and f["high_vs_own_history"] and f["flagged"]
    assert [(x["prefecture"], x["fuel"]) for x in r["flagged"]] == [("ΑΡΤΗΣ", "u95")]


def test_always_high_is_not_flagged_because_it_did_not_rise_against_itself():
    r = mg.run(_panel(1300, {("ΑΡΤΗΣ", "diesel"): lambda i: 0.06}), _refinery(pd.date_range("2023-01-01", periods=1300)))
    f = r["flags"]["diesel"]["ΑΡΤΗΣ"]
    assert f["high_vs_peers"] and not f["high_vs_own_history"] and not f["flagged"]


def test_islands_are_compared_with_islands():
    n = 1300
    all_islands_dear = {(p, "u95"): (lambda i: 0.10) for p in ISLANDS}
    r = mg.run(_panel(n, all_islands_dear), _refinery(pd.date_range("2023-01-01", periods=n)))
    assert not any(r["flags"]["u95"][p]["high_vs_peers"] for p in ISLANDS)


def test_a_national_shift_such_as_a_subsidy_changes_no_flag():
    n = 1300
    base = _panel(n, {("ΑΡΤΗΣ", "u95"): lambda i: 0.06 if i >= n - 90 else 0.0})
    shifted = base.copy()
    shifted.iloc[-60:] -= 0.15  # a subsidy at every pump
    ref = _refinery(base.index)
    a, b = mg.run(base, ref), mg.run(shifted, ref)
    assert [x["prefecture"] for x in a["flagged"]] == [x["prefecture"] for x in b["flagged"]] == ["ΑΡΤΗΣ"]
    for p in MAINLAND:
        assert a["flags"]["u95"][p]["flagged"] == b["flags"]["u95"][p]["flagged"]


def test_too_few_days_never_flags():
    n = 1300
    panel = _panel(n, {("ΑΡΤΗΣ", "u95"): lambda i: 0.06 if i >= n - 90 else 0.0})
    panel.iloc[-90:-40, panel.columns.get_loc(("ΑΡΤΗΣ", "u95"))] = np.nan  # 40 window days left
    r = mg.run(panel, _refinery(panel.index))
    f = r["flags"]["u95"]["ΑΡΤΗΣ"]
    assert not f["enough_data"] and not f["flagged"]


def test_margin_level_is_pump_before_vat_minus_refinery():
    idx = pd.date_range("2025-01-01", periods=3)
    prices = pd.DataFrame({("ΑΤΤΙΚΗΣ", "u95"): [1.86, 1.86, 1.86]}, idx)
    lvl = mg.margin_level(prices, pd.Series([1.3, 1.3, 1.3], idx), "u95", ["ΑΤΤΙΚΗΣ"])
    assert np.allclose(lvl["ΑΤΤΙΚΗΣ"], 1.86 / 1.24 - 1.3)


def test_main_writes_the_result(tmp_path, monkeypatch):
    panel = _panel(1300)
    monkeypatch.setattr(mg, "load_inputs", lambda client: (panel, _refinery(panel.index)))
    monkeypatch.setattr("fuelmon.databricks.Client.from_env", classmethod(lambda cls: None))
    out = tmp_path / "m.json"
    assert mg.main(["--out", str(out)]) == 0
    r = json.loads(out.read_text(encoding="utf-8"))
    assert r["flagged"] == [] and r["rule"] == "VALIDATION.md entry 14"
    assert set(r["margin_level"]) == {"u95", "diesel"}
