"""Daily monitoring: keep every forecast that was served, score it once the real price is known, and publish a page.

    python -m fuelmon.monitor record --snapshot snapshot.json
    python -m fuelmon.monitor report --snapshot snapshot.json --out site

`record` writes the forecasts of a snapshot into forecasts_served. `report` scores the served forecasts whose target
day has a price, checks the alert rule of VALIDATION.md entry 16, and writes site/index.html, site/monitor.json and,
when a rule fires, alerts.md (the workflow opens an issue from it).
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import sys
from pathlib import Path

import pandas as pd

STALE_DAYS = 3          # alert when the last data day is older than this
WINDOW_DAYS = 28        # target days scored, ending at the last data day
MIN_SCORED_DAYS = 14    # target days needed before a horizon can alert
ALERT_RATIO = 1.5       # alert when live MAE is above this times the backtest MAE, per horizon
RESULTS = Path("results")
API_URL = "https://fuel-forecast-api.orangepond-baf85580.germanywestcentral.azurecontainerapps.io"
REPO_URL = "https://github.com/dbechrakis/greek-fuel-price-monitor"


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


def _cents(v) -> str:
    return "" if v is None else f"{v * 100:.2f}"


def render(report: dict) -> str:
    e = html.escape
    status = ("<p class=bad><b>Alert.</b> " + " ".join(e(a) for a in report["alerts"]) + "</p>") if report["alerts"] \
        else "<p class=ok><b>No alert.</b> Data is fresh and live errors are within the rule.</p>" \
        if any(s["scored_days"] >= MIN_SCORED_DAYS for s in report["live"].values()) \
        else (f"<p class=ok><b>No alert.</b> Data is fresh. Fewer than {MIN_SCORED_DAYS} days are scored at every "
              "horizon, so the error rule cannot fire yet.</p>")
    rows = "".join(
        f"<tr><td>{h}</td><td>{s['scored_days']}</td><td>{_cents(s['mae_model'])}</td><td>{_cents(s['mae_naive'])}</td>"
        f"<td>{_cents(report['backtest_mae_model'][h])}</td></tr>" for h, s in report["live"].items())
    flags = "".join(f"<li>{e(f['prefecture'])}, {e(f['fuel'])}: {f['relative_margin_window'] * 100:.1f} c/l above "
                    f"peers, against {f['relative_margin_history'] * 100:.1f} before</li>" for f in report["margin_flags"])
    briefs = report.get("briefs") or []
    latest = {}
    for b in briefs:
        for lang, w in b["languages"].items():
            if w["published"]:
                latest[lang] = (b["data_last_day"], w["text"])
    brief_html = "".join(f"<h3>{'Ελληνικά' if lang == 'el' else 'English'}, data to {e(day)}</h3><p>{e(text)}</p>"
                         for lang, (day, text) in sorted(latest.items())) or "<p>No brief published yet.</p>"
    checks = "".join(f"<tr><td>{e(b['data_last_day'])}</td><td>{e(lang)}</td><td>{w['numbers']}</td>"
                     f"<td>{len(w['flagged'])}</td><td>{'yes' if w['published'] else 'no'}</td></tr>"
                     for b in briefs[-8:] for lang, w in b["languages"].items())
    verdicts = "".join(f"<li>{e(k)}: {e(v)}</li>" for k, v in report["passthrough_primary"].items())
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Greek fuel price monitor</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:52rem;margin:2rem auto;padding:0 1rem;color:#222}}
table{{border-collapse:collapse}}td,th{{border-bottom:1px solid #ddd;padding:.3rem .8rem;text-align:right}}
.ok{{background:#e8f5e9;padding:.6rem}}.bad{{background:#fdecea;padding:.6rem}}small{{color:#666}}</style></head>
<body>
<h1>Greek fuel price monitor</h1>
<p>Data to <b>{e(report['data_last_day'])}</b>. Model version {e(report['model_version'])}. Updated {e(report['generated_at'])}.</p>
{status}
<p class=bad id=stale hidden></p>
<script>
// The page is rebuilt only when the pipeline runs, so the age of the data is worked out when the page is read.
const age = Math.floor((Date.now() - Date.parse("{e(report['data_last_day'])}")) / 864e5);
if (age > {STALE_DAYS}) {{
  const p = document.getElementById("stale");
  p.textContent = `The last data day is ${{age}} days ago. The daily run has not brought newer data.`;
  p.hidden = false;
  document.querySelector(".ok")?.remove();
}}
</script>
<h2>Live forecast error</h2>
<p>Mean absolute error in cents per litre, on target days from {e(report['window'][0])} to {e(report['window'][1])}, against the backtest.</p>
<table><tr><th>Horizon (days)</th><th>Days scored</th><th>Model</th><th>Naive</th><th>Model, backtest</th></tr>{rows}</table>
<h2>Prefectures with a persistently high margin</h2>
<ul>{flags or '<li>None flagged.</li>'}</ul>
<small>Margins from {e(report['margin_window'][0])} to {e(report['margin_window'][1])}, a study run by hand and not updated daily.
A flag means the margin moved apart from its peers and its own past, not why.</small>
<h2>Weekly brief</h2>
{brief_html}
<small>Written by an LLM that may only use numbers returned by tools. A checker flags any other number, and a brief
with a flag is not published (VALIDATION.md entry 18).</small>
<table><tr><th>Data to</th><th>Language</th><th>Numbers</th><th>Flagged</th><th>Published</th></tr>{checks}</table>
<h2>Pass-through, rises against falls</h2>
<ul>{verdicts}</ul>
<p><a href="{API_URL}/docs">API</a> · <a href="{REPO_URL}">Code and method</a> · <a href="monitor.json">This page as JSON</a></p>
</body></html>
"""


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


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["record", "report"])
    ap.add_argument("--snapshot", type=Path, default=Path("snapshot.json"))
    ap.add_argument("--out", type=Path, default=Path("site"))
    ap.add_argument("--briefs", type=Path, default=Path("briefs.json"))
    args = ap.parse_args(argv)
    from fuelmon.databricks import Client

    snap = json.loads(args.snapshot.read_text(encoding="utf-8"))
    client = Client.from_env()
    if args.command == "record":
        from fuelmon.store import Store
        store = Store(client)
        store.ensure_tables()
        print(f"recorded {store.write_forecasts(served_rows(snap))} forecasts made on {snap['data_last_day']}")
        return 0
    briefs = json.loads(args.briefs.read_text(encoding="utf-8")) if args.briefs.exists() else []
    report = build_report(snap, load_scored(client), dt.date.today(), briefs=briefs)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "monitor.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (args.out / "index.html").write_text(render(report), encoding="utf-8")
    Path("alerts.md").write_text("".join(f"- {a}\n" for a in report["alerts"]), encoding="utf-8")
    print(json.dumps({"alerts": report["alerts"], "live": report["live"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
