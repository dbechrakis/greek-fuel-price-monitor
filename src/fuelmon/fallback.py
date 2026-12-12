"""LLM fallback for a bulletin the deterministic parser cannot read or that fails validation.

The model gets the bulletin's text and returns, for each printed row, its label and its prices by fuel. The result
is accepted only under the rule of VALIDATION.md entry 22:

* every price must be printed in the PDF text on the line of its row label, or on the line after it when a row
  is split, so the model can place printed numbers in columns but cannot invent one, and
* the bulletin built from them must pass the same `validate` as the parser's.

The price date is read by the parser's own code, never by the model.

    python -m fuelmon.fallback evaluate --out results/fallback_eval.json     # the measurement of entry 22
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import unicodedata
from decimal import Decimal
from pathlib import Path

from fuelmon import brief, prefectures
from fuelmon.parse_bulletin import _EMPTY, _ISSUE_DATE, FUELS, Bulletin, _is_national, _stated_day
from fuelmon.validate import Report, validate

PROMPT = """Below is the text of a Greek daily fuel price bulletin. It is a table with one row per prefecture
(ΝΟΜΟΣ ...) and a last row for the whole country (ΠΑΝΕΛΛΗΝΙΟΣ ΣΤΑΘΜΙΣΜΕΝΟΣ Μ.Ο. or similar). The columns are, in this order
when present: Αμόλυβδη 95 (u95), Αμόλυβδη 100 (u100), Super (super), Diesel Κίνησης (diesel), Υγραέριο Κίνησης
(autogas), Diesel Θέρμανσης (heating).

Return only JSON, with no other text: {"fuels": [one key per price column, in order, using only the keys u95,
u100, super, diesel, autogas, heating], "rows": [[the row
label exactly as printed, then one price per fuel in the same order, exactly as printed like "1,857", or null when
the cell is "-" or empty], ...]}. Include every prefecture row and the national row. Copy prices character for
character. Do not compute anything.

BULLETIN TEXT:
"""

PRICE = re.compile(r"^\d,\d{3}$")
MAX_OUTPUT_TOKENS = 3500


def _json_part(content: str) -> str:
    """The JSON object in the answer, without a code fence around it."""
    start, end = content.find("{"), content.rfind("}")
    return content[start:end + 1] if start >= 0 and end > start else content


def pdf_text(path: Path) -> str:
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        return "\n".join((p.dedupe_chars().extract_text() or "") for p in pdf.pages)


def stated_day(text: str) -> tuple[dt.date | None, str]:
    """The parser's own reading of the price date."""
    d = _stated_day(text)
    if d is not None:
        return d, "text"
    m = _ISSUE_DATE.search(text)
    if m:
        day, month, year = (int(g) for g in m.groups())
        return dt.date(year, month, day) - dt.timedelta(days=1), "issue"
    return None, "text"


def grounded(label: str, prices: dict, lines: list[str]) -> bool:
    """Every non empty price is printed on the line of the label or the one after it."""
    values = [v for v in prices.values() if v is not None]
    if not label or any(not PRICE.match(str(v)) for v in values):
        return False
    for i, line in enumerate(lines):
        if label in line:
            tokens = line.split() + (lines[i + 1].split() if i + 1 < len(lines) else [])
            if all(str(v) in tokens for v in values):
                return True
    return False


def column_key(name: str) -> str | None:
    """The fuel key for a declared column name, under VALIDATION.md entry 24. None when it is not clear."""
    n = "".join(c for c in unicodedata.normalize("NFD", name.lower()) if not unicodedata.combining(c))
    n = re.sub(r"[\s_\-.()]", "", n)
    if n in FUELS:
        return n
    rules = [("heating", ("θερμ", "heat")), ("u100", ("100",)), ("u95", ("95",)), ("super", ("super",)),
             ("autogas", ("autogas", "lpg", "υγρα")), ("diesel", ("diesel", "κινησ"))]
    for key, marks in rules:
        if any(m in n for m in marks):
            return key
    return None


def to_bulletin(answer: dict, text: str, day: dt.date) -> tuple[Bulletin, list[str]]:
    """Build a bulletin from the model's answer. Returns it with the reasons any row was refused."""
    lines = text.splitlines()
    stated, source = stated_day(text)
    declared = [str(f) for f in answer.get("fuels", [])]
    fuels = [column_key(f) for f in declared]
    refused = [f"unknown fuel column: {f}" for f, k in zip(declared, fuels) if k is None]
    if len(set(fuels)) != len(fuels):
        refused.append(f"fuel columns declared twice: {declared}")
    b = Bulletin(day=day, stated_day=stated, fuels=[f for f in fuels if f], day_source=source, columns_source="llm")
    if refused:  # a column dropped or doubled would shift every price after it, so the whole answer is refused
        return b, refused
    for row in answer.get("rows", []):
        if not isinstance(row, list) or len(row) != len(fuels) + 1:
            refused.append(f"row with the wrong number of cells: {row}"[:120])
            continue
        label, prices = str(row[0]).strip(), dict(zip(fuels, row[1:]))
        if not grounded(label, prices, lines):
            refused.append(f"not printed on its line: {label}")
            continue
        # A cell printed as 0,000 is empty, as the parser reads it (entry 27).
        values = {f: (Decimal(v.replace(",", ".")) if v is not None and v not in _EMPTY else None)
                  for f, v in prices.items()}
        if _is_national(label):
            b.national = values
            continue
        name = prefectures.canonical(label.split(" ", 1)[1] if " " in label else label)
        if name is None:
            b.unknown_names.append(label)
        elif name in b.prices:
            refused.append(f"prefecture listed twice: {name}")
        else:
            b.prices[name] = values
    return b, refused


def extract(path: Path, day: dt.date, previous: Bulletin | None, token: str, post=brief.http_post) -> dict:
    """Try the fallback on one bulletin. Returns the bulletin when accepted, and why when not."""
    text = pdf_text(path)
    try:
        answer = post(brief.ENDPOINT, {"model": brief.MODEL, "temperature": 0, "reasoning_effort": "low",
                                       "max_completion_tokens": MAX_OUTPUT_TOKENS,
                                       "messages": [{"role": "user", "content": PROMPT + text}]}, token)
    except brief.RateLimited:
        raise  # a daily limit says nothing about the bulletin, so it must not count as a refusal
    except RuntimeError as exc:  # an API error refuses this bulletin, it does not stop the caller
        return {"accepted": False, "bulletin": None, "reasons": [str(exc)[:300]]}
    try:
        parsed = json.loads(_json_part(answer["choices"][0]["message"]["content"]))
    except (KeyError, IndexError, TypeError, ValueError):
        return {"accepted": False, "bulletin": None, "reasons": ["the model did not return JSON"]}
    b, refused = to_bulletin(parsed, text, day)
    report: Report = validate(b, previous)
    reasons = refused + report.errors
    return {"accepted": not reasons, "bulletin": b if not reasons else None, "reasons": reasons,
            "warnings": report.warnings, "columns": parsed.get("fuels") if isinstance(parsed, dict) else None,
            "tokens": (answer.get("usage") or {}).get("total_tokens")}


# ---------- the measurement of entry 22 ----------

def sample_days(round_: int = 1) -> list[dt.date]:
    """Fixed in advance, 20 days each. Round 1 (entry 22): the 15th of April and October, 2017 to 2026.
    Round 2 (entry 24): the 15th of January and July, 2017 to 2026.
    Round 3 (entry 27): the 15th of March and September, 2017 to 2026."""
    months = {1: (4, 10), 2: (1, 7), 3: (3, 9)}[round_]
    return [dt.date(y, m, 15) for y in range(2017, 2027) for m in months]


def compare(parser_b: Bulletin, llm_b: Bulletin) -> tuple[int, int]:
    cells = equal = 0
    for name, row in parser_b.prices.items():
        for fuel in parser_b.fuels:
            cells += 1
            equal += llm_b.prices.get(name, {}).get(fuel, "missing") == row.get(fuel)
    return cells, equal


def _progress(out: dict, save) -> None:
    """Print one line per bulletin and save what is done so far, so a run cut short still leaves its results."""
    last = (out["sample"] + out["failed_history"])[-1]
    print(f"{last['day']} accepted={last['accepted']} {'; '.join(last['reasons'])[:150]}", flush=True)
    if save is not None:
        save(out)


def evaluate(failed_days: list[dt.date], token: str, cache: Path, round_: int = 1, save=None,
             previous: dict | None = None, pace: float = 0.0, sleep=time.sleep) -> dict:
    """Under entry 27: keeps the bulletins a previous partial run finished, waits `pace` seconds between model
    calls, and stops, keeping what it has, when the API's daily limit is reached."""
    out: dict = {"sample": [], "failed_history": [], "stopped": None}
    for part in ("sample", "failed_history"):  # a bulletin refused only by an API error is tried again
        out[part] = [x for x in (previous or {}).get(part, []) if not any("429" in r for r in x["reasons"])]
    try:
        _evaluate(out, failed_days, token, cache, round_, save, pace, sleep)
    except brief.RateLimited as exc:
        out["stopped"] = str(exc)[:300]
    out["summary"] = summarise(out)
    return out


def _evaluate(out: dict, failed_days: list[dt.date], token: str, cache: Path, round_: int, save, pace: float,
              sleep) -> None:
    from fuelmon import download
    from fuelmon.parse_bulletin import ParseError, parse

    available = download.bulletins_by_day()
    done = {x["day"] for x in out["sample"]} | {x["day"] for x in out["failed_history"]}
    calls = 0
    for day in sample_days(round_):
        # The nearest published day on or after the fixed date, so a day with no bulletin does not shrink the sample.
        d = min((x for x in available if x >= day), default=None)
        if d is None or str(d) in done:
            continue
        if calls and pace:
            sleep(pace)
        calls += 1
        path = download.cached(available[d], cache)
        rec: dict = {"fixed_day": str(day), "day": str(d)}
        try:
            pb = parse(path, d)
            rec["parser_ok"] = validate(pb).ok
        except ParseError as exc:
            pb, rec["parser_ok"] = None, False
            rec["parser_error"] = str(exc)
        r = extract(path, d, None, token)
        rec.update({"accepted": r["accepted"], "reasons": r["reasons"][:5], "columns": r.get("columns"),
                    "tokens": r.get("tokens")})
        if r["accepted"] and pb is not None:
            rec["cells"], rec["equal"] = compare(pb, r["bulletin"])
        out["sample"].append(rec)
        _progress(out, save)
    for d in failed_days:
        if d not in available or str(d) in done:
            continue
        if calls and pace:
            sleep(pace)
        calls += 1
        r = extract(download.cached(available[d], cache), d, None, token)
        out["failed_history"].append({"day": str(d), "accepted": r["accepted"], "reasons": r["reasons"][:5],
                                      "columns": r.get("columns"), "tokens": r.get("tokens")})
        _progress(out, save)


def summarise(out: dict) -> dict:
    s = out["sample"]
    cells = sum(x.get("cells", 0) for x in s)
    return {
        "sample_days": len(s),
        "sample_accepted": sum(x["accepted"] for x in s),
        "cells_compared": cells,
        "cells_equal": sum(x.get("equal", 0) for x in s),
        "cell_agreement": (sum(x.get("equal", 0) for x in s) / cells) if cells else None,
        "failed_days_tried": len(out["failed_history"]),
        "failed_days_accepted": sum(x["accepted"] for x in out["failed_history"]),
        "tokens_max": max((x["tokens"] for x in s + out["failed_history"] if x.get("tokens")), default=None),
    }


def failed_days(client) -> list[dt.date]:
    """Days whose latest run did not pass and that have no stored prices."""
    from fuelmon.store import SCHEMA
    rows = client.sql(f"""
        SELECT r.day FROM (SELECT day, max_by(status, checked_at) AS status FROM {SCHEMA}.bulletin_runs GROUP BY day) r
        WHERE r.status <> 'ok' AND r.status <> 'ok_llm'
          AND NOT EXISTS (SELECT 1 FROM {SCHEMA}.prices_silver p WHERE p.day = r.day)
        ORDER BY r.day""")
    return [dt.date.fromisoformat(r[0]) for r in rows]


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["evaluate"])
    ap.add_argument("--out", type=Path, default=Path("results/fallback_eval.json"))
    ap.add_argument("--cache", type=Path, default=Path("bulletin-cache"))
    ap.add_argument("--round", type=int, choices=[1, 2, 3], default=3)
    ap.add_argument("--resume", type=Path, default=None, help="a partial file of the same rule to continue")
    ap.add_argument("--pace", type=float, default=65.0, help="seconds between model calls, for the per minute limit")
    args = ap.parse_args(argv)
    from fuelmon.databricks import Client

    days = failed_days(Client.from_env())
    head = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "code_commit": os.environ.get("GITHUB_SHA", "local"), "model": brief.MODEL,
            "rule": {1: "VALIDATION.md entry 22", 2: "VALIDATION.md entry 24", 3: "VALIDATION.md entry 27"}[args.round]}
    previous = None
    if args.resume and args.resume.exists():
        previous = json.loads(args.resume.read_text(encoding="utf-8"))
        if previous.get("rule") != head["rule"]:
            previous = None
        else:
            print(f"resuming from {args.resume}, generated {previous.get('generated_at')}", flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)

    def save(part: dict, complete: bool = False) -> None:
        args.out.write_text(json.dumps({**head, "complete": complete, **part}, indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8")

    result = {**head, **evaluate(days, os.environ["GROQ_API_KEY"], args.cache, args.round, save, previous, args.pace)}
    save({k: v for k, v in result.items() if k not in head}, complete=result["stopped"] is None)
    print(json.dumps(result["summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
