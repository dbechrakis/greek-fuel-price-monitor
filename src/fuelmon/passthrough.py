"""How fast, and how evenly, cost changes reach the price: question 1.

Two stages, each with the same asymmetric error correction model:

    stage 1: Brent in EUR per litre      -> ex refinery price (mean of ELPE and Motor Oil)
    stage 2: ex refinery price            -> pump price (mean over a group of prefectures)

For an output y and an input x, both daily:

    long run:   y_t = a + b x_t + u_t                                         (OLS)
    short run:  dy_t = c + sum_k (p_k dx+_{t-k} + n_k dx-_{t-k}) + sum_j f_j dy_{t-j}
                       + l_up min(u_{t-1}, 0) + l_down max(u_{t-1}, 0) + e_t

dx+ and dx- are the rises and falls of x. A price below its long run level (u < 0) is
pulled up at rate l_up, one above it is pulled down at rate l_down. The response to a
permanent step of +1 and of -1 in x is simulated from the fitted model, as a share of
the long run pass-through b. The asymmetry is the share reached after 7 days for a rise
minus the share for a fall, with a moving block bootstrap interval.

The rules, the regimes and the primary tests are fixed in VALIDATION.md entry 12.

    python -m fuelmon.passthrough --out results/passthrough.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

LITRES_PER_BARREL = 158.987294928
FUELS = ("u95", "diesel", "autogas")
ISLANDS = frozenset({
    "ΔΩΔΕΚΑΝΗΣΟΥ", "ΖΑΚΥΝΘΟΥ", "ΗΡΑΚΛΕΙΟΥ", "ΚΕΡΚΥΡΑΣ", "ΚΕΦΑΛΛΗΝΙΑΣ", "ΚΥΚΛΑΔΩΝ", "ΛΑΣΙΘΙΟΥ",
    "ΛΕΣΒΟΥ", "ΛΕΥΚΑΔΟΣ", "ΡΕΘΥΜΝΗΣ", "ΣΑΜΟΥ", "ΧΑΝΙΩΝ", "ΧΙΟΥ",
})
# Days in these windows, and rows whose lags reach into them, are left out of the main fit.
REGIMES = {
    "2022": (dt.date(2022, 2, 24), dt.date(2022, 12, 31)),  # invasion of Ukraine, pump subsidy for diesel
    "2026": (dt.date(2026, 2, 28), None),                    # strikes on Iran, Hormuz crisis, pump subsidy for diesel
}
START = dt.date(2019, 1, 1)
LAGS_X = 14
LAGS_Y = 7
HORIZON = 7
SIM_DAYS = 60
BLOCK = 28
BOOTSTRAP = 1000
MIN_SHARE = 0.8         # share of a group's prefectures that must report on a day
ADF_LAGS = 7
ADF_CRITICAL_5 = -3.34  # MacKinnon (2010), residuals of a regression with a constant and one regressor
PRIMARY = (("stage2", "u95", "national"), ("stage2", "diesel", "national"))


# ----- series -----------------------------------------------------------------------------

def brent_per_litre(brent_eur: pd.Series) -> pd.Series:
    """Brent in EUR per barrel to EUR per litre, carried over days without trading."""
    return brent_eur.ffill() / LITRES_PER_BARREL


def refinery_series(rows: pd.DataFrame, fuel: str, index: pd.DatetimeIndex) -> pd.Series:
    """Mean of the refineries per day, carried forward until the next post (the price in force).
    EUR per cubic metre becomes EUR per litre. Autogas stays in EUR per ton: the model is in levels
    and b absorbs the unit."""
    r = rows[rows["fuel"] == fuel]
    s = r.groupby(pd.to_datetime(r["day"]))["value"].mean().astype(float)
    if len(r) and (r["unit"] == "m3").all():
        s = s / 1000.0
    return s.reindex(index).ffill()


def group_members(group: str, prefectures) -> list[str]:
    if group == "national":
        return list(prefectures)
    if group == "islands":
        return [p for p in prefectures if p in ISLANDS]
    if group == "mainland":
        return [p for p in prefectures if p not in ISLANDS]
    raise ValueError(group)


def pump_series(prices: pd.DataFrame, fuel: str, members: list[str]) -> pd.Series:
    """Mean pump price of a group on each day, only where enough of the group reports. Not filled."""
    cols = [(p, fuel) for p in members if (p, fuel) in prices.columns]
    block = prices[cols]
    mean = block.mean(axis=1)
    mean[block.notna().sum(axis=1) < MIN_SHARE * len(members)] = np.nan
    return mean


def regime_mask(index: pd.DatetimeIndex, regimes=REGIMES) -> np.ndarray:
    """True on days outside every regime window."""
    days = index.date
    keep = np.ones(len(index), dtype=bool)
    for first, last in regimes.values():
        inside = days >= first if last is None else (days >= first) & (days <= last)
        keep &= ~inside
    return keep


def regime_dummies(index: pd.DatetimeIndex, regimes=REGIMES) -> np.ndarray:
    cols = []
    for first, last in regimes.values():
        days = index.date
        inside = days >= first if last is None else (days >= first) & (days <= last)
        cols.append(inside.astype(float))
    return np.column_stack(cols)


# ----- model ------------------------------------------------------------------------------

def ols(X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    return beta, y - X @ beta


def long_run(y: np.ndarray, x: np.ndarray, ok: np.ndarray, extra: np.ndarray | None = None):
    """a, b (and any extra coefficients) on the rows in ok. Returns the coefficients and u on every day."""
    parts = [np.ones_like(x), x] + ([extra] if extra is not None else [])
    X = np.column_stack(parts)
    beta, _ = ols(X[ok], y[ok])
    u = y - X @ beta
    return beta, u


def design(y: np.ndarray, x: np.ndarray, u: np.ndarray, keep: np.ndarray, extra: np.ndarray | None = None):
    """Rows of the short run equation. Row t is used only if t and every day it reads back to are
    finite and in keep. Returns X, dy and the day positions of the rows."""
    n = len(y)
    dy = np.full(n, np.nan)
    dx = np.full(n, np.nan)
    dy[1:] = np.diff(y)
    dx[1:] = np.diff(x)
    back = max(LAGS_X, LAGS_Y + 1)  # dy_{t-J} reads y_{t-J-1}
    rows = []
    for t in range(back + 1, n):
        window = slice(t - back - 1, t + 1)
        if not keep[window].all() or not np.isfinite(y[window]).all() or not np.isfinite(x[window]).all():
            continue
        if not np.isfinite(u[t - 1]):
            continue
        rows.append(t)
    rows = np.array(rows, dtype=int)
    cols = [np.ones(len(rows))]
    for k in range(LAGS_X + 1):
        d = dx[rows - k]
        cols += [np.maximum(d, 0.0), np.minimum(d, 0.0)]
    for j in range(1, LAGS_Y + 1):
        cols.append(dy[rows - j])
    cols += [np.minimum(u[rows - 1], 0.0), np.maximum(u[rows - 1], 0.0)]
    if extra is not None:
        cols += [extra[rows, i] for i in range(extra.shape[1])]
    return np.column_stack(cols), dy[rows], rows


@dataclass(frozen=True)
class Ecm:
    coef: np.ndarray

    @property
    def rise(self) -> np.ndarray:
        return self.coef[1:2 * (LAGS_X + 1):2]

    @property
    def fall(self) -> np.ndarray:
        return self.coef[2:2 * (LAGS_X + 1) + 1:2]

    @property
    def ar(self) -> np.ndarray:
        s = 1 + 2 * (LAGS_X + 1)
        return self.coef[s:s + LAGS_Y]

    @property
    def l_up(self) -> float:
        return float(self.coef[1 + 2 * (LAGS_X + 1) + LAGS_Y])

    @property
    def l_down(self) -> float:
        return float(self.coef[2 + 2 * (LAGS_X + 1) + LAGS_Y])


def simulate(ecm: Ecm, b: float, step: float, days: int = SIM_DAYS) -> np.ndarray:
    """Share of the long run pass-through reached on days 0..days after a permanent step in x on day 0.
    Starts at the long run level. The intercept and any regime terms are left out: this is the
    response to the step alone."""
    rise, fall, ar = ecm.rise, ecm.fall, ecm.ar
    dx = np.zeros(days + 1)
    dx[0] = step
    dy = np.zeros(days + 1)
    y = np.zeros(days + 1)
    u_prev = 0.0
    for t in range(days + 1):
        v = 0.0
        for k in range(LAGS_X + 1):
            if t - k >= 0:
                d = dx[t - k]
                v += rise[k] * max(d, 0.0) + fall[k] * min(d, 0.0)
        for j in range(1, LAGS_Y + 1):
            if t - j >= 0:
                v += ar[j - 1] * dy[t - j]
        v += ecm.l_up * min(u_prev, 0.0) + ecm.l_down * max(u_prev, 0.0)
        dy[t] = v
        y[t] = (y[t - 1] if t else 0.0) + v
        u_prev = y[t] - b * step
    return y / (b * step)


def half_life(share: np.ndarray) -> int | None:
    """First day the share reaches one half, or None within the simulated days."""
    hit = np.nonzero(share >= 0.5)[0]
    return int(hit[0]) if len(hit) else None


def adf_t(u: np.ndarray, rows_ok: np.ndarray, lags: int = ADF_LAGS) -> float:
    """t statistic of rho in du_t = rho u_{t-1} + sum_i g_i du_{t-i} + e, on days where the whole
    window is usable. Compared with ADF_CRITICAL_5 (Engle and Granger residual test)."""
    du = np.full(len(u), np.nan)
    du[1:] = np.diff(u)
    ts = [t for t in range(lags + 1, len(u))
          if rows_ok[t - lags - 1:t + 1].all() and np.isfinite(u[t - lags - 1:t + 1]).all()]
    ts = np.array(ts, dtype=int)
    X = np.column_stack([u[ts - 1]] + [du[ts - i] for i in range(1, lags + 1)])
    y = du[ts]
    beta, e = ols(X, y)
    s2 = e @ e / (len(y) - X.shape[1])
    se = np.sqrt(s2 * np.linalg.inv(X.T @ X)[0, 0])
    return float(beta[0] / se)


def block_indices(n: int, block: int, rng: np.random.Generator) -> np.ndarray:
    starts = rng.integers(0, max(n - block, 0) + 1, size=int(np.ceil(n / block)))
    return np.concatenate([np.arange(s, min(s + block, n)) for s in starts])[:n]


def summarise_response(ecm: Ecm, b: float) -> dict:
    up, down = simulate(ecm, b, 1.0), simulate(ecm, b, -1.0)
    return {"share_rise_day7": float(up[HORIZON]), "share_fall_day7": float(down[HORIZON]),
            "asymmetry_day7": float(up[HORIZON] - down[HORIZON]),
            "half_life_rise": half_life(up), "half_life_fall": half_life(down)}


def estimate(y: pd.Series, x: pd.Series, main: bool = True, bootstrap: int = BOOTSTRAP, seed: int = 0) -> dict:
    """One stage for one series. main=True leaves the regime windows out. main=False uses every day
    with a level dummy per regime in both equations."""
    idx = y.index
    yv, xv = y.to_numpy(float), x.to_numpy(float)
    finite = np.isfinite(yv) & np.isfinite(xv)
    if main:
        keep, extra = regime_mask(idx), None
    else:
        keep, extra = np.ones(len(idx), dtype=bool), regime_dummies(idx)
    lr, u = long_run(yv, xv, finite & keep, extra)
    b = float(lr[1])
    X, dy, rows = design(yv, xv, u, keep, extra)
    coef, _ = ols(X, dy)
    point = summarise_response(Ecm(coef), b)
    rng = np.random.default_rng(seed)
    draws = {k: [] for k in ("asymmetry_day7", "share_rise_day7", "share_fall_day7", "half_life_rise", "half_life_fall")}
    for _ in range(bootstrap):
        i = block_indices(len(dy), BLOCK, rng)
        c, _ = ols(X[i], dy[i])
        r = summarise_response(Ecm(c), b)
        for k in draws:
            draws[k].append(np.nan if r[k] is None else r[k])
    intervals = {k: [float(np.nanpercentile(v, 2.5)), float(np.nanpercentile(v, 97.5))] for k, v in draws.items()}
    t = adf_t(u, finite & keep)
    cointegrated = t < ADF_CRITICAL_5
    lo, hi = intervals["asymmetry_day7"]
    if not cointegrated:
        verdict = "no long run relation found, asymmetry not read"
    elif lo > 0:
        verdict = "rises pass through faster"
    elif hi < 0:
        verdict = "falls pass through faster"
    else:
        verdict = "no asymmetry found at 7 days"
    return {
        "first_day": str(idx[rows[0]].date()), "last_day": str(idx[rows[-1]].date()), "rows": int(len(rows)),
        "long_run_b": b, "adf_t": t, "cointegrated": bool(cointegrated),
        "l_up": Ecm(coef).l_up, "l_down": Ecm(coef).l_down,
        **point, "intervals_95": intervals, "verdict": verdict,
    }


def run(prices: pd.DataFrame, brent_eur: pd.Series, refinery_rows: pd.DataFrame, bootstrap: int = BOOTSTRAP) -> dict:
    idx = pd.date_range(pd.Timestamp(START), prices.index.max(), freq="D")
    prices = prices.reindex(idx)
    brent = brent_per_litre(brent_eur.reindex(pd.date_range(brent_eur.index.min(), idx.max(), freq="D"))).reindex(idx)
    prefectures = sorted({p for p, _ in prices.columns})
    out: dict = {"stage1": {}, "stage2": {}, "robustness_full_sample_with_regime_dummies": {"stage1": {}, "stage2": {}}}
    for fuel in FUELS:
        ref = refinery_series(refinery_rows, fuel, idx)
        out["stage1"][fuel] = estimate(ref, brent, True, bootstrap)
        out["robustness_full_sample_with_regime_dummies"]["stage1"][fuel] = estimate(ref, brent, False, bootstrap)
        out["stage2"][fuel] = {}
        out["robustness_full_sample_with_regime_dummies"]["stage2"][fuel] = {}
        for group in ("national", "mainland", "islands"):
            pump = pump_series(prices, fuel, group_members(group, prefectures))
            out["stage2"][fuel][group] = estimate(pump, ref, True, bootstrap)
            out["robustness_full_sample_with_regime_dummies"]["stage2"][fuel][group] = estimate(pump, ref, False, bootstrap)
    out["primary"] = {f"{s} {f} {g}": out[s][f][g]["verdict"] for s, f, g in PRIMARY}
    return out


# ----- entry point ------------------------------------------------------------------------

def load_inputs(client) -> tuple[pd.DataFrame, pd.Series, pd.DataFrame]:
    from fuelmon import train
    from fuelmon.store import SCHEMA

    prices, market = train.load(client)
    rows = client.sql(f"SELECT day, fuel, vendor, value, unit FROM {SCHEMA}.refinery_daily")
    refinery_rows = pd.DataFrame(rows, columns=["day", "fuel", "vendor", "value", "unit"])
    refinery_rows["value"] = refinery_rows["value"].astype(float)
    return prices, market["brent_eur"], refinery_rows


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("results/passthrough.json"))
    ap.add_argument("--bootstrap", type=int, default=BOOTSTRAP)
    args = ap.parse_args(argv)
    from fuelmon.databricks import Client

    prices, brent_eur, refinery_rows = load_inputs(Client.from_env())
    result = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "code_commit": os.environ.get("GITHUB_SHA", "local"),
        "rule": "VALIDATION.md entry 12",
        "settings": {"start": START.isoformat(), "lags_x": LAGS_X, "lags_y": LAGS_Y, "horizon_days": HORIZON,
                     "block": BLOCK, "bootstrap": args.bootstrap, "min_share": MIN_SHARE,
                     "adf_lags": ADF_LAGS, "adf_critical_5": ADF_CRITICAL_5,
                     "regimes": {k: [a.isoformat(), b.isoformat() if b else None] for k, (a, b) in REGIMES.items()},
                     "islands": sorted(ISLANDS)},
        "data_last_day": str(prices.index.max().date()),
        **run(prices, brent_eur, refinery_rows, args.bootstrap),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result["primary"], indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
