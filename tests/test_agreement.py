import datetime as dt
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
