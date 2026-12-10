"""Parse the daily bulletin of average pump prices by prefecture.

Plain text extraction is not used. It moved whole columns by one row on some
days (2025-06-11, 2026-12-09), which gives wrong prices that still look valid.
Instead every word keeps its position on the page:

* columns come from where the header labels sit (x position),
* rows come from words that share a line (y position),
* each price goes to the header column nearest to it, and a price that is far
  from every column, or two prices in one column, stop the parse.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import BinaryIO

import pdfplumber

from fuelmon import prefectures

# Fuel codes used everywhere downstream.
U95, U100, SUPER, DIESEL, AUTOGAS, HEATING = "u95", "u100", "super", "diesel", "autogas", "heating"
FUELS = (U95, U100, SUPER, DIESEL, AUTOGAS, HEATING)

_PRICE = re.compile(r"^\d,\d{3}$")
_EMPTY = {"-", "0,000"}
_LINE_TOLERANCE = 3.0  # points. Words closer than this vertically share a line.
_MAX_COLUMN_DISTANCE = 25.0  # points between a price centre and its header centre.
_HEADER_OVERLAP = 20.0  # points. Header labels may reach below the first data row (2023-01-07).
_SPLIT_ROW_DISTANCE = 8.0  # points between a name line and its price line when a row is split.

_GREEK_MONTHS = {
    "Ιανουαρίου": 1, "Φεβρουαρίου": 2, "Μαρτίου": 3, "Απριλίου": 4, "Μαΐου": 5, "Ιουνίου": 6,
    "Ιουλίου": 7, "Αυγούστου": 8, "Σεπτεμβρίου": 9, "Οκτωβρίου": 10, "Νοεμβρίου": 11, "Δεκεμβρίου": 12,
}
_NUMERIC_DATE = re.compile(r"για\s+την\s+(\d{1,2})/(\d{1,2})/(\d{4})")
_WORD_DATE = re.compile(r"(\d{1,2})\s+(" + "|".join(_GREEK_MONTHS) + r")\s+(\d{4})")


class ParseError(ValueError):
    """The bulletin could not be read with confidence."""


@dataclass
class Bulletin:
    day: dt.date
    stated_day: dt.date | None
    fuels: list[str]
    # prefecture -> fuel -> price in EUR per litre (None when not reported)
    prices: dict[str, dict[str, Decimal | None]] = field(default_factory=dict)
    national: dict[str, Decimal | None] = field(default_factory=dict)
    unknown_names: list[str] = field(default_factory=list)
    orphan_values: list[str] = field(default_factory=list)  # price lines with no name

    def records(self) -> list[dict]:
        """Long format: one record per prefecture and fuel."""
        out = []
        for name, by_fuel in self.prices.items():
            for fuel in self.fuels:
                out.append({"day": self.day, "prefecture": name, "fuel": fuel, "price": by_fuel.get(fuel)})
        return out


def _lines(words: list[dict]) -> list[list[dict]]:
    """Group words into lines by vertical position, each line sorted left to right."""
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda w: w["top"]):
        if lines and abs(w["top"] - lines[-1][0]["top"]) <= _LINE_TOLERANCE:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [sorted(line, key=lambda w: w["x0"]) for line in lines]


def _centre(w: dict) -> float:
    return (w["x0"] + w["x1"]) / 2


def _columns(words: list[dict], first_row_top: float) -> dict[str, float]:
    """Header centre for each fuel present, read from header words down to the first data row."""
    header = [w for w in words if w["top"] <= first_row_top and _is_header_word(w["text"])]
    found: dict[str, float] = {}

    def last(pred) -> dict | None:
        hits = [w for w in header if pred(w["text"])]
        return max(hits, key=lambda w: w["top"]) if hits else None

    for fuel, pred in (
        (U95, lambda t: t == "95"),
        (U100, lambda t: t == "100"),
        (SUPER, lambda t: t == "Super"),
        (DIESEL, lambda t: t == "Κίνησης"),
        (AUTOGAS, lambda t: "Autogas" in t),  # printed as "(Autogas" and ")" on 2026-03-22
        (HEATING, lambda t: t.startswith("Κατ") and "οίκον" in t),
    ):
        w = last(pred)
        if w is not None:
            found[fuel] = _centre(w)
    if HEATING not in found:
        heat = last(lambda t: t.startswith("Θέρμαν"))
        if heat is not None:
            found[HEATING] = _centre(heat)
    # Autogas is not required: the bulletin of 2017-11-08 has no autogas column at all.
    missing = {U95, U100, DIESEL} - found.keys()
    if missing:
        raise ParseError(f"header has no column for {sorted(missing)}")
    return found


def _stated_day(text: str) -> dt.date | None:
    m = _NUMERIC_DATE.search(text)
    if m:
        d, mth, y = (int(g) for g in m.groups())
        return dt.date(y, mth, d)
    start = text.find("για την")
    m = _WORD_DATE.search(text, start if start >= 0 else 0)
    if m:
        return dt.date(int(m.group(3)), _GREEK_MONTHS[m.group(2)], int(m.group(1)))
    return None


_HEADER_WORDS = {"95", "100", "οκτ.", "Super", "Κίνησης", "κίνησης", "Αμόλυβδη", "Diesel", "Υγραέριο"}


def _is_header_word(text: str) -> bool:
    return (
        text in _HEADER_WORDS
        or "Autogas" in text
        or text.startswith("Θέρμαν")
        or (text.startswith("Κατ") and "οίκον" in text)
    )


def _row_label(line: list[dict]) -> str:
    """The name part of a line: not a price and not a header label printed on the same line."""
    return " ".join(
        w["text"] for w in line
        if not (_PRICE.match(w["text"]) or w["text"] in _EMPTY or _is_header_word(w["text"]))
    )


def _is_national(label: str) -> bool:
    return any(label.startswith(f("ΠΑΝΕΛΛΗΝΙΟΣ")) for f in (str, prefectures.garble, prefectures.garble_partial))


def _is_prefecture(label: str) -> bool:
    first = label.split(" ", 1)[0]
    return first in ("ΝΟΜΟΣ", prefectures.garble("ΝΟΜΟΣ"), prefectures.garble_partial("ΝΟΜΟΣ"))


_DIGITS = set("0123456789,")


def _split_names_from_prices(words: list[dict]) -> list[dict]:
    """Pull prices out of words where a long name was printed over a price column.

    On 2017-03-27 the names run into the unleaded columns, so a word reads 'ΑΤΤΙΚΗ1Σ,485'.
    Names never hold digits or commas, so in a word with both letters and digits the digit
    characters are taken out, joined across the line in x order and cut into prices.
    """
    out: list[dict] = []
    loose: dict[float, list[dict]] = {}
    for w in words:
        chars = w.pop("chars", [])
        digits = [c for c in chars if c["text"] in _DIGITS]
        letters = [c for c in chars if c["text"] not in _DIGITS]
        # Only capital letters plus digits: a name over a price. Dates and header text stay as they are.
        if not any(c["text"].isdigit() for c in digits) or not letters or not all(c["text"].isupper() for c in letters):
            out.append(w)
            continue
        out.append({**w, "text": "".join(c["text"] for c in letters),
                    "x0": letters[0]["x0"], "x1": letters[-1]["x1"]})
        loose.setdefault(round(w["top"]), []).extend(digits)
    for top, digits in loose.items():
        digits.sort(key=lambda c: c["x0"])
        text = "".join(c["text"] for c in digits)
        if not re.fullmatch(r"(\d,\d{3})+", text):
            raise ParseError(f"digits mixed into names do not form prices: {text}")
        for i in range(0, len(digits), 5):
            part = digits[i:i + 5]
            out.append({"text": "".join(c["text"] for c in part), "x0": part[0]["x0"], "x1": part[-1]["x1"],
                        "top": part[0]["top"], "bottom": part[0]["bottom"], "fontname": part[0]["fontname"]})
    return out


def parse(source: str | Path | BinaryIO, day: dt.date) -> Bulletin:
    """Parse one bulletin PDF. `day` is the price date taken from the listing page."""
    try:
        pdf = pdfplumber.open(source)
    except Exception as exc:  # pdfminer raises its own types for a broken file
        raise ParseError(f"not a readable PDF: {exc}") from exc
    with pdf:
        # Duplicate characters are dropped first: on 2017-03-14 the Karditsa row is printed
        # twice on top of itself. Words are then split by font: on 2023-01-07 the first row is
        # printed over the bold header, and only the font tells header letters from prices.
        pages = []
        for p in pdf.pages:
            clean = p.dedupe_chars()
            words = clean.extract_words(extra_attrs=["fontname"], return_chars=True)
            pages.append((_split_names_from_prices(words), clean.extract_text() or ""))
    if not pages:
        raise ParseError("empty PDF")

    bulletin = Bulletin(day=day, stated_day=_stated_day(pages[0][1]), fuels=[])
    columns: dict[str, float] | None = None

    for words, _text in pages:
        if bulletin.national:
            break
        for line in _merge_split_rows(_lines(words)):
            label = _row_label(line)
            values = [w for w in line if _PRICE.match(w["text"]) or w["text"] in _EMPTY]
            if not values:
                continue
            if not (_is_prefecture(label) or _is_national(label)):
                if columns is not None and not label:
                    bulletin.orphan_values.append(" ".join(w["text"] for w in values))
                continue
            if columns is None:
                columns = _columns(words, line[0]["top"] + _HEADER_OVERLAP)
                bulletin.fuels = [f for f in FUELS if f in columns]
            row = _assign(values, columns, label)
            if _is_national(label):
                # The national row ends the table. Some bulletins (2017-09-03) repeat it below
                # as a list of fuel and price, which must not be read as rows.
                bulletin.national = row
                break
            name = prefectures.canonical(label.split(" ", 1)[1] if " " in label else "")
            if name is None:
                bulletin.unknown_names.append(label)
                continue
            if name in bulletin.prices:
                raise ParseError(f"prefecture listed twice: {name}")
            bulletin.prices[name] = row

    if columns is None:
        raise ParseError("no data rows found")
    return bulletin


def _is_value(w: dict) -> bool:
    return bool(_PRICE.match(w["text"])) or w["text"] in _EMPTY


def _merge_split_rows(lines: list[list[dict]]) -> list[list[dict]]:
    """Join a line of prices with no name to an adjacent name line with no prices.

    Older bulletins print the national row as a name, then the prices a few
    points lower, then the rest of the name.
    """
    def kind(line: list[dict]) -> str:
        has_values = any(_is_value(w) for w in line)
        label = _row_label(line)
        if has_values and not label:
            return "values"
        if label and not has_values and (_is_prefecture(label) or _is_national(label)):
            return "name"
        return "other"

    out: list[list[dict]] = []
    used: set[int] = set()
    for i, line in enumerate(lines):
        if i in used:
            continue
        if kind(line) == "values":
            for j in (i - 1, i + 1):
                if 0 <= j < len(lines) and j not in used and kind(lines[j]) == "name" \
                        and abs(lines[j][0]["top"] - line[0]["top"]) <= _SPLIT_ROW_DISTANCE:
                    if j == i - 1:
                        out[-1] = sorted(out[-1] + line, key=lambda w: w["x0"])
                    else:
                        out.append(sorted(lines[j] + line, key=lambda w: w["x0"]))
                    used.add(j)
                    break
            else:
                out.append(line)
            continue
        out.append(line)
    return out


def _assign(values: list[dict], columns: dict[str, float], label: str) -> dict[str, Decimal | None]:
    row: dict[str, Decimal | None] = {fuel: None for fuel in columns}
    taken: set[str] = set()
    for w in values:
        fuel, dist = min(((f, abs(_centre(w) - x)) for f, x in columns.items()), key=lambda p: p[1])
        if dist > _MAX_COLUMN_DISTANCE:
            raise ParseError(f"{label}: value {w['text']} is {dist:.0f} points from the nearest column")
        if fuel in taken:
            raise ParseError(f"{label}: two values in column {fuel}")
        taken.add(fuel)
        row[fuel] = None if w["text"] in _EMPTY else Decimal(w["text"].replace(",", "."))
    return row
