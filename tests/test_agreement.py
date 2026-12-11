import datetime as dt
import json
from decimal import Decimal

from fuelmon import agreement, download, listing

D1, D2 = dt.date(2025, 6, 11), dt.date(2025, 6, 12)


def test_read_imedd_maps_names_and_columns(tmp_path):
    f = tmp_path / "imedd.csv"
    f.write_text(
        "date,prefecture,Αμόλυβδη 95,Αμόλυβδη 100,Diesel Κίνησης,Autogas,Diesel Θέρμανσης,Super\n"
        "2025-06-11,ΝΟΜΟΣ ΑΤΤΙΚΗΣ,1.708,1.932,1.454,0.844,,\n"
        "2025-06-11,ΝΟΜΟΣ ΧΙΟΥ 98,1.9,2.0,1.1,1.0,,\n",
        encoding="utf-8",
    )
    prices, bad = agreement.read_imedd(f)
    assert prices[(D1, "ΑΤΤΙΚΗΣ", "autogas")] == Decimal("0.844")
    assert prices[(D1, "ΑΤΤΙΚΗΣ", "diesel")] == Decimal("1.454")
    assert (D1, "ΑΤΤΙΚΗΣ", "heating") not in prices
    assert sum(bad.values()) == 1  # the name with a stray number is counted, not used


def test_compare_counts_only_cells_both_report():
    ours = {(D1, "Α", "u95"): Decimal("1.700"), (D1, "Α", "diesel"): Decimal("1.400"), (D1, "Β", "u95"): Decimal("1.8")}
    theirs = {(D1, "Α", "u95"): Decimal("1.700"), (D1, "Α", "diesel"): Decimal("1.500"), (D2, "Α", "u95"): Decimal("1.7")}
    r = agreement.compare(ours, theirs, {D1})
    assert r["cells_compared"] == 2 and r["cells_equal"] == 1 and r["agreement_rate"] == 0.5
    assert r["only_ours"] == 1 and r["only_imedd"] == 0  # D2 is outside the sample
    assert r["disagreements"][0]["fuel"] == "diesel"


def test_sample_days_is_fixed_by_the_rule():
    days = agreement.sample_days(dt.date(2022, 7, 11), dt.date(2022, 8, 1), 10)
    assert days == [dt.date(2022, 7, 11), dt.date(2022, 7, 21), dt.date(2022, 7, 31)]


def test_download_cache_writes_once_and_rejects_html(tmp_path):
    calls = []

    def fetcher(url):
        calls.append(url)
        return b"%PDF-1.4" if url.endswith("ok.pdf") else b"<html>"

    b = listing.Bulletin(D1, "ANA_NOMO", "ok.pdf", "https://x/ok.pdf")
    p1 = download.cached(b, tmp_path, fetcher, pause=0)
    p2 = download.cached(b, tmp_path, fetcher, pause=0)
    assert p1 == p2 and p1.read_bytes() == b"%PDF-1.4" and len(calls) == 1

    bad = listing.Bulletin(D2, "ANA_NOMO", "bad.pdf", "https://x/bad.pdf")
    try:
        download.cached(bad, tmp_path, fetcher, pause=0)
    except ValueError:
        pass
    else:
        raise AssertionError("HTML must not be cached as a PDF")
    assert not (tmp_path / f"{D2}.pdf").exists()


def test_stored_prices_reads_one_year_per_statement_within_the_range():
    class FakeClient:
        def __init__(self):
            self.params = []

        def sql(self, statement, parameters=None):
            assert "prices_silver" in statement and "price IS NOT NULL" in statement
            self.params.append({p["name"]: p["value"] for p in parameters})
            return [[f"{self.params[-1]['y']}-07-11", "ΑΤΤΙΚΗΣ", "u95", "1.7"]]

    c = FakeClient()
    got = agreement.stored_prices(c, dt.date(2022, 7, 11), dt.date(2024, 1, 5))
    assert [p["y"] for p in c.params] == ["2022", "2023", "2024"]
    assert all(p["first"] == "2022-07-11" and p["last"] == "2024-01-05" for p in c.params)
    assert got[(dt.date(2023, 7, 11), "ΑΤΤΙΚΗΣ", "u95")] == Decimal("1.700")


def test_full_run_compares_only_days_both_sources_have():
    d0, d3 = dt.date(2022, 7, 10), dt.date(2025, 6, 13)  # before iMEdD starts, after the last day
    ours = {(D1, "Α", "u95"): Decimal("1.700"), (D2, "Α", "u95"): Decimal("1.710"), (d0, "Α", "u95"): Decimal("1.6")}
    theirs = {(D1, "Α", "u95"): Decimal("1.700"), (d3, "Α", "u95"): Decimal("1.720")}
    r = agreement.full_run(ours, theirs, last=D2)
    assert r["days_in_both"] == 1 and r["cells_compared"] == 1 and r["agreement_rate"] == 1.0
    assert r["days_only_stored"] == ["2025-06-12"] and r["days_only_imedd"] == []
    assert r["only_ours"] == 0  # D2 is not a shared day, so its cell is listed by day, not by cell


def test_main_stored_writes_the_result(tmp_path, monkeypatch):
    f = tmp_path / "imedd.csv"
    f.write_text(
        "date,prefecture,Αμόλυβδη 95,Αμόλυβδη 100,Diesel Κίνησης,Autogas,Diesel Θέρμανσης,Super\n"
        "2025-06-11,ΝΟΜΟΣ ΑΤΤΙΚΗΣ,1.708,1.932,1.454,0.844,,\n",
        encoding="utf-8",
    )
    stored = {(D1, "ΑΤΤΙΚΗΣ", "u95"): Decimal("1.708"), (D1, "ΑΤΤΙΚΗΣ", "diesel"): Decimal("1.455")}
    monkeypatch.setattr(agreement.Client, "from_env", classmethod(lambda cls: None))
    monkeypatch.setattr(agreement, "stored_prices", lambda client, first, last: stored)
    out = tmp_path / "full.json"
    assert agreement.main(["--imedd", str(f), "--stored", "--last", "2025-06-12", "--out", str(out)]) == 0
    r = json.loads(out.read_text(encoding="utf-8"))
    assert r["days_in_both"] == 1 and r["cells_compared"] == 2 and r["cells_equal"] == 1
    assert len(r["imedd_sha256"]) == 64
