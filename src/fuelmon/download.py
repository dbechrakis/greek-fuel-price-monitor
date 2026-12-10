"""Download daily prefecture bulletins into a local cache, politely."""

from __future__ import annotations

import datetime as dt
import time
from pathlib import Path

from fuelmon import listing
from fuelmon.reachability import fetch

PAUSE_SECONDS = 1.0  # between downloads, to be gentle with a government server


def bulletins_by_day() -> dict[dt.date, listing.Bulletin]:
    html = fetch(listing.PREFECTURE_LISTING).decode("utf-8", errors="replace")
    return listing.pick_per_day(listing.parse_listing(html))


def cached(b: listing.Bulletin, cache: Path, fetcher=fetch, pause: float = PAUSE_SECONDS) -> Path:
    """Path of the PDF for this bulletin, downloading it once if needed."""
    path = cache / f"{b.day.isoformat()}.pdf"
    if not path.exists():
        body = fetcher(b.url)
        if not body.startswith(b"%PDF"):
            raise ValueError(f"{b.url} did not return a PDF")
        cache.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        tmp.write_bytes(body)
        tmp.replace(path)
        time.sleep(pause)
    return path
