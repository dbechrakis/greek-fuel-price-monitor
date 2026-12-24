"""The stored tables and the model registry, on real files in a temporary folder."""

import datetime as dt
import hashlib
from decimal import Decimal

import pytest

from fuelmon import registry
from fuelmon.model import EtsForecaster
from fuelmon.store import Database, Store, StoreError

D1, D2, FEB = dt.date(2026, 12, 9), dt.date(2026, 12, 10), dt.date(2026, 2, 1)


def price(day, value, fuel="u95", prefecture="ΑΤΤΙΚΗΣ", sha="h"):
    return {"day": day, "prefecture": prefecture, "fuel": fuel, "price": None if value is None else Decimal(value),
            "pdf_sha256": sha, "source_url": "u"}


def run(day, status, errors=()):
    return {"day": day, "pdf_sha256": None, "source_url": "u", "status": status, "errors": list(errors), "warnings": []}


def files(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


def prices(root):
    return Database.open(root).sql("SELECT day, prefecture, fuel, price, run_id FROM fuel.prices_silver ORDER BY ALL")


def test_prices_survive_a_reopen_and_empty_cells_are_dropped(tmp_path):
    n = Store(Database.open(tmp_path), "r1").write_prices([price(D1, "1.857"), price(D1, None, "super"), price(FEB, "1.700")])
    assert n == 2
    assert prices(tmp_path) == [(FEB, "ΑΤΤΙΚΗΣ", "u95", Decimal("1.700"), "r1"), (D1, "ΑΤΤΙΚΗΣ", "u95", Decimal("1.857"), "r1")]
    assert set(files(tmp_path)) == {"prices_silver/2026-02.parquet", "prices_silver/2026-12.parquet"}


def test_loading_a_day_twice_keeps_one_row_and_the_new_price(tmp_path):
    Store(Database.open(tmp_path), "r1").write_prices([price(D1, "1.857"), price(D1, "2.1", "u100")])
    Store(Database.open(tmp_path), "r2").write_prices([price(D1, "1.858"), price(D1, "2.1", "u100")])
    # Only the price that changed carries the second load's id.
    assert [(r[2], r[3], r[4]) for r in prices(tmp_path)] == [("u100", Decimal("2.100"), "r1"), ("u95", Decimal("1.858"), "r2")]


def test_a_load_that_changes_nothing_leaves_every_file_as_it_was(tmp_path):
    points = [(dt.date(2025, 12, 31), Decimal("70.1")), (dt.date(2026, 1, 2), Decimal("71"))]
    Store(Database.open(tmp_path), "r1").write_series("brent_daily", points)
    before = files(tmp_path)
    assert set(before) == {"brent_daily/2025.parquet", "brent_daily/2026.parquet"}
    Store(Database.open(tmp_path), "r2").write_series("brent_daily", points)
    assert files(tmp_path) == before
    Store(Database.open(tmp_path), "r3").write_series("brent_daily", [*points, (dt.date(2026, 1, 3), Decimal("72"))])
    after = files(tmp_path)
    assert after["brent_daily/2025.parquet"] == before["brent_daily/2025.parquet"]
    assert after["brent_daily/2026.parquet"] != before["brent_daily/2026.parquet"]


def test_the_same_key_twice_in_one_load_is_refused_and_writes_nothing(tmp_path):
    s = Store(Database.open(tmp_path), "r1")
    s.write_prices([price(D1, "1.857")])
    before = files(tmp_path)
    s = Store(Database.open(tmp_path), "r2")
    with pytest.raises(StoreError, match="two rows for 2026-12-09 ΑΤΤΙΚΗΣ u95"):
        s.write_prices([price(D1, "1.9"), price(D1, "1.8")])
    assert files(tmp_path) == before


def test_runs_are_added_and_the_last_good_day_ignores_failures(tmp_path):
    s = Store(Database.open(tmp_path), "r1")
    assert s.last_ok_day() is None
    s.write_runs([run(D1, "ok"), run(D2, "invalid", ['a "quoted", text\nover two lines', "ΑΤΤΙΚΗΣ"])])
    s = Store(Database.open(tmp_path), "r2")
    s.write_runs([run(D2, "invalid")])
    assert s.last_ok_day() == D1
    rows = Database.open(tmp_path).sql("SELECT errors, pdf_sha256 FROM fuel.bulletin_runs WHERE day = $d ORDER BY run_id", {"d": D2})
    assert len(rows) == 2 and "over two lines" in rows[0][0] and "ΑΤΤΙΚΗΣ" in rows[0][0] and rows[0][1] is None


def test_prices_before_gives_the_latest_earlier_day(tmp_path):
    s = Store(Database.open(tmp_path), "r1")
    assert s.prices_before(D1) == (None, {})
    s.write_prices([price(FEB, "1.700"), price(D1, "1.857"), price(D2, "1.9")])
    assert s.prices_before(D2) == (D1, {"ΑΤΤΙΚΗΣ": {"u95": Decimal("1.857")}})


def test_unknown_series_and_sources_are_refused(tmp_path):
    s = Store(Database.open(tmp_path))
    with pytest.raises(ValueError):
        s.write_series("prices_silver", [(D1, Decimal(1))])
    with pytest.raises(ValueError):
        s.write_refinery([], "elsewhere")


def test_a_missing_store_or_a_broken_file_is_an_error_and_not_an_empty_table(tmp_path):
    with pytest.raises(StoreError, match="no store folder"):
        Database.open(tmp_path / "nothing")
    (tmp_path / "brent_daily").mkdir()
    (tmp_path / "brent_daily" / "2026.parquet").write_bytes(b"not parquet")
    with pytest.raises(StoreError, match="cannot be read"):
        Database.open(tmp_path)


def test_ingest_writes_a_summary_when_the_store_is_missing(tmp_path, monkeypatch):
    from fuelmon import ingest
    monkeypatch.setenv("FUEL_STORE", str(tmp_path / "nothing"))
    summary = tmp_path / "s.md"
    with pytest.raises(StoreError):
        ingest.main(["--summary", str(summary), "daily"])
    assert "Could not open the stored tables" in summary.read_text(encoding="utf-8")


def test_the_days_the_fallback_tries_are_the_failed_ones_without_prices(tmp_path):
    from fuelmon.fallback import failed_days
    s = Store(Database.open(tmp_path), "r1")
    s.write_runs([run(FEB, "parse_failed"), run(D1, "parse_failed"), run(D2, "ok")])
    s.write_prices([price(D2, "1.9")])
    Store(s.db, "r2").write_runs([run(D1, "ok")])
    assert failed_days(s.db) == [FEB]


def test_the_monitor_scores_a_served_forecast_against_the_stored_price(tmp_path):
    from fuelmon.monitor import load_scored
    today = dt.date.today()
    s = Store(Database.open(tmp_path), "r1")
    s.write_forecasts([[today - dt.timedelta(days=2), h, today + dt.timedelta(days=h - 2), "ΑΤΤΙΚΗΣ", "u95", 1.85, 1.86, "1"]
                       for h in (1, 2)])
    s.write_prices([price(today - dt.timedelta(days=1), "1.857")])
    df = load_scored(s.db)
    assert df.to_dict("records") == [{"horizon": 1, "target_day": today - dt.timedelta(days=1),
                                      "model": 1.85, "naive": 1.86, "actual": 1.857}]


def test_registry_keeps_versions_and_moves_the_champion_only_on_promotion(tmp_path):
    with pytest.raises(registry.RegistryError, match="no champion"):
        registry.champion(tmp_path)
    assert registry.register(tmp_path, EtsForecaster(), "ets", "2026-12-09", {"mae": 0.01}, promote=False) == "1"
    assert registry.champion(tmp_path).version == "1"  # the first one, because there was none
    assert registry.register(tmp_path, EtsForecaster(), "ets", "2026-12-16", {}, promote=False) == "2"
    assert registry.champion(tmp_path).version == "1"
    assert registry.register(tmp_path, EtsForecaster(), "ets", "2026-12-23", {}, promote=True) == "3"
    c = registry.champion(tmp_path)
    assert (c.version, c.kind, c.trained_to, c.fitted.kind) == ("3", "ets", dt.date(2026, 12, 23), "ets")


def test_a_model_file_that_was_changed_is_not_loaded(tmp_path):
    registry.register(tmp_path, EtsForecaster(), "ets", "2026-12-09", {}, promote=True)
    (tmp_path / "models" / "price_forecast-1.joblib").write_bytes(b"something else")
    with pytest.raises(registry.RegistryError, match="not the file"):
        registry.champion(tmp_path)
