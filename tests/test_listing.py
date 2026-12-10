import datetime as dt
from pathlib import Path

from fuelmon import listing

HTML = (Path(__file__).parent / "fixtures" / "listing_snippet.html").read_text(encoding="utf-8")


def test_parses_irregular_names_and_skips_bad_ones():
    found = listing.parse_listing(HTML)
    names = [b.filename for b in found]
    # The duplicate "(2)" link is kept once, the manual and the impossible 31 February are dropped.
    assert len(found) == 6
    assert "manual.pdf" not in names
    assert not any("31_02_2021" in n for n in names)
    assert dt.date(2023, 3, 4) in {b.day for b in found}
    assert all(b.kind == "ANA_NOMO" for b in found)
    assert found[0].url == "https://www.fuelprices.gr/files/deltia/IMERISIO_DELTIO_ANA_NOMO_09_12_2026.pdf"


def test_plain_name_wins_over_corrected_copy():
    chosen = listing.pick_per_day(listing.parse_listing(HTML))
    assert chosen[dt.date(2024, 9, 25)].filename == "IMERISIO_DELTIO_ANA_NOMO_25_09_2024.pdf"
    # When only a copy exists, the copy is used.
    assert chosen[dt.date(2021, 6, 9)].filename.endswith("(2).pdf")


def test_missing_days():
    days = {dt.date(2026, 12, 7), dt.date(2026, 12, 9)}
    assert listing.missing_days(days) == [dt.date(2026, 12, 8)]
    assert listing.missing_days(set()) == []
