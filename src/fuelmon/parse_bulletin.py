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
_NUMERIC_DATE = re.compile(r"(?:για\s+την|ΓΙΑ\s+ΤΗΝ)\s+(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})")  # 15-03-2018 is in capitals
_ISSUE_DATE = re.compile(r"Αθήνα,\s+(\d{1,2})/(\d{1,2})/(\d{4})")
_FRAGMENT_GAP = 1.0  # points. Pieces of one price printed as two words touch each other.
_NUMBERISH = re.compile(r"^[\d.,]+$")
_ONE_PRICE = re.compile(r"^\d[.,]\d{3}$")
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
    # "text" when the price date is printed, "issue" when it was taken as the day before the issue date
    day_source: str = "text"
    # "header" when columns come from the header labels, "positions" when the header is missing
    columns_source: str = "header"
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


def _join_octane_label(words: list[dict]) -> list[dict]:
    """Join a header '100' printed as two touching words, because its digits are in two fonts (2026-12-13)."""
    out: list[dict] = []
    for w in words:
        prev = out[-1] if out else None
        if prev is not None and prev["text"] + w["text"] == "100" and abs(w["top"] - prev["top"]) <= _LINE_TOLERANCE \
                and abs(w["x0"] - prev["x1"]) <= _FRAGMENT_GAP:
            out[-1] = {**prev, "text": "100", "x1": w["x1"]}
        else:
            out.append(w)
    return out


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
        (DIESEL, lambda t: t.startswith("Κίνη")),  # "Κίνηςησ" in the garbled font (2019-09-23)
        (AUTOGAS, lambda t: "Autoga" in t),  # "(Autogas" and ")" on 2026-03-22, "(Autoga" and "ς)" on 2018-03-27
        (HEATING, lambda t: t.startswith("Κατ") and "οίκον" in t),
    ):
        w = last(pred)
        if w is not None:
            found[fuel] = _centre(w)
    if HEATING not in found:
        heat = last(lambda t: t.startswith(("Θέρμα", "Θζρμα")) or (t.startswith("Κατ") and "οί" in t))  # split or garbled (2018, 2019)
        if heat is not None:
            found[HEATING] = _centre(heat)
    # Autogas is not required: the bulletin of 2017-11-08 has no autogas column at all.
    missing = {U95, U100, DIESEL} - found.keys()
    if missing == {U95, U100, DIESEL}:
        positions = _columns_from_positions(words)
        if positions is not None:
            return positions
    if missing:
        raise ParseError(f"header has no column for {sorted(missing)}")
    return found


# Column order when a bulletin has no header, read from the bulletins around them. Six columns on
# 2018-08-07. Five on 2019-08-03, a summer day whose bulletins have no heating column.
_ORDERS_WITHOUT_HEADER = {6: (U95, U100, SUPER, DIESEL, HEATING, AUTOGAS), 5: (U95, U100, SUPER, DIESEL, AUTOGAS)}
_POSITION_CLUSTER = 15.0  # points between the centres of two columns at least


def _columns_from_positions(words: list[dict]) -> dict[str, float] | None:
    """Column centres from where the prices of the prefecture rows sit, for a bulletin with no header.

    Used only when five or six columns are found, the numbers the bulletins of these years have.
    """
    centres = sorted(
        _centre(w) for line in _lines(words) if _is_prefecture(_row_label(line))
        for w in line if _is_value(w)
    )
    if not centres:
        return None
    clusters: list[list[float]] = [[centres[0]]]
    for c in centres[1:]:
        if c - clusters[-1][-1] > _POSITION_CLUSTER:
            clusters.append([c])
        else:
            clusters[-1].append(c)
    order = _ORDERS_WITHOUT_HEADER.get(len(clusters))
    if order is None:
        return None
    return {fuel: sum(c) / len(c) for fuel, c in zip(order, clusters)}


def _join_fragments(line: list[dict]) -> list[dict]:
    """Join pieces of one price printed as touching words ('1,4' and '10'), and fix its punctuation.

    A price printed with a dot ('0.950') gets a comma. A heating cell printed as '000.,000' holds
    only zeros, so it is the empty value '0,000'.
    """
    out: list[dict] = []
    for w in line:
        prev = out[-1] if out else None
        # Joined only when the result is one price: a header '95' touching '1,825' (2023-01-07) stays apart.
        if prev is not None and _NUMBERISH.match(prev["text"]) and _NUMBERISH.match(w["text"]) \
                and _ONE_PRICE.match(prev["text"] + w["text"]) and w["x0"] - prev["x1"] <= _FRAGMENT_GAP:
            out[-1] = {**prev, "text": prev["text"] + w["text"], "x1": w["x1"]}
        else:
            out.append(dict(w))
    for w in out:
        t = w["text"]
        if _NUMBERISH.match(t) and any(c in t for c in ",."):
            if re.fullmatch(r"\d[.,]\d{3}", t):
                w["text"] = t.replace(".", ",")
            elif set(t) <= set("0.,"):
                w["text"] = "0,000"
    return out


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
        or "Autoga" in text
        or text.startswith(("Θέρμα", "Θζρμα", "Κίνη"))
        or (text.startswith("Κατ") and "οί" in text)
    )


def _row_label(line: list[dict]) -> str:
    """The name part of a line: not a price and not a header label printed on the same line."""
    return " ".join(
        w["text"] for w in line
        if not (_PRICE.match(w["text"]) or w["text"] in _EMPTY or _is_header_word(w["text"]))
    )


def _is_national(label: str) -> bool:
    # Garbled three ways: fully, partly, and with only Ε printed as Δ (2019-10-19, "ΠΑΝΔΛΛΗΝΙΟΣ").
    first = label.split(" ", 1)[0]
    return first.startswith("ΠΑΝ") and len(first) >= 10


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
            pages.append((_join_octane_label(_split_names_from_prices(words)), clean.extract_text() or ""))
    if not pages:
        raise ParseError("empty PDF")

    bulletin = Bulletin(day=day, stated_day=_stated_day(pages[0][1]), fuels=[])
    if bulletin.stated_day is None:
        # 2018-03-15 and 2020-05-05 print no price date. They are issued the next morning.
        m = _ISSUE_DATE.search(pages[0][1])
        if m:
            d, mth, y = (int(g) for g in m.groups())
            bulletin.stated_day, bulletin.day_source = dt.date(y, mth, d) - dt.timedelta(days=1), "issue"
    columns: dict[str, float] | None = None

    for words, _text in pages:
        if bulletin.national:
            break
        for line in _merge_split_rows([_join_fragments(line) for line in _lines(words)]):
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
                if not any(w["text"] in ("95", "100") for w in words if w["top"] <= line[0]["top"] + _HEADER_OVERLAP):
                    bulletin.columns_source = "positions"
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
