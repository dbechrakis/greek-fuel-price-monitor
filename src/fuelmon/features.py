"""Features for a 1 to 7 day ahead forecast of each prefecture and fuel.

Data layout:

* prices: DataFrame, index = every calendar day, columns = (prefecture, fuel), price in EUR per litre,
  NaN where no bulletin or no price.
* market: DataFrame, same daily index, columns brent_eur (EUR per barrel) and eurusd (USD per EUR),
  NaN on days with no value.

At a forecast origin t, the bulletin of day t is known (it is published on t+1, and the forecast is made
then). Only information dated t or earlier is used. Brent is taken with a lag of BRENT_LAG_DAYS, because
the FRED series is published with a delay of several days. EUR/USD is taken from the day before.

Every transform here is causal: forward fill and shifts only look back. tests/test_forecast.py checks that
changing anything after the origin cannot change a feature.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from fuelmon.parse_bulletin import FUELS
from fuelmon.prefectures import PREFECTURES

HORIZONS = tuple(range(1, 8))
BRENT_LAG_DAYS = 7
EURUSD_LAG_DAYS = 1
PRICE_LAGS = (1, 7, 14, 28)
BRENT_CHANGES = (3, 7, 14, 28)
MAX_AGE_DAYS = 14  # a series whose last price is older than this is not forecast

PREFECTURE_CODE = {p: i for i, p in enumerate(PREFECTURES)}
FUEL_CODE = {f: i for i, f in enumerate(FUELS)}
CATEGORICAL = ["prefecture_code", "fuel_code"]
FEATURES = CATEGORICAL + [
    "horizon", "target_dow", "last", "age",
    *[f"d{k}" for k in PRICE_LAGS],
    "brent_eur", *[f"brent_d{k}" for k in BRENT_CHANGES], "eurusd",
]


def daily_panel(records: pd.DataFrame) -> pd.DataFrame:
    """Long rows (day, prefecture, fuel, price) to the wide daily panel. Missing days become NaN rows."""
    wide = records.pivot_table(index="day", columns=["prefecture", "fuel"], values="price", aggfunc="last")
    wide.index = pd.to_datetime(wide.index)
    full = pd.date_range(wide.index.min(), wide.index.max(), freq="D")
    return wide.reindex(full).astype(float)


def market_panel(brent: pd.Series, eurusd: pd.Series, index: pd.DatetimeIndex) -> pd.DataFrame:
    """brent in USD per barrel and eurusd in USD per EUR, both indexed by day, to one daily frame."""
    m = pd.DataFrame({"brent_usd": brent, "eurusd": eurusd})
    m.index = pd.to_datetime(m.index)
    full = pd.date_range(min(m.index.min(), index.min()), max(m.index.max(), index.max()), freq="D")
    m = m.reindex(full)
    # Both are needed on the same day to convert. Each is filled from its own past first.
    m["brent_eur"] = m["brent_usd"].ffill() / m["eurusd"].ffill()
    m.loc[m["brent_usd"].isna(), "brent_eur"] = np.nan
    return m[["brent_eur", "eurusd"]]


class Causal:
    """Causal transforms computed once on the full panel, then read at any origin."""

    def __init__(self, prices: pd.DataFrame, market: pd.DataFrame):
        self.columns = prices.columns
        self.filled = prices.ffill()
        seen = prices.notna()
        # Days since the last observed price, per series.
        last_seen = pd.DataFrame(np.where(seen, np.arange(len(prices))[:, None], np.nan),
                                 index=prices.index, columns=prices.columns).ffill()
        self.age = np.arange(len(prices))[:, None] - last_seen
        self.brent = market["brent_eur"].ffill()
        self.eurusd = market["eurusd"].ffill()

    def at(self, origin: pd.Timestamp, horizons=HORIZONS) -> pd.DataFrame:
        """One row per series and horizon, for a forecast made with data up to `origin`."""
        i = self.filled.index.get_loc(origin)
        last = self.filled.iloc[i].to_numpy()
        age = self.age.iloc[i].to_numpy()
        lags = {k: last - (self.filled.iloc[i - k].to_numpy() if i - k >= 0 else np.full_like(last, np.nan))
                for k in PRICE_LAGS}
        b_day = origin - pd.Timedelta(days=BRENT_LAG_DAYS)
        brent_now = self.brent.get(b_day, np.nan)
        brent_changes = {k: brent_now - self.brent.get(b_day - pd.Timedelta(days=k), np.nan) for k in BRENT_CHANGES}
        eurusd = self.eurusd.get(origin - pd.Timedelta(days=EURUSD_LAG_DAYS), np.nan)

        prefs = np.array([PREFECTURE_CODE.get(p, -1) for p, _ in self.columns])
        fuels = np.array([FUEL_CODE.get(f, -1) for _, f in self.columns])
        frames = []
        for h in horizons:
            frames.append(pd.DataFrame({
                "series": np.arange(len(self.columns)),
                "prefecture_code": prefs, "fuel_code": fuels,
                "horizon": h, "target_dow": (origin + pd.Timedelta(days=h)).day_of_week,
                "last": last, "age": age,
                **{f"d{k}": v for k, v in lags.items()},
                "brent_eur": brent_now, **{f"brent_d{k}": v for k, v in brent_changes.items()},
                "eurusd": eurusd,
            }))
        out = pd.concat(frames, ignore_index=True)
        out["origin"] = origin
        out["target_day"] = origin + pd.to_timedelta(out["horizon"], unit="D")
        return out[(out["age"] <= MAX_AGE_DAYS) & out["last"].notna()].reset_index(drop=True)


def attach_actuals(rows: pd.DataFrame, prices: pd.DataFrame) -> pd.DataFrame:
    """Add the observed price on the target day. Rows whose target day has no price are dropped."""
    values = prices.reindex(rows["target_day"].unique())
    idx = values.index.get_indexer(rows["target_day"])
    rows = rows.copy()
    rows["actual"] = values.to_numpy()[idx, rows["series"].to_numpy()]
    return rows[rows["actual"].notna()].reset_index(drop=True)
