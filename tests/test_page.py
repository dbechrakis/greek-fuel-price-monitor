import datetime as dt
import json
import re
from pathlib import Path

import pytest

from fuelmon import monitor as mo
from fuelmon import page as pg
from fuelmon.passthrough import ISLANDS
from fuelmon.prefectures import PREFECTURES

ROOT = Path(__file__).resolve().parents[1]
SNAP = json.loads((ROOT / "tests/fixtures/snapshot.json").read_text(encoding="utf-8"))
REPORT = {"generated_at": "2022-10-29T04:00:00+00:00", "data_last_day": "2022-10-28", "model_version": "0", "window": ["a", "b"],
          "live": {str(h): {"scored_days": 0, "forecasts": 0, "mae_model": None, "mae_naive": None} for h in range(1, 8)},
          "backtest_mae_model": {str(h): 0.01 * h for h in range(1, 8)}, "alerts": [], "margin_flags": [],
          "margin_window": ["a", "b"], "passthrough_primary": {"stage2 u95 national": "no asymmetry found at 7 days"}, "briefs": []}


def _snap(series):
    return {**SNAP, "data_last_day": "2022-10-28", "series": series}


def _fuel(*prices):
    days = ["2022-10-26", "2022-10-27", "2022-10-28"]
    return {"u95": {"history": [[d, p] for d, p in zip(days, prices, strict=True) if p is not None],
                    "forecast": [{"horizon": 1, "day": "2022-10-29", "price": 1.9, "naive": 1.9}]}}


def test_every_prefecture_has_its_own_tile():
    assert set(pg.TILES) == set(PREFECTURES)
    for part in (lambda t: t[0], lambda t: t[1], lambda t: t[2:]):
        assert len({part(t) for t in pg.TILES.values()}) == len(PREFECTURES)
    assert all(pg.TILES[p][2] in (0, 8) or pg.TILES[p][3] >= 7 for p in ISLANDS)


def test_the_headline_compares_only_prices_of_the_last_day():
    data = pg.page_data(_snap({"ΑΤΤΙΚΗΣ": _fuel(1.8, 1.8, 1.85), "ΚΥΚΛΑΔΩΝ": _fuel(2.1, None, 2.15),
                               "ΧΙΟΥ": _fuel(2.9, 2.9, None)}), REPORT)["fuels"]["u95"]
    assert data["headline"] == "Unleaded 95 costs 30 cents a litre more in the Cyclades than in Attica"
    assert data["prefectures"]["ΚΥΚΛΑΔΩΝ"]["prices"] == [2.1, None, 2.15] and data["median"] == 2.0


def test_the_figures_written_in_the_page_are_the_recorded_ones():
    b = json.loads((ROOT / "results/backtest.json").read_text(encoding="utf-8"))
    text = pg.TEMPLATE.read_text(encoding="utf-8")
    assert f"Over {b['origins']} weeks it missed by {b['mae_model'] * 100:.2f} cents" in text
    assert f"against {b['mae_naive'] * 100:.2f} for no change" in text
    low, high = b["intervals_95"]["mae_model_minus_naive"]
    assert low < 0 < high and b["model_beats_naive"] is False


def test_nothing_in_the_template_is_left_unfilled():
    page, data = pg.render(SNAP, REPORT, 3, 14)
    assert not re.search(r"\{\{\w+\}\}", page) and "Fewer than 14 days" in page
    assert json.loads(data.removeprefix("globalThis.DATA = ").rstrip(";\n"))["last_day"] == SNAP["data_last_day"]


def test_the_page_can_be_rebuilt_without_the_database(tmp_path, monkeypatch):
    def no_database(cls):
        pytest.fail("the page command must not open the database")
    monkeypatch.setattr("fuelmon.databricks.Client.from_env", classmethod(no_database))
    monkeypatch.setattr(mo, "RESULTS", ROOT / "results")
    (tmp_path / "s.json").write_text(json.dumps(SNAP), encoding="utf-8")
    (tmp_path / "m.json").write_text(json.dumps(REPORT), encoding="utf-8")
    assert mo.main(["page", "--snapshot", str(tmp_path / "s.json"), "--last-report", str(tmp_path / "m.json"),
                    "--briefs", str(tmp_path / "none.json"), "--out", str(tmp_path / "site")]) == 0
    r = json.loads((tmp_path / "site/monitor.json").read_text(encoding="utf-8"))
    assert r["generated_at"] == REPORT["generated_at"] and "more than 3" in r["alerts"][0]
    assert r["margin_flags"] == json.loads((ROOT / "results/margin.json").read_text(encoding="utf-8"))["flagged"]
    assert (tmp_path / "site/data.js").exists() and dt.date.fromisoformat(r["margin_window"][1])
