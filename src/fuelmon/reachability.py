"""Check that every data source can be reached from where this runs.

Run with ``python -m fuelmon.reachability``. It prints a JSON report, writes a
Markdown table to $GITHUB_STEP_SUMMARY when that is set, and exits with 1 if a
required source fails. Only the standard library is used.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from dataclasses import asdict, dataclass
from typing import Callable

from fuelmon import listing

FRED_BRENT = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DCOILBRENTEU"
# The same EIA series as FRED's, mirrored on GitHub. Used when FRED cannot be reached.
BRENT_MIRROR = "https://raw.githubusercontent.com/datasets/oil-prices/main/data/brent-daily.csv"
ECB_EURUSD = "https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A?format=csvdata&lastNObservations=5"
REFINERY_API = "https://oil-be.tcloudapp.net/api/Posts/GetLastPosts"
REFINERY_SITE = "https://oil.mindev.gov.gr/"
IMEDD_NATIONAL = "https://raw.githubusercontent.com/iMEdD-Lab/fuel_prices_data/main/national/prices_of_petrol.csv"

# FRED drops requests whose User-Agent contains spaces, so keep it in name/version form.
USER_AGENT = "greek-fuel-price-monitor/0.1"

Fetch = Callable[[str], bytes]


@dataclass
class Result:
    name: str
    url: str
    required: bool
    ok: bool
    detail: str
    seconds: float


def fetch(url: str, timeout: float = 60.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def check_listing(body: bytes) -> str:
    found = listing.parse_listing(body.decode("utf-8", errors="replace"))
    if len(found) < 1000:
        raise ValueError(f"only {len(found)} bulletins listed")
    days = sorted(listing.pick_per_day(found))
    return f"{len(days)} days, {days[0]} to {days[-1]}"


def check_pdf(body: bytes) -> str:
    if not body.startswith(b"%PDF"):
        raise ValueError("not a PDF")
    return f"PDF, {len(body)} bytes"


def check_csv(min_lines: int) -> Callable[[bytes], str]:
    def _check(body: bytes) -> str:
        lines = body.decode("utf-8", errors="replace").strip().splitlines()
        if len(lines) < min_lines:
            raise ValueError(f"only {len(lines)} lines")
        return f"{len(lines)} lines, last: {lines[-1][:60]}"

    return _check


def check_refinery(body: bytes) -> str:
    data = json.loads(body)
    posts = data["posts"]
    details = data["postDetails"]
    if not posts or not details:
        raise ValueError("empty posts")
    dates = sorted(p["postDate"][:10] for p in posts)
    return f"{len(posts)} posts, {dates[0]} to {dates[-1]}, {len(details)} prices"


def check_any(body: bytes) -> str:
    return f"{len(body)} bytes"


def run(fetcher: Fetch = fetch) -> list[Result]:
    results: list[Result] = []

    def probe(name: str, url: str, check: Callable[[bytes], str], required: bool = True) -> None:
        start = time.monotonic()
        try:
            detail, ok = check(fetcher(url)), True
        except Exception as exc:  # report every failure, never stop early
            detail, ok = f"{type(exc).__name__}: {exc}", False
        results.append(Result(name, url, required, ok, detail, round(time.monotonic() - start, 2)))

    latest_pdf: list[str] = []

    def check_listing_and_keep(body: bytes) -> str:
        detail = check_listing(body)
        chosen = listing.pick_per_day(listing.parse_listing(body.decode("utf-8", errors="replace")))
        latest_pdf.append(chosen[max(chosen)].url)
        return detail

    probe("fuelprices.gr prefecture listing", listing.PREFECTURE_LISTING, check_listing_and_keep)
    if latest_pdf:
        probe("fuelprices.gr latest prefecture PDF", latest_pdf[0], check_pdf)
    probe("fuelprices.gr national listing", listing.NATIONAL_LISTING, check_listing)
    probe("Refinery prices API", REFINERY_API, check_refinery)
    probe("Refinery prices website", REFINERY_SITE, check_any, required=False)
    # Brent is required from one of its two sources, not from FRED in particular.
    probe("FRED Brent", FRED_BRENT, check_csv(1000), required=False)
    probe("Brent mirror on GitHub", BRENT_MIRROR, check_csv(1000), required=False)
    brent = [r for r in results if r.url in (FRED_BRENT, BRENT_MIRROR)]
    results.append(Result("Brent from either source", FRED_BRENT, True, any(r.ok for r in brent),
                          ", ".join(f"{r.name}: {'ok' if r.ok else 'failed'}" for r in brent), 0.0))
    probe("ECB EUR/USD", ECB_EURUSD, check_csv(2))
    probe("iMEdD national CSV", IMEDD_NATIONAL, check_csv(1000), required=False)
    return results


def to_markdown(results: list[Result]) -> str:
    rows = ["| Source | Required | OK | Seconds | Detail |", "| --- | --- | --- | --- | --- |"]
    for r in results:
        detail = r.detail.replace("|", "/")
        rows.append(f"| {r.name} | {'yes' if r.required else 'no'} | {'yes' if r.ok else 'NO'} | {r.seconds} | {detail} |")
    return "\n".join(rows) + "\n"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    results = run()
    print(json.dumps([asdict(r) for r in results], indent=2, ensure_ascii=False))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(to_markdown(results))
    return 1 if any(r.required and not r.ok for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
