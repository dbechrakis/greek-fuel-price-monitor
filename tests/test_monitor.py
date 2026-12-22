import datetime as dt
import json
from pathlib import Path

import pandas as pd

from fuelmon import monitor as mo
from fuelmon import store as st

ROOT = Path(__file__).resolve().parents[1]
SNAP = json.loads((ROOT / "tests/fixtures/snapshot.json").read_text(encoding="utf-8"))
D = dt.date(2026, 12, 10)
BACKTEST = {"by_horizon": {str(h): {"mae_model": 0.01} for h in range(1, 8)}}


def _page(report):
    return mo.render(SNAP, report, mo.STALE_DAYS, mo.MIN_SCORED_DAYS)[0]


def _scored(days, horizon=1, err=0.01, naive_err=0.02, end=D):
    rows = []
    for i in range(days):
        day = end - dt.timedelta(days=i)
        rows.append({"horizon": horizon, "target_day": day, "model": 1.8 + err, "naive": 1.8 + naive_err, "actual": 1.8})
    return pd.DataFrame(rows, columns=["horizon", "target_day", "model", "naive", "actual"])


def test_served_rows_keep_every_forecast_with_its_origin_and_version():
    rows = mo.served_rows(SNAP)
    assert len(rows) == 42
    assert {r[0] for r in rows} == {"2022-10-28"} and {r[7] for r in rows} == {"0"}
    assert sorted({r[1] for r in rows}) == list(range(1, 8))


def test_score_uses_only_target_days_in_the_window():
    inside = _scored(10, err=0.01)
    outside = _scored(5, err=0.50, end=D - dt.timedelta(days=mo.WINDOW_DAYS))  # first day just before the window
    later = _scored(1, err=0.50, end=D + dt.timedelta(days=1))                 # a target day after the data
    s = mo.score(pd.concat([inside, outside, later]), D)
    assert s["1"]["scored_days"] == 10
    assert abs(s["1"]["mae_model"] - 0.01) < 1e-9 and abs(s["1"]["mae_naive"] - 0.02) < 1e-9
    assert s["2"]["scored_days"] == 0 and s["2"]["mae_model"] is None


def test_alert_when_live_error_is_well_above_the_backtest():
    live = mo.score(_scored(mo.MIN_SCORED_DAYS, err=0.016), D)
    assert any("Horizon 1" in a for a in mo.check(live, BACKTEST, D, D))
    live = mo.score(_scored(mo.MIN_SCORED_DAYS, err=0.014), D)
    assert mo.check(live, BACKTEST, D, D) == []


def test_too_few_scored_days_never_alert():
    live = mo.score(_scored(mo.MIN_SCORED_DAYS - 1, err=0.10), D)
    assert mo.check(live, BACKTEST, D, D) == []


def test_stale_data_alerts():
    live = mo.score(_scored(0), D)
    assert mo.check(live, BACKTEST, D, D + dt.timedelta(days=mo.STALE_DAYS)) == []
    assert "more than 3" in mo.check(live, BACKTEST, D, D + dt.timedelta(days=mo.STALE_DAYS + 1))[0]


def test_page_escapes_text_and_shows_the_status(tmp_path):
    report = mo.build_report(SNAP, _scored(20, end=dt.date(2022, 10, 28)), dt.date(2022, 10, 29))
    report["margin_flags"] = [{"prefecture": "<script>x", "fuel": "u95", "relative_margin_window": 0.05,
                               "relative_margin_history": 0.01}]
    page = _page(report)
    assert "<script>x" not in page and "&lt;script&gt;x" in page
    assert " to ".join(report["margin_window"]) in page
    assert "No alert" in page and "within the rule" in page
    report["live"] = {h: {**v, "scored_days": 0} for h, v in report["live"].items()}
    assert "cannot fire yet" in _page(report)
    report["alerts"] = ["Horizon 1: too high."]
    assert "Alert." in _page(report)


def test_write_forecasts_merges_on_the_key():
    class C:
        def __init__(self):
            self.sql_calls, self.files = [], []

        def sql(self, s, p=None):
            self.sql_calls.append(s)
            return []

        def put_file(self, path, content):
            self.files.append((path, content))

    c = C()
    n = st.Store(c, run_id="r1").write_forecasts(mo.served_rows(SNAP))
    assert n == 42 and len(c.files) == 1 and "/forecasts/" in c.files[0][0]
    assert "forecasts_served" in c.sql_calls[0] and "t.origin = s.origin AND t.target_day = s.target_day" in c.sql_calls[0]


def test_main_report_writes_the_page_and_the_alerts(tmp_path, monkeypatch):
    snap = tmp_path / "s.json"
    snap.write_text(json.dumps(SNAP), encoding="utf-8")
    monkeypatch.setattr("fuelmon.databricks.Client.from_env", classmethod(lambda cls: None))
    monkeypatch.setattr(mo, "load_scored", lambda client: _scored(20, end=dt.date(2022, 10, 28)))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(mo, "RESULTS", ROOT / "results")
    assert mo.main(["report", "--snapshot", str(snap), "--out", str(tmp_path / "site")]) == 0
    r = json.loads((tmp_path / "site" / "monitor.json").read_text(encoding="utf-8"))
    assert r["live"]["1"]["scored_days"] == 20
    assert (tmp_path / "site" / "index.html").exists()
    assert "more than 3" in (tmp_path / "alerts.md").read_text(encoding="utf-8")  # the fixture is from 2022
