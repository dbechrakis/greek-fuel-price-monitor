"""Build the daily snapshot the API serves.

    python -m fuelmon.snapshot --out snapshot.json

Reads the stored prices and market data, loads the champion model of the registry, and writes one JSON file:
the last HISTORY_DAYS of prices and a 1 to 7 day forecast (model and naive) for every prefecture and fuel, with the
model version and the last data day. The API needs nothing else, so it needs no database and no model library.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
from pathlib import Path

import pandas as pd

from fuelmon import model
from fuelmon.features import Causal

SCHEMA_VERSION = 1
HISTORY_DAYS = 90


def build(prices: pd.DataFrame, market: pd.DataFrame, fitted, model_info: dict,
          now: dt.datetime | None = None) -> dict:
    origin = prices.index[-1]
    c = Causal(prices, market)
    rows = c.at(origin)
    rows["model"] = model.forecast(fitted, c, rows, origin)
    history = prices.iloc[-HISTORY_DAYS:]
    series: dict[str, dict[str, dict]] = {}
    for i, (prefecture, fuel) in enumerate(prices.columns):
        col = history[(prefecture, fuel)]
        points = [[d.date().isoformat(), round(float(v), 3)] for d, v in col.items() if not math.isnan(v)]
        f = rows[rows["series"] == i].sort_values("horizon")
        if not points and f.empty:
            continue
        series.setdefault(prefecture, {})[fuel] = {
            "history": points,
            "forecast": [{"horizon": int(r.horizon), "day": r.target_day.date().isoformat(),
                          "price": round(float(r.model), 3), "naive": round(float(r.last), 3)}
                         for r in f.itertuples()],
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": (now or dt.datetime.now(dt.timezone.utc)).isoformat(timespec="seconds"),
        "data_last_day": origin.date().isoformat(),
        "model": model_info,
        "series": series,
    }


def main(argv: list[str] | None = None) -> int:
    from fuelmon import registry
    from fuelmon.store import Database
    from fuelmon.train import load

    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("snapshot.json"))
    args = ap.parse_args(argv)
    db = Database.open()
    prices, market = load(db)
    champion = registry.champion(db.root)
    snap = build(prices, market, champion.fitted, {"name": registry.NAME, "alias": "champion", "version": champion.version})
    args.out.write_text(json.dumps(snap, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"snapshot for {snap['data_last_day']}, model version {champion.version}, {len(snap['series'])} prefectures")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
