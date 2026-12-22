"""Daily monitoring: keep every forecast that was served, score it once the real price is known, and publish a page.

    python -m fuelmon.monitor record --snapshot snapshot.json
    python -m fuelmon.monitor report --snapshot snapshot.json --out site
    python -m fuelmon.monitor page --snapshot snapshot.json --last-report monitor.json --out site

`record` writes the forecasts of a snapshot into forecasts_served. `report` scores the served forecasts whose target
day has a price, checks the alert rule of VALIDATION.md entry 16, and writes site/index.html, site/data.js, site/monitor.json
and, when a rule fires, alerts.md (the workflow opens an issue from it). `page` rebuilds the page from the files
published last, without the database.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import pandas as pd

from fuelmon.page import render

STALE_DAYS = 3          # alert when the last data day is older than this
WINDOW_DAYS = 28        # target days scored, ending at the last data day
MIN_SCORED_DAYS = 14    # target days needed before a horizon can alert
ALERT_RATIO = 1.5       # alert when live MAE is above this times the backtest MAE, per horizon
RESULTS = Path("results")


def served_rows(snap: dict) -> list[list]:
    """One row per forecast in the snapshot: origin, horizon, target day, prefecture, fuel, price, naive, version."""
    origin = snap["data_last_day"]
    version = str(snap["model"]["version"])
    return [[origin, f["horizon"], f["day"], prefecture, fuel, f["price"], f["naive"], version]
            for prefecture, fuels in snap["series"].items()
            for fuel, s in fuels.items()
            for f in s["forecast"]]


def score(scored: pd.DataFrame, last_day: dt.date) -> dict:
    """scored: horizon, target_day, model, naive, actual. Live MAE per horizon over the window ending at last_day."""
    start = last_day - dt.timedelta(days=WINDOW_DAYS - 1)
    w = scored[(scored["target_day"] >= start) & (scored["target_day"] <= last_day)]
    out = {}
    for h in range(1, 8):
        g = w[w["horizon"] == h]
        out[str(h)] = {
            "scored_days": int(g["target_day"].nunique()),
            "forecasts": int(len(g)),
            "mae_model": float((g["model"] - g["actual"]).abs().mean()) if len(g) else None,
            "mae_naive": float((g["naive"] - g["actual"]).abs().mean()) if len(g) else None,
        }
    return out


def check(live: dict, backtest: dict, data_last_day: dt.date, today: dt.date) -> list[str]:
    """The rule of entry 16. Returns one sentence per alert."""
    alerts = []
    age = (today - data_last_day).days
    if age > STALE_DAYS:
        alerts.append(f"The last data day is {data_last_day}, more than {STALE_DAYS} days before this report.")
    for h, s in live.items():
        bt = backtest["by_horizon"][h]["mae_model"]
        if s["scored_days"] >= MIN_SCORED_DAYS and s["mae_model"] > ALERT_RATIO * bt:
            alerts.append(f"Horizon {h}: live MAE {s['mae_model'] * 100:.2f} c/l over {s['scored_days']} days is above "
                          f"{ALERT_RATIO} times the backtest MAE of {bt * 100:.2f} c/l.")
    return alerts


def load_scored(client) -> pd.DataFrame:
    from fuelmon.store import SCHEMA
    rows = client.sql(f"""
        SELECT f.horizon, f.target_day, f.price, f.naive, p.price
        FROM {SCHEMA}.forecasts_served f JOIN {SCHEMA}.prices_silver p
          ON p.day = f.target_day AND p.prefecture = f.prefecture AND p.fuel = f.fuel
        WHERE f.target_day > date_sub(current_date(), 60)""")
    df = pd.DataFrame(rows, columns=["horizon", "target_day", "model", "naive", "actual"])
    df["horizon"] = df["horizon"].astype(int)
    df["target_day"] = pd.to_datetime(df["target_day"]).dt.date
    for c in ("model", "naive", "actual"):
        df[c] = df[c].astype(float)
    return df


def build_report(snap: dict, scored: pd.DataFrame, today: dt.date, results: Path | None = None,
                 briefs: list | None = None) -> dict:
    results = results or RESULTS
    last_day = dt.date.fromisoformat(snap["data_last_day"])
    backtest = json.loads((results / "backtest.json").read_text(encoding="utf-8"))
    margin = json.loads((results / "margin.json").read_text(encoding="utf-8"))
    passthrough = json.loads((results / "passthrough.json").read_text(encoding="utf-8"))
    live = score(scored, last_day)
    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "rule": "VALIDATION.md entry 16",
        "data_last_day": snap["data_last_day"],
        "model_version": str(snap["model"]["version"]),
        "window": [str(last_day - dt.timedelta(days=WINDOW_DAYS - 1)), str(last_day)],
        "live": live,
        "backtest_mae_model": {h: backtest["by_horizon"][h]["mae_model"] for h in live},
        "alerts": check(live, backtest, last_day, today),
        "margin_flags": margin["flagged"],
        "margin_window": margin["window"],
        "passthrough_primary": passthrough["primary"],
        "briefs": briefs or [],
    }


def write_page(out: Path, snap: dict, report: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    page, data = render(snap, report, STALE_DAYS, MIN_SCORED_DAYS)
    (out / "monitor.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / "data.js").write_text(data, encoding="utf-8")


def refresh(report: dict, snap: dict, today: dt.date, results: Path | None = None, briefs: list | None = None) -> dict:
    """An older report with today's alerts and the committed studies. The live errors stay as they were last scored."""
    results = results or RESULTS
    margin, passthrough, backtest = (json.loads((results / f"{n}.json").read_text(encoding="utf-8"))
                                     for n in ("margin", "passthrough", "backtest"))
    last_day = dt.date.fromisoformat(snap["data_last_day"])
    return {**report, "alerts": check(report["live"], backtest, last_day, today), "margin_flags": margin["flagged"],
            "margin_window": margin["window"], "passthrough_primary": passthrough["primary"],
            "briefs": briefs if briefs is not None else report.get("briefs") or []}


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["record", "report", "page"])
    ap.add_argument("--snapshot", type=Path, default=Path("snapshot.json"))
    ap.add_argument("--out", type=Path, default=Path("site"))
    ap.add_argument("--briefs", type=Path, default=Path("briefs.json"))
    ap.add_argument("--last-report", type=Path, help="for page: the monitor.json published last")
    args = ap.parse_args(argv)
    snap = json.loads(args.snapshot.read_text(encoding="utf-8"))
    briefs = json.loads(args.briefs.read_text(encoding="utf-8")) if args.briefs.exists() else None
    if args.command == "page":  # no database: the page can be rebuilt while the warehouse is down
        last = json.loads(args.last_report.read_text(encoding="utf-8"))
        write_page(args.out, snap, refresh(last, snap, dt.date.today(), briefs=briefs))
        return 0
    from fuelmon.databricks import Client

    client = Client.from_env()
    if args.command == "record":
        from fuelmon.store import Store
        store = Store(client)
        store.ensure_tables()
        print(f"recorded {store.write_forecasts(served_rows(snap))} forecasts made on {snap['data_last_day']}")
        return 0
    report = build_report(snap, load_scored(client), dt.date.today(), briefs=briefs)
    write_page(args.out, snap, report)
    Path("alerts.md").write_text("".join(f"- {a}\n" for a in report["alerts"]), encoding="utf-8")
    print(json.dumps({"alerts": report["alerts"], "live": report["live"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
