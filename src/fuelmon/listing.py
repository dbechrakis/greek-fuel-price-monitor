"""Find bulletin PDFs on the fuelprices.gr listing pages.

File names are irregular (single digit days, copies such as "(2)", Greek
suffixes), so URLs are read from the listing page and never built by hand.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from urllib.parse import urljoin

BASE_URL = "https://www.fuelprices.gr/"
PREFECTURE_LISTING = BASE_URL + "deltia_dn.view"
NATIONAL_LISTING = BASE_URL + "deltia_d.view"

_HREF = re.compile(r'href="(\./files/deltia/(IMERISIO_DELTIO_(ANA_NOMO|PANELLINIO)_[^"]+\.pdf))"', re.IGNORECASE)
_DATE = re.compile(r"_(\d{1,2})_(\d{1,2})_(\d{4})")
_PLAIN = re.compile(r"^IMERISIO_DELTIO_(ANA_NOMO|PANELLINIO)_\d{1,2}_\d{1,2}_\d{4}\.pdf$", re.IGNORECASE)


@dataclass(frozen=True)
class Bulletin:
    day: dt.date
    kind: str  # "ANA_NOMO" (by prefecture) or "PANELLINIO" (national)
    filename: str
    url: str

    @property
    def is_plain_name(self) -> bool:
        return bool(_PLAIN.match(self.filename))


def parse_listing(html: str, base_url: str = BASE_URL) -> list[Bulletin]:
    """Return every daily bulletin linked on a listing page, in page order."""
    out: list[Bulletin] = []
    seen: set[str] = set()
    for href, filename, kind in _HREF.findall(html):
        if filename in seen:
            continue
        m = _DATE.search(filename)
        if not m:
            continue
        day, month, year = (int(g) for g in m.groups())
        try:
            date = dt.date(year, month, day)
        except ValueError:
            continue
        seen.add(filename)
        out.append(Bulletin(date, kind.upper(), filename, urljoin(base_url, href)))
    return out


def pick_per_day(bulletins: list[Bulletin]) -> dict[dt.date, Bulletin]:
    """One bulletin per day. A plainly named file wins over copies and suffixed files."""
    chosen: dict[dt.date, Bulletin] = {}
    for b in bulletins:
        current = chosen.get(b.day)
        if current is None or (b.is_plain_name and not current.is_plain_name):
            chosen[b.day] = b
    return chosen


def missing_days(days: set[dt.date]) -> list[dt.date]:
    """Calendar days between the first and last day that have no bulletin."""
    if not days:
        return []
    first, last = min(days), max(days)
    span = (last - first).days + 1
    return [first + dt.timedelta(i) for i in range(span) if first + dt.timedelta(i) not in days]
