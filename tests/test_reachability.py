import json
from pathlib import Path

from fuelmon import listing, reachability

SNIPPET = (Path(__file__).parent / "fixtures" / "listing_snippet.html").read_text(encoding="utf-8")


def big_listing() -> bytes:
    links = "".join(
        f'<a href="./files/deltia/IMERISIO_DELTIO_ANA_NOMO_{d:02d}_{m:02d}_{y}.pdf">x</a>'
        for y in range(2017, 2021)
        for m in range(1, 13)
        for d in range(1, 29)
    )
    return links.encode()


def fake_fetcher(fail: set[str]):
    csv = ("date,value\n" + "2020-01-01,1\n" * 1200).encode()
    refinery = json.dumps(
        {"posts": [{"postDate": "2026-12-10T00:00:00"}], "postDetails": [{"productName": "x", "value": 1.0}]}
    ).encode()

    def _fetch(url: str) -> bytes:
        if url in fail:
            raise OSError("timed out")
        if url in (listing.PREFECTURE_LISTING, listing.NATIONAL_LISTING):
            return big_listing()
        if url.endswith(".pdf"):
            return b"%PDF-1.4 rest"
        if url == reachability.REFINERY_API:
            return refinery
        return csv

    return _fetch


def test_all_ok():
    results = reachability.run(fake_fetcher(set()))
    assert all(r.ok for r in results), [r for r in results if not r.ok]
    pdf = next(r for r in results if "PDF" in r.name)
    assert pdf.url.endswith("IMERISIO_DELTIO_ANA_NOMO_28_12_2020.pdf")


def test_failures_are_reported_and_do_not_stop_the_run():
    results = reachability.run(fake_fetcher({reachability.REFINERY_SITE, reachability.FRED_BRENT}))
    by_name = {r.name: r for r in results}
    assert not by_name["Refinery prices website"].ok and not by_name["Refinery prices website"].required
    assert not by_name["FRED Brent"].ok and not by_name["FRED Brent"].required
    assert by_name["Brent from either source"].ok and by_name["Brent from either source"].required
    assert by_name["ECB EUR/USD"].ok
    assert "FRED Brent | no | NO" in reachability.to_markdown(results)


def test_brent_is_required_from_one_of_its_sources():
    results = reachability.run(fake_fetcher({reachability.FRED_BRENT, reachability.BRENT_MIRROR}))
    both = next(r for r in results if r.name == "Brent from either source")
    assert both.required and not both.ok


def test_listing_check_rejects_short_page():
    try:
        reachability.check_listing(SNIPPET.encode())
    except ValueError as exc:
        assert "bulletins listed" in str(exc)
    else:
        raise AssertionError("a short listing must fail")


def test_pdf_check():
    assert reachability.check_pdf(b"%PDF-1.7").startswith("PDF")
    try:
        reachability.check_pdf(b"<html>")
    except ValueError:
        pass
    else:
        raise AssertionError("HTML must not pass as a PDF")
