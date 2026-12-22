import datetime as dt
import json
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from fuelmon import ingest, listing, market

FIXTURES = Path(__file__).parent / "fixtures" / "bulletins"
D_2025 = dt.date(2025, 6, 11)
D_2026 = dt.date(2026, 12, 9)


class FakeStore:
    def __init__(self, before=(None, {})):
        self.before = before
        self.prices, self.runs = [], []

    def prices_before(self, day):
        return self.before

    def write_prices(self, records):
        self.prices.extend(records)
        return sum(1 for r in records if r["price"] is not None)

    def write_runs(self, runs):
        self.runs.extend(runs)


def available_and_cache(tmp_path, files):
    """Bulletins whose PDFs are already in the cache, so nothing is downloaded."""
    available = {}
    for day, name in files.items():
        shutil.copy(FIXTURES / name, tmp_path / f"{day.isoformat()}.pdf")
        available[day] = listing.Bulletin(day, "ANA_NOMO", name, f"https://example/{name}")
    return available


def no_fetch(url):
    raise AssertionError("must not download")


def test_good_days_are_written_with_their_hash(tmp_path):
    available = available_and_cache(tmp_path, {D_2025: "IMERISIO_DELTIO_ANA_NOMO_11_06_2025.pdf"})
    store = FakeStore()
    out = ingest.process([D_2025], available, store, tmp_path, stop_on_failure=True, fetcher=no_fetch)
    assert out.ok == [D_2025] and not out.failed
    assert len(store.prices) == 51 * 4 and len(store.runs) == 1
    assert store.runs[0]["status"] == "ok" and len(store.runs[0]["pdf_sha256"]) == 64


def test_daily_stops_at_the_first_failure_and_writes_nothing_from_it(tmp_path):
    # The 2026 bulletin claims 2026-12-09, so filing it under 2026-12-10 fails the date check.
    bad_day = dt.date(2026, 12, 10)
    available = available_and_cache(tmp_path, {
        D_2025: "IMERISIO_DELTIO_ANA_NOMO_11_06_2025.pdf",
        bad_day: "IMERISIO_DELTIO_ANA_NOMO_09_12_2026.pdf",
    })
    store = FakeStore()
    out = ingest.process([D_2025, bad_day], available, store, tmp_path, stop_on_failure=True, fetcher=no_fetch)
    assert out.stopped_at == bad_day and list(out.failed) == ["2026-12-10"]
    assert {r["day"] for r in store.prices} == {D_2025}
    assert [r["status"] for r in store.runs] == ["ok", "invalid"]


def test_backfill_skips_a_failed_day_and_goes_on(tmp_path):
    bad_day = dt.date(2026, 12, 8)
    available = available_and_cache(tmp_path, {
        bad_day: "IMERISIO_DELTIO_ANA_NOMO_11_06_2025.pdf",  # wrong date inside
        D_2026: "IMERISIO_DELTIO_ANA_NOMO_09_12_2026.pdf",
    })
    store = FakeStore()
    out = ingest.process([bad_day, D_2026], available, store, tmp_path, stop_on_failure=False, fetcher=no_fetch)
    assert out.ok == [D_2026] and list(out.failed) == ["2026-12-08"] and out.stopped_at is None
    assert {r["day"] for r in store.prices} == {D_2026}


def test_day_over_day_check_uses_the_stored_previous_day(tmp_path):
    available = available_and_cache(tmp_path, {D_2026: "IMERISIO_DELTIO_ANA_NOMO_09_12_2026.pdf"})
    # A stored Attica diesel 40 cents below today's is an error.
    store = FakeStore(before=(dt.date(2026, 12, 8), {"ΑΤΤΙΚΗΣ": {"diesel": Decimal("1.457")}}))
    out = ingest.process([D_2026], available, store, tmp_path, stop_on_failure=True, fetcher=no_fetch)
    assert "2026-12-09" in out.failed and "moved" in out.failed["2026-12-09"][0]
    assert store.prices == []


def test_parse_failure_is_recorded(tmp_path):
    (tmp_path / "2026-12-09.pdf").write_bytes(b"%PDF-1.4 not really a pdf")
    available = {D_2026: listing.Bulletin(D_2026, "ANA_NOMO", "x.pdf", "https://example/x.pdf")}
    store = FakeStore()
    out = ingest.process([D_2026], available, store, tmp_path, stop_on_failure=True, fetcher=no_fetch)
    assert store.runs[0]["status"] == "parse_failed" and "not a readable PDF" in out.failed["2026-12-09"][0]


def day_range(first, n):
    return [first + dt.timedelta(days=i) for i in range(n)]


def test_an_outage_longer_than_one_run_loses_no_day():
    last_ok = dt.date(2026, 12, 10)
    missing = day_range(dt.date(2026, 12, 11), 33)
    loaded = []
    while True:
        days, waiting = ingest.daily_days(missing, last_ok)
        if not days:
            break
        assert len(days) <= ingest.MAX_DAILY_DAYS
        assert days + waiting == [d for d in missing if d > last_ok]
        loaded += days
        last_ok = days[-1]  # what store.last_ok_day() returns once the run has written them
    assert loaded == missing


def test_the_first_run_ever_loads_only_the_newest_day():
    days = day_range(dt.date(2026, 12, 1), 20)
    assert ingest.daily_days(days, None) == (days[-1:], [])
    assert ingest.daily_days([], None) == ([], [])


def test_the_daily_command_loads_the_oldest_days_and_reports_the_rest(monkeypatch, tmp_path):
    missing = day_range(dt.date(2026, 12, 11), 16)
    asked = []

    class DailyStore(FakeStore):
        run_id = "r1"

        def ensure_tables(self):
            pass

        def last_ok_day(self):
            return dt.date(2026, 12, 10)

        def last_refinery_day(self):
            return self.refinery_day

    def refinery_down(store, source):
        raise TimeoutError("The read operation timed out")

    def process(days, *args, **kwargs):
        asked.extend(days)
        return ingest.Outcome(ok=list(days))
    monkeypatch.setattr(ingest.Client, "from_env", lambda: None)
    monkeypatch.setattr(ingest, "Store", lambda client: DailyStore())
    monkeypatch.setattr(ingest.download, "bulletins_by_day", lambda: dict.fromkeys(missing))
    monkeypatch.setattr(ingest, "load_market", lambda store: "market")
    monkeypatch.setattr(ingest, "load_refinery", refinery_down)
    monkeypatch.setattr(ingest, "process", process)
    summary, result = tmp_path / "s.md", tmp_path / "r.json"
    # The refinery backend is down in both runs. The bulletins load either way, and the run fails only when the stored
    # refinery prices are old enough for posts to be lost.
    DailyStore.refinery_day = dt.date.today()
    assert ingest.main(["--summary", str(summary), "--result", str(result), "daily"]) == 0
    assert asked == missing[:14]
    assert "Refinery prices not loaded" in summary.read_text(encoding="utf-8")
    DailyStore.refinery_day = dt.date.today() - dt.timedelta(days=ingest.REFINERY_GAP_DAYS + 1)
    assert ingest.main(["--summary", str(summary), "--result", str(result), "daily"]) == 1
    assert asked == missing[:14] * 2
    assert "2 days, 2026-12-25 to 2026-12-26" in summary.read_text(encoding="utf-8")
    assert json.loads(result.read_text(encoding="utf-8"))["days_waiting"] == ["2026-12-25", "2026-12-26"]


def test_summary_says_where_it_stopped():
    out = ingest.Outcome(ok=[D_2025], failed={"2026-12-10": ["bulletin says 2026-12-09"]}, stopped_at=dt.date(2026, 12, 10))
    text = ingest.summary_markdown("daily", out, "Brent 1 days", "r1")
    assert "Stopped at 2026-12-10" in text and "bulletin says" in text


FRED = b"observation_date,DCOILBRENTEU\n2016-12-30,56.8\n2017-01-02,\n2017-01-03,55.05\n2017-01-04,.\n"
ECB = b"KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\nEXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2017-01-02,1.0465\n"


def test_fred_drops_holidays_and_days_before_start():
    assert market.parse_fred(FRED) == [(dt.date(2017, 1, 3), Decimal("55.05"))]


def test_ecb_parses_reference_rate():
    assert market.parse_ecb(ECB) == [(dt.date(2017, 1, 2), Decimal("1.0465"))]


def test_market_rejects_a_changed_header_and_impossible_values():
    with pytest.raises(market.MarketDataError, match="header"):
        market.parse_fred(b"DATE,VALUE\n2017-01-03,55\n")
    with pytest.raises(market.MarketDataError, match="outside"):
        market.parse_fred(b"observation_date,DCOILBRENTEU\n2017-01-03,5505\n")
    with pytest.raises(market.MarketDataError, match="outside"):
        market.parse_ecb(ECB.replace(b"1.0465", b"104.65"))


def test_reference_is_each_cells_last_accepted_price_within_a_week():
    ref = {}
    ingest._remember(ref, dt.date(2025, 7, 27), {"ΡΕΘΥΜΝΗΣ": {"autogas": Decimal("0.90"), "u95": Decimal("1.80")}})
    ingest._remember(ref, dt.date(2025, 7, 28), {"ΡΕΘΥΜΝΗΣ": {"autogas": None, "u95": Decimal("1.81")}})
    prev = ingest._previous(ref, dt.date(2025, 7, 29))
    # The dropped autogas cell of 07-28 does not replace the accepted price of 07-27.
    assert prev.prices["ΡΕΘΥΜΝΗΣ"] == {"autogas": Decimal("0.90"), "u95": Decimal("1.81")}
    assert ingest._previous(ref, dt.date(2025, 8, 4)).prices["ΡΕΘΥΜΝΗΣ"] == {"u95": Decimal("1.81")}
    assert ingest._previous(ref, dt.date(2025, 8, 20)) is None


class CountingStore(FakeStore):
    def __init__(self, before):
        super().__init__(before)
        self.asked = []

    def prices_before(self, day):
        self.asked.append(day)
        return self.before


def test_a_gap_in_the_requested_days_reloads_the_stored_reference(tmp_path):
    later = dt.date(2026, 12, 9)
    available = available_and_cache(tmp_path, {
        D_2025: "IMERISIO_DELTIO_ANA_NOMO_11_06_2025.pdf",
        later: "IMERISIO_DELTIO_ANA_NOMO_09_12_2026.pdf",
    })
    # The stored day before 2026-12-09 has Attica diesel 40 cents lower: the jump must be caught.
    store = CountingStore(before=(dt.date(2026, 12, 8), {"ΑΤΤΙΚΗΣ": {"diesel": Decimal("1.457")}}))
    out = ingest.process([D_2025, later], available, store, tmp_path, stop_on_failure=False, fetcher=no_fetch)
    assert store.asked == [D_2025, later]
    assert "2026-12-09" in out.failed and "moved" in out.failed["2026-12-09"][0]


MIRROR = b"Date,Price\n2016-12-30,56.82\n2017-01-03,55.05\n"


def test_brent_retries_fred_then_reads_the_mirror():
    calls, slept = [], []

    def fetcher(url):
        calls.append(url)
        if url == market.FRED_BRENT:
            raise TimeoutError("The read operation timed out")
        return MIRROR
    series, source = market.brent(fetcher, sleep=slept.append)
    assert series == [(dt.date(2017, 1, 3), Decimal("55.05"))]
    assert calls == [market.FRED_BRENT] * 3 + [market.BRENT_MIRROR] and slept == [15.0, 15.0]
    assert source.startswith("the GitHub mirror, as FRED failed 3 times, last TimeoutError")


def test_brent_uses_fred_when_it_answers_on_a_retry():
    answers = iter([TimeoutError("slow"), FRED])

    def fetcher(url):
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a
    series, source = market.brent(fetcher, sleep=lambda s: None)
    assert source == "FRED" and series == [(dt.date(2017, 1, 3), Decimal("55.05"))]


def test_brent_fails_with_both_reasons_when_the_mirror_fails_too():
    def fetcher(url):
        if url == market.FRED_BRENT:
            raise TimeoutError("slow")
        return b"DATE,VALUE\n"
    with pytest.raises(market.MarketDataError, match="FRED failed 3 times.*mirror failed"):
        market.brent(fetcher, sleep=lambda s: None)


def test_the_summary_names_the_mirror(monkeypatch):
    class SeriesStore:
        def write_series(self, table, unit, name, series):
            pass
    monkeypatch.setattr(market, "brent", lambda: ([(D_2026, Decimal("70"))], "the GitHub mirror, as FRED failed"))
    monkeypatch.setattr(market, "eurusd", lambda: [(D_2026, Decimal("1.05"))])
    line = ingest.load_market(SeriesStore())
    assert "Brent 1 days to 2026-12-09 from the GitHub mirror" in line


def test_a_market_source_that_times_out_does_not_stop_the_load(monkeypatch):
    class SeriesStore:
        def __init__(self):
            self.written = []

        def write_series(self, table, unit, name, series):
            self.written.append(table)

    def timeout():
        raise TimeoutError("The read operation timed out")
    monkeypatch.setattr(market, "brent", timeout)
    monkeypatch.setattr(market, "eurusd", lambda: [(D_2026, Decimal("1.05"))])
    store = SeriesStore()
    line = ingest.load_market(store)
    assert store.written == ["eurusd_daily"]
    assert "Brent not loaded" in line and "TimeoutError" in line and "EUR/USD 1 days to 2026-12-09" in line
