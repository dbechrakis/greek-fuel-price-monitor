import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from fuelmon import island_vat as iv
from fuelmon.passthrough import ISLANDS
from fuelmon.prefectures import PREFECTURES


def _prices(true: float, noise=0.0005, seed=0) -> pd.DataFrame:
    """Log prices with one national path, a drift shared by the islands and a cut that is passed on in part."""
    rng = np.random.default_rng(seed)
    days = pd.date_range("2025-10-01", "2026-02-27")
    national = 0.6 + np.cumsum(rng.normal(0, 0.002, len(days)))
    island = np.linspace(0, -0.02, len(days))
    out = {}
    for p in PREFECTURES:
        cut = true * iv.DOSE.get(p, 0) * iv.FULL_CUT * (days >= pd.Timestamp(iv.START))
        out[p] = national + (island if p in ISLANDS else 0) + rng.normal(0, 0.1) + cut + rng.normal(0, noise, len(days))
    return pd.DataFrame(out, index=days)


def test_doses_come_from_the_census_and_the_list_has_19_islands():
    assert sum(len(new) for new, _ in iv.RESIDENTS.values()) == 19
    assert iv.DOSE["ΣΑΜΟΥ"] == pytest.approx(10186 / 42828)
    assert set(iv.DOSE) <= set(PREFECTURES)


@pytest.mark.parametrize("true", [0.0, 0.5, 1.0])
def test_the_planted_pass_through_is_found_whatever_the_islands_drift(true):
    assert iv.pass_through(iv.change(_prices(true), iv.START)) == pytest.approx(true, abs=0.12)


def test_exact_range_holds_the_truth_and_no_effect_is_told_apart():
    full, none = (iv.exact(iv.change(_prices(t, seed=3), iv.START)) for t in (1.0, 0.0))
    assert full["assignments"] == 13 * 12 * 11 * 10
    assert full["low"] <= 1.0 <= full["high"] and full["p_no_effect"] < 0.10
    assert none["low"] <= 0.0 <= none["high"]


def test_windows_leave_out_the_first_week_and_need_half_their_days():
    days = pd.date_range("2025-12-01", "2026-02-10")
    prices = pd.DataFrame({"A": np.where(days < "2026-01-01", 1.0, np.where(days < "2026-01-08", 99.0, 2.0)), "B": np.nan}, index=days)
    prices.loc["2026-01-20":, "B"] = 1.0
    assert iv.change(prices, iv.START).to_dict() == {"A": 1.0}


def test_a_fall_before_the_cut_is_caught_by_the_checks_added_later():
    prices = _prices(0.0)
    for p, dose in iv.DOSE.items():  # the islands get cheaper on 18 December, two weeks too early
        prices.loc["2025-12-18":, p] += dose * iv.FULL_CUT
    checks = iv.after_the_fact(prices)
    assert iv.pass_through(iv.change(prices, iv.START)) == pytest.approx(0.5, abs=0.12)
    assert checks["windows_of_7_days"]["pass_through"] == pytest.approx(0, abs=0.15)
    assert checks["late_december_before_the_cut"]["pass_through"] == pytest.approx(1, abs=0.15)


def test_fake_starts_never_touch_the_cut():
    starts = [dt.date.fromisoformat(d) for d in iv.fake_starts(_prices(1.0))]
    assert starts and max(s + dt.timedelta(days=iv.SETTLE + iv.WINDOW) for s in starts) <= iv.START


@pytest.mark.skipif(not iv.OUT.exists(), reason="no result yet")
def test_the_committed_result_follows_from_the_committed_prices():
    assert iv.main(["--check"]) == 0


@pytest.mark.skipif(not iv.OUT.exists(), reason="no result yet")
def test_the_readme_quotes_the_result():
    readme = Path("README.md").read_text(encoding="utf-8")
    u95 = json.loads(iv.OUT.read_text(encoding="utf-8"))["fuels"]["u95"]
    checks = u95["after_the_fact"]
    assert f"{u95['pass_through']:.0%} of the cut" in readme
    assert f"{checks['windows_of_7_days']['pass_through']:.0%} and {checks['windows_of_14_days']['pass_through']:.0%}" in readme
