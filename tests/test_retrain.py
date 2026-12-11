import datetime as dt

import numpy as np
import pandas as pd

from fuelmon import backtest, baselines, model, retrain, snapshot
from fuelmon.features import Causal
from test_forecast import perturb_after, synthetic


def _scores(champ, cand):
    return {"champion": {"mae": float(np.mean(champ)), "weekly_mae": champ},
            "challenger": {"mae": float(np.mean(cand)), "weekly_mae": cand}}


def test_window_is_four_weeks_whose_targets_all_have_a_price():
    prices, _ = synthetic()
    o = retrain.window_origins(prices)
    assert len(o) == retrain.WINDOW_WEEKS and (o[1] - o[0]).days == 7
    assert o[-1] + pd.Timedelta(days=7) == prices.index[-1]


def test_promote_only_with_lower_mae_and_three_better_weeks():
    assert retrain.decide(_scores([2, 2, 2, 2], [1, 1, 1, 3]), True)["promote"] == "challenger"
    # Lower overall but better in only 2 weeks.
    assert retrain.decide(_scores([2, 2, 2, 2], [1, 1, 2.5, 2.5]), True)["promote"] is None
    # Better in 3 weeks but higher overall.
    assert retrain.decide(_scores([2, 2, 2, 2], [1.9, 1.9, 1.9, 5]), True)["promote"] is None


def test_the_lowest_passing_candidate_wins():
    s = _scores([2, 2, 2, 2], [1.5, 1.5, 1.5, 1.5])
    s["ets"] = {"mae": 1.2, "weekly_mae": [1.2, 1.2, 1.2, 1.2]}
    assert retrain.decide(s, True)["promote"] == "ets"


def test_no_promotion_when_the_champion_saw_the_window():
    d = retrain.decide(_scores([2, 2, 2, 2], [1, 1, 1, 1]), False)
    assert d["promote"] is None and "fair" in d["reason"]


def test_challenger_never_sees_the_window():
    prices, market = synthetic()
    cutoff = retrain.window_origins(prices)[0]
    a = model.fit(backtest.training_rows(Causal(prices, market), prices, cutoff))
    p2, m2 = perturb_after(prices, market, cutoff)
    b = model.fit(backtest.training_rows(Causal(p2, m2), p2, cutoff))
    rows = Causal(prices, market).at(cutoff)
    assert np.allclose(model.predict(a, rows), model.predict(b, rows))


def test_run_compares_champion_challenger_and_ets():
    prices, market = synthetic()
    c = Causal(prices, market)
    early = prices.index[200]
    champion = model.fit(backtest.training_rows(c, prices, early))
    result, candidates = retrain.run(prices, market, champion, early.date())
    assert set(result["scores"]) == {"champion", "challenger", "ets"}
    assert result["champion_comparable"] and result["challenger_trained_to"] == result["window_origins"][0]
    assert all(len(s["weekly_mae"]) == retrain.WINDOW_WEEKS for s in result["scores"].values())
    late, _ = retrain.run(prices, market, champion, prices.index[-1].date())
    assert not late["champion_comparable"] and late["promote"] is None


def test_an_ets_champion_serves_the_ets_forecast():
    prices, market = synthetic()
    c = Causal(prices, market)
    origin = prices.index[-1]
    rows = c.at(origin)
    assert np.allclose(model.forecast(model.EtsForecaster(), c, rows, origin), baselines.ets(c, rows, origin))
    snap = snapshot.build(prices, market, model.EtsForecaster(), {"name": "x", "alias": "champion", "version": "2"},
                          now=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc))
    first = next(iter(snap["series"].values()))["u95"]["forecast"][0]
    assert first["price"] == round(float(baselines.ets(c, rows, origin)[0]), 3)
