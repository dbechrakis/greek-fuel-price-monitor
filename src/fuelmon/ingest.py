"""Load bulletins and market data into Databricks.

    python -m fuelmon.ingest daily              # new bulletins since the last good day, plus market data
    python -m fuelmon.ingest refinery-history   # one time: refinery prices from 2018-12-15, from the mirror
    python -m fuelmon.ingest backfill --start 2017-03-14 --end 2017-12-31

Daily: the first bulletin that fails to parse or validate stops the run. Nothing
of that bulletin or any later one is written, its failure is logged in
bulletin_runs, and the exit code is 1 so the workflow opens an issue.

Backfill: a failed day is logged and skipped, the run goes on, good days are
written, and the exit code is 1 if any day failed. Stopping a nine year
backfill at its first odd day would hide every later problem.

Both write a Markdown summary to --summary for the job page and the issue.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from fuelmon import download, listing, market, refinery
from fuelmon.databricks import Client, DatabricksError
from fuelmon.parse_bulletin import Bulletin, ParseError, parse
from fuelmon.store import Store
from fuelmon.validate import validate

BATCH_DAYS = 60  # bulletins per upload during a backfill
MAX_DAILY_DAYS = 14  # a daily run catches up at most this many days, the oldest first
REFINERY_GAP_DAYS = 7  # the backend shows its last 10 posts, about two weeks
# A day is compared with the last accepted price of each cell, if it is at most this old. A dropped
# cell then cannot become the reference for the next day, and a real level shift is accepted after a week.
MAX_REFERENCE_DAYS = 7


@dataclass
class Outcome:
    ok: list[dt.date] = field(default_factory=list)
    failed: dict[str, list[str]] = field(default_factory=dict)  # day -> errors
    warned: dict[str, list[str]] = field(default_factory=dict)
    rows_merged: int = 0
    stopped_at: dt.date | None = None


def _remember(reference: dict, day: dt.date, prices: dict) -> None:
    for name, row in prices.items():
        for fuel, price in row.items():
            if price is not None:
                reference[(name, fuel)] = (day, price)


def _previous(reference: dict, day: dt.date) -> Bulletin | None:
    """The reference prices for `day` as a bulletin: each cell's last accepted price, if recent enough."""
    prices: dict[str, dict] = {}
    days = []
    for (name, fuel), (seen, price) in reference.items():
        if 0 < (day - seen).days <= MAX_REFERENCE_DAYS:
            prices.setdefault(name, {})[fuel] = price
            days.append(seen)
    if not prices:
        return None
    last = max(days)
    return Bulletin(day=last, stated_day=last, fuels=[], prices=prices)


def process(days: list[dt.date], available: dict[dt.date, listing.Bulletin], store: Store, cache: Path,
            stop_on_failure: bool, fetcher=download.fetch, fallback=None) -> Outcome:
    """`fallback(path, day, previous)` is tried on a bulletin the parser cannot read or that fails validation.
    Its rows are written only when it returns accepted, under VALIDATION.md entry 22."""
    out = Outcome()
    reference: dict[tuple[str, str], tuple[dt.date, object]] = {}  # (prefecture, fuel) -> last accepted
    last_processed: dt.date | None = None

    records: list[dict] = []
    runs: list[dict] = []

    def flush() -> None:
        out.rows_merged += store.write_prices(records)
        store.write_runs(runs)
        records.clear()
        runs.clear()

    for day in days:
        b = available[day]
        if last_processed is None or (day - last_processed).days > 1:
            # After a gap in the requested days (a rerun of failed days), the stored day before is the reference.
            last_day, last_prices = store.prices_before(day)
            if last_day is not None:
                _remember(reference, last_day, last_prices)
        last_processed = day
        run = {"day": day, "pdf_sha256": None, "source_url": b.url, "status": "ok", "errors": [], "warnings": []}
        path = None
        try:
            path = download.cached(b, cache, fetcher)
            run["pdf_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
            bulletin = parse(path, day)
            report = validate(bulletin, _previous(reference, day))
            run["errors"], run["warnings"] = report.errors, report.warnings
            if not report.ok:
                run["status"] = "invalid"
        except ParseError as exc:
            run["status"], run["errors"] = "parse_failed", [str(exc)]
        except (OSError, ValueError) as exc:
            run["status"], run["errors"] = "download_failed", [f"{type(exc).__name__}: {exc}"]
        if fallback is not None and path is not None and run["status"] in ("parse_failed", "invalid"):
            try:
                r = fallback(path, day, _previous(reference, day))
            except Exception as exc:  # the fallback must never break the run, only fail to help
                r = {"accepted": False, "reasons": [f"{type(exc).__name__}: {exc}"]}
            if r["accepted"]:
                bulletin = r["bulletin"]
                run["warnings"] = ([f"read by the LLM fallback, the parser said: {'; '.join(run['errors'])[:300]}"]
                                   + r.get("warnings", []))
                run["status"], run["errors"] = "ok_llm", []
            else:
                run["errors"] = run["errors"] + [f"LLM fallback refused: {'; '.join(r['reasons'])[:300]}"]

        runs.append(run)
        if run["warnings"]:
            out.warned[day.isoformat()] = run["warnings"]
        if run["status"] not in ("ok", "ok_llm"):
            out.failed[day.isoformat()] = run["errors"]
            if stop_on_failure:
                # Good days before the failure are written. The failed day only gets its run row.
                out.stopped_at = day
                flush()
                return out
            continue

        out.ok.append(day)
        for rec in bulletin.records():
            records.append({**rec, "pdf_sha256": run["pdf_sha256"], "source_url": b.url})
        _remember(reference, day, bulletin.prices)
        if len(runs) >= BATCH_DAYS and not stop_on_failure:
            flush()
    flush()
    return out


def daily_days(available: Iterable[dt.date], last_ok: dt.date | None) -> tuple[list[dt.date], list[dt.date]]:
    """The days this run loads and the days left for the next runs.

    The oldest days go first. The next run starts after the last good day, so a day skipped here
    would never be asked for again. With no good day yet, only the newest bulletin is loaded.
    """
    if last_ok is None:
        return sorted(available)[-1:], []
    newer = sorted(d for d in available if d > last_ok)
    return newer[:MAX_DAILY_DAYS], newer[MAX_DAILY_DAYS:]


def load_market(store: Store) -> str:
    """Brent and EUR/USD. A source that cannot be read is reported and skipped, so the bulletins still load."""
    parts = []
    for name, table, unit, read in (("Brent", "brent_daily", "usd_per_barrel", market.brent),
                                    ("EUR/USD", "eurusd_daily", "usd_per_eur", market.eurusd)):
        try:
            series = read()
        except (OSError, ValueError) as exc:  # a timeout is an OSError
            parts.append(f"**{name} not loaded:** {type(exc).__name__}: {exc}"[:300])
            continue
        source = None
        if isinstance(series, tuple):
            series, source = series
        store.write_series(table, unit, "brent" if name == "Brent" else "eurusd", series)
        note = f" from {source}" if source not in (None, "FRED") else ""
        parts.append(f"{name} {len(series)} days to {series[-1][0]}{note}"[:300])
    return ", ".join(parts)


def load_refinery(store: Store, source: str) -> str:
    points, dropped = refinery.backend() if source == "backend" else refinery.mirror()
    store.write_refinery(points, source)
    days = sorted({p.day for p in points})
    line = f"Refinery prices from the {source}: {len(points)} values on {len(days)} days, {days[0]} to {days[-1]}"
    if dropped:
        line += ". Dropped: " + ", ".join(f"{n} {why}" for why, n in sorted(dropped.items()))
    return line


def load_daily_refinery(store: Store, today: dt.date | None = None) -> tuple[str, bool]:
    """The refinery line of the daily run, and whether the run must fail once the bulletins are in.

    A Ministry backend that cannot be read does not stop the bulletins. It does fail the run when the stored prices are
    older than REFINERY_GAP_DAYS, because the backend keeps only its last 10 posts and older ones would be lost.
    """
    try:
        return load_refinery(store, "backend"), False
    except (OSError, ValueError, KeyError) as exc:  # a timeout is an OSError. A Databricks error still stops the run.
        last = store.last_refinery_day()
        overdue = last is None or ((today or dt.date.today()) - last).days > REFINERY_GAP_DAYS
        line = f"**Refinery prices not loaded:** {type(exc).__name__}: {exc}"[:300] + f" (last stored day {last})"
        return line, overdue


def summary_markdown(mode: str, out: Outcome, market_line: str | None, run_id: str,
                     waiting: Sequence[dt.date] = ()) -> str:
    lines = [f"## Ingest {mode}, run `{run_id}`", ""]
    if market_line:
        lines.append(f"- Market data: {market_line}")
    lines.append(f"- Bulletins written: {len(out.ok)} days, {out.rows_merged} prices merged")
    if out.ok:
        lines.append(f"- First and last day written: {out.ok[0]} and {out.ok[-1]}")
    if waiting:
        lines.append(f"- **Left for the next runs:** {len(waiting)} days, {waiting[0]} to {waiting[-1]}")
    lines.append(f"- Failed days: {len(out.failed)}")
    if out.stopped_at:
        lines.append(f"- **Stopped at {out.stopped_at}. Nothing from that day or later was written.**")
    for day, errors in list(out.failed.items())[:50]:
        lines.append(f"  - {day}: {'; '.join(e[:200] for e in errors)}")
    if out.warned:
        lines.append(f"- Days with warnings: {len(out.warned)}")
    return "\n".join(lines) + "\n"


def llm_fallback():
    """The fallback for the daily run, when a Groq key is set. Backfills never use it."""
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        return None
    from fuelmon import fallback
    return lambda path, day, previous: fallback.extract(path, day, previous, key)


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="mode", required=True)
    sub.add_parser("daily")
    sub.add_parser("refinery-history")
    bf = sub.add_parser("backfill")
    bf.add_argument("--start", type=dt.date.fromisoformat)
    bf.add_argument("--end", type=dt.date.fromisoformat)
    bf.add_argument("--days", default="", help="comma separated days, instead of --start and --end")
    ap.add_argument("--summary", type=Path, default=Path("ingest_summary.md"))
    ap.add_argument("--result", type=Path, default=Path("ingest_result.json"))
    ap.add_argument("--cache", type=Path, default=None)
    args = ap.parse_args(argv)

    client = None
    try:
        client = Client.from_env()
        store = Store(client)
        store.ensure_tables()
    except DatabricksError as exc:
        # Written so the issue says why. The message never holds the token.
        detail = f"\n- {client.diagnose()}" if client is not None else ""
        args.summary.write_text(f"## Ingest {args.mode}\n\n- **Could not reach Databricks:** {exc}{detail}\n",
                                encoding="utf-8")
        raise
    if args.mode == "refinery-history":
        text = f"## Ingest {args.mode}, run `{store.run_id}`\n\n- {load_refinery(store, 'mirror')}\n"
        args.summary.write_text(text, encoding="utf-8")
        print(text)
        return 0
    available = download.bulletins_by_day()
    cache = args.cache or Path(tempfile.mkdtemp(prefix="bulletins-"))

    market_line = None
    waiting: list[dt.date] = []
    refinery_overdue = False
    if args.mode == "daily":
        refinery_line, refinery_overdue = load_daily_refinery(store)
        market_line = load_market(store) + "\n- " + refinery_line
        days, waiting = daily_days(available, store.last_ok_day())
        out = process(days, available, store, cache, stop_on_failure=True, fallback=llm_fallback())
    else:
        if args.days.strip():
            wanted = {dt.date.fromisoformat(x.strip()) for x in args.days.split(",") if x.strip()}
            days = sorted(d for d in available if d in wanted)
        elif args.start and args.end:
            days = sorted(d for d in available if args.start <= d <= args.end)
        else:
            ap.error("backfill needs --days, or --start and --end")
        out = process(days, available, store, cache, stop_on_failure=False)

    text = summary_markdown(args.mode, out, market_line, store.run_id, waiting)
    args.summary.write_text(text, encoding="utf-8")
    args.result.write_text(json.dumps({
        "mode": args.mode, "run_id": store.run_id, "days_requested": [d.isoformat() for d in days],
        "days_waiting": [d.isoformat() for d in waiting],
        "days_written": [d.isoformat() for d in out.ok], "failed": out.failed, "warnings": out.warned,
        "rows_merged": out.rows_merged, "stopped_at": out.stopped_at.isoformat() if out.stopped_at else None,
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(text)
    return 1 if out.failed or refinery_overdue else 0


if __name__ == "__main__":
    raise SystemExit(main())
