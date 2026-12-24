"""Weekly brief in Greek and English, written by an LLM that may only use numbers returned by tools.

    python -m fuelmon.brief --snapshot snapshot.json --out brief.json

The tools compute every number from the validated data: the daily snapshot (prices and forecasts), Brent and EUR/USD,
the ex refinery price, and the margin result. The model is called through the Groq API with the key in GROQ_API_KEY.
After writing, a checker finds every number in the text and flags any that no tool returned. A brief is published
only with no flags, under the rule of VALIDATION.md entry 18.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from statistics import median

import pandas as pd

ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
MODEL = "openai/gpt-oss-120b"
MAX_ROUNDS = 6
USER_AGENT = "greek-fuel-price-monitor"
RETRIES = 4
FUELS = ("u95", "diesel", "autogas")
FUEL_NAMES = {"u95": "unleaded 95", "diesel": "diesel", "autogas": "autogas"}


# ---------- tools: every number in a brief comes from one of these ----------

def _national(snap: dict, fuel: str) -> pd.Series:
    """National median price per day, over the prefectures with that fuel."""
    days: dict[str, list[float]] = {}
    for fuels in snap["series"].values():
        for day, price in fuels.get(fuel, {}).get("history", []):
            days.setdefault(day, []).append(price)
    return pd.Series({d: median(v) for d, v in sorted(days.items())}, dtype=float)


def _week_ago(s: pd.Series, last: str) -> tuple[str, float] | None:
    target = (dt.date.fromisoformat(last) - dt.timedelta(days=7)).isoformat()
    earlier = s[s.index <= target]
    return (earlier.index[-1], float(earlier.iloc[-1])) if len(earlier) else None


def national_week(snap: dict, fuel: str) -> dict:
    s = _national(snap, fuel)
    last = s.index[-1]
    before = _week_ago(s, last)
    out = {"fuel": fuel, "unit": "EUR per litre", "day": last, "price": round(float(s.iloc[-1]), 3)}
    if before:
        out.update({"day_before": before[0], "price_before": round(before[1], 3),
                    "change_cents": round((s.iloc[-1] - before[1]) * 100, 1),
                    "change_percent": round((s.iloc[-1] / before[1] - 1) * 100, 1)})
    return out


def prefecture_moves(snap: dict, fuel: str, top: int = 3) -> dict:
    moves = []
    for prefecture, fuels in snap["series"].items():
        h = fuels.get(fuel, {}).get("history", [])
        if not h:
            continue
        s = pd.Series({d: p for d, p in h}, dtype=float)
        before = _week_ago(s, s.index[-1])
        if before:
            moves.append({"prefecture": prefecture, "change_cents": round((s.iloc[-1] - before[1]) * 100, 1),
                          "price": round(float(s.iloc[-1]), 3)})
    moves.sort(key=lambda m: m["change_cents"])
    return {"fuel": fuel, "unit": "cents per litre over 7 days", "largest_rises": moves[::-1][:top],
            "largest_falls": moves[:top]}


def market_week(market: dict) -> dict:
    return market


def margin_flags(margin: dict) -> dict:
    return {"window": margin["window"], "rule": "high against peers and against its own past, see VALIDATION entry 14",
            "flagged": [{"prefecture": f["prefecture"], "fuel": f["fuel"],
                         "cents_above_peers": round(f["relative_margin_window"] * 100, 1),
                         "cents_above_peers_before": round(f["relative_margin_history"] * 100, 1)}
                        for f in margin["flagged"]]}


def forecast(snap: dict, fuel: str, backtest: dict) -> dict:
    by_h: dict[int, list[float]] = {}
    target_day = {}
    for fuels in snap["series"].values():
        for f in fuels.get(fuel, {}).get("forecast", []):
            by_h.setdefault(f["horizon"], []).append(f["price"])
            target_day[f["horizon"]] = f["day"]
    last = national_week(snap, fuel)
    h = max(by_h)
    p = round(median(by_h[h]), 3)
    bt = backtest["by_horizon"][str(h)]
    return {"fuel": fuel, "horizon_days": h, "target_day": target_day[h], "national_median_forecast": p,
            "change_from_last_cents": round((p - last["price"]) * 100, 1),
            "backtest_mae_cents": {"model": round(bt["mae_model"] * 100, 2), "naive": round(bt["mae_naive"] * 100, 2)},
            "model_beats_naive_in_backtest": bool(backtest["model_beats_naive"])}


TOOLS = [
    {"name": "national_week", "description": "National median pump price of a fuel on the last day and 7 days before.",
     "fuel": True},
    {"name": "prefecture_moves", "description": "Prefectures with the largest rises and falls over 7 days for a fuel.",
     "fuel": True},
    {"name": "market_week", "description": "Brent in EUR per barrel, EUR/USD and the ex refinery price, now and 7 days before.",
     "fuel": False},
    {"name": "margin_flags", "description": "Prefectures flagged for a persistently high retail margin.", "fuel": False},
    {"name": "forecast", "description": "National median forecast for a fuel 7 days ahead, with the backtest error.",
     "fuel": True},
]


def tool_specs() -> list[dict]:
    specs = []
    for t in TOOLS:
        params = {"type": "object", "properties": {}, "required": []}
        if t["fuel"]:
            params = {"type": "object", "properties": {"fuel": {"type": "string", "enum": list(FUELS)}},
                      "required": ["fuel"]}
        specs.append({"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                       "parameters": params}})
    return specs


def call_tool(name: str, args: dict, data: dict) -> dict:
    fuel = args.get("fuel")
    if name in ("national_week", "prefecture_moves", "forecast") and fuel not in FUELS:
        return {"error": f"fuel must be one of {list(FUELS)}"}
    if name == "national_week":
        return national_week(data["snapshot"], fuel)
    if name == "prefecture_moves":
        return prefecture_moves(data["snapshot"], fuel)
    if name == "market_week":
        return market_week(data["market"])
    if name == "margin_flags":
        return margin_flags(data["margin"])
    if name == "forecast":
        return forecast(data["snapshot"], fuel, data["backtest"])
    return {"error": f"unknown tool {name}"}


# ---------- checker ----------

_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
# The 95 in the fuel's name is not a number.
_NAMES = re.compile(r"(?i)\b(unleaded|αμόλυβδ\w*|βενζίν\w*|u)\s*95\b")
_NUMBER = re.compile(r"(?<![\w])[-+−]?\d+(?:[.,]\d+)?")


def numbers_in(text: str) -> list[str]:
    return _NUMBER.findall(_NAMES.sub(r"\1", _DATE.sub(" ", text)))


def returned_values(outputs: list) -> set[float]:
    """Every number in the tool outputs, plus the day, month and year of every date in them."""
    vals: set[float] = set()

    def walk(x):
        if isinstance(x, bool):
            return
        if isinstance(x, (int, float)):
            vals.add(float(x))
        elif isinstance(x, str) and _DATE.fullmatch(x):
            y, m, d = x.split("-")
            vals.update({float(y), float(m), float(d)})
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(outputs)
    return vals


def supported(token: str, values: set[float]) -> bool:
    """A written number is supported if a returned value, or 100 times it, rounds to it at the decimals written.
    Signs are ignored, since text says 'fell by 2' for a change of -2."""
    t = token.replace("−", "-").replace(",", ".").lstrip("+-")
    decimals = len(t.split(".")[1]) if "." in t else 0
    x = float(t)
    tol = 0.5 * 10 ** -decimals + 1e-9
    return any(abs(abs(v) * k - x) <= tol for v in values for k in (1, 100))


def check(text: str, outputs: list) -> dict:
    values = returned_values(outputs)
    found = numbers_in(text)
    flagged = [n for n in found if not supported(n, values)]
    return {"numbers": len(found), "flagged": flagged,
            "flag_rate": len(flagged) / len(found) if found else 0.0}


# ---------- the model ----------

PROMPTS = {
    "en": "Write a weekly brief in English, under 180 words, on Greek pump prices: what moved, where, why (Brent, "
          "EUR/USD, ex refinery price, margin flags) and the forecast. Call the tools to get every number. Use no "
          "number that a tool did not return, and do not compute new numbers such as sums or differences. Say that "
          "a margin flag is a place to look, not proof of excess profit. Plain prose, no headings, no lists.",
    "el": "Γράψε ένα εβδομαδιαίο δελτίο στα ελληνικά, έως 180 λέξεις, για τις τιμές καυσίμων στην Ελλάδα: τι άλλαξε, "
          "πού, γιατί (Brent, EUR/USD, τιμή διυλιστηρίου, σημάδια περιθωρίου) και την πρόβλεψη. Κάλεσε τα εργαλεία "
          "για κάθε αριθμό. Μη χρησιμοποιήσεις αριθμό που δεν επέστρεψε εργαλείο και μην υπολογίσεις νέους αριθμούς. "
          "Γράψε ότι ένα σημάδι περιθωρίου δείχνει πού να κοιτάξει κανείς, όχι αισχροκέρδεια. Δεκαδικά με κόμμα. "
          "Απλό κείμενο, χωρίς τίτλους και λίστες.",
}


class RateLimited(RuntimeError):
    """The API refused for its daily token limit, or asked for a wait longer than a minute. Retrying is pointless."""


def http_post(url: str, payload: dict, token: str, sleep=time.sleep) -> dict:
    # Groq's front end refuses Python's default User-Agent with error 1010, so the client names itself.
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": USER_AGENT})
    for attempt in range(RETRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                body = r.read()
            break
        except urllib.error.HTTPError as e:
            answer = e.read()[:300]
            # The free tier limits tokens per minute. Wait as long as the API asks, then try again.
            if e.code == 429:
                wait = float((e.headers or {}).get("retry-after") or 20)
                if wait > 60 or b"per day" in answer or b"(TPD)" in answer:
                    raise RateLimited(f"the model API answered 429, daily limit: {answer!r}") from None
                if attempt < RETRIES:
                    sleep(wait + 1)
                    continue
            raise RuntimeError(f"the model API answered {e.code}: {answer!r}") from None
    try:
        return json.loads(body)
    except ValueError:
        raise RuntimeError(f"the model API did not answer with JSON: {body[:200]!r}") from None


def write(lang: str, data: dict, token: str, post=http_post) -> dict:
    """Run the tool loop for one language. Returns the text and every tool output the model saw."""
    messages = [{"role": "user", "content": PROMPTS[lang]}]
    outputs: list = []
    calls: list = []
    for _ in range(MAX_ROUNDS):
        answer = post(ENDPOINT, {"model": MODEL, "messages": messages, "tools": tool_specs(), "temperature": 0.2},
                      token)
        msg = answer["choices"][0]["message"]
        messages.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")})
        if not msg.get("tool_calls"):
            return {"text": (msg.get("content") or "").strip(), "tool_outputs": outputs, "tool_calls": calls}
        for tc in msg["tool_calls"]:
            name = tc["function"]["name"]
            args = json.loads(tc["function"].get("arguments") or "{}")
            out = call_tool(name, args, data)
            outputs.append(out)
            calls.append({"name": name, "args": args})
            messages.append({"role": "tool", "tool_call_id": tc["id"], "content": json.dumps(out, ensure_ascii=False)})
    return {"text": "", "tool_outputs": outputs, "tool_calls": calls, "error": "too many tool rounds"}


def make(data: dict, token: str, post=http_post) -> dict:
    out = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "data_last_day": data["snapshot"]["data_last_day"], "model": MODEL, "rule": "VALIDATION.md entry 18",
           "languages": {}}
    for lang in ("el", "en"):
        w = write(lang, data, token, post)
        w["check"] = check(w["text"], w["tool_outputs"])
        w["published"] = bool(w["text"]) and not w["check"]["flagged"] and "error" not in w
        out["languages"][lang] = w
    return out


# ---------- inputs ----------

def load_market(db, last_day: str) -> dict:
    from fuelmon.passthrough import refinery_series
    from fuelmon.store import SCHEMA
    brent = {d.isoformat(): v for d, v in
             db.sql(f"SELECT day, usd_per_barrel FROM {SCHEMA}.brent_daily WHERE day > current_date - 40")}
    fx = {d.isoformat(): v for d, v in
          db.sql(f"SELECT day, usd_per_eur FROM {SCHEMA}.eurusd_daily WHERE day > current_date - 40")}
    ref = pd.DataFrame(db.sql(f"SELECT day, fuel, vendor, value, unit FROM {SCHEMA}.refinery_daily "
                              "WHERE day > current_date - 60"),
                       columns=["day", "fuel", "vendor", "value", "unit"])
    ref["value"] = ref["value"].astype(float)
    eur = pd.Series({d: float(brent[d]) / float(fx[d]) for d in brent if d in fx}).sort_index()
    fx_s = pd.Series({d: float(v) for d, v in fx.items()}).sort_index()
    out: dict = {"unit": {"brent": "EUR per barrel", "eurusd": "USD per EUR", "refinery": "EUR per litre"}}
    for name, s in (("brent_eur", eur), ("eurusd", fx_s)):
        s = s[s.index <= last_day]
        before = _week_ago(s, s.index[-1])
        out[name] = {"day": s.index[-1], "value": round(float(s.iloc[-1]), 2 if name == "brent_eur" else 4)}
        if before:
            out[name].update({"day_before": before[0], "value_before": round(before[1], 2 if name == "brent_eur" else 4),
                              "change_percent": round((s.iloc[-1] / before[1] - 1) * 100, 1)})
    idx = pd.date_range(pd.Timestamp(last_day) - pd.Timedelta(days=30), last_day)
    for fuel in ("u95", "diesel"):
        s = refinery_series(ref, fuel, idx).dropna()
        s.index = [d.date().isoformat() for d in s.index]
        before = _week_ago(s, s.index[-1])
        out[f"refinery_{fuel}"] = {"day": s.index[-1], "value": round(float(s.iloc[-1]), 3)}
        if before:
            out[f"refinery_{fuel}"].update({"value_before": round(before[1], 3),
                                            "change_cents": round((s.iloc[-1] - before[1]) * 100, 1)})
    return out


def append_history(path: Path, result: dict) -> list:
    """Keep one short record per brief, published or not, so the flag rate can be reported over time."""
    history = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    history.append({"generated_at": result["generated_at"], "data_last_day": result["data_last_day"],
                    "model": result["model"],
                    "languages": {lang: {"text": w["text"], "published": w["published"], **w["check"]}
                                  for lang, w in result["languages"].items()}})
    path.write_text(json.dumps(history, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return history


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", type=Path, default=Path("snapshot.json"))
    ap.add_argument("--out", type=Path, default=Path("brief.json"))
    ap.add_argument("--history", type=Path, default=Path("briefs.json"))
    args = ap.parse_args(argv)
    from fuelmon.store import Database

    snap = json.loads(args.snapshot.read_text(encoding="utf-8"))
    data = {"snapshot": snap, "market": load_market(Database.open(), snap["data_last_day"]),
            "margin": json.loads(Path("results/margin.json").read_text(encoding="utf-8")),
            "backtest": json.loads(Path("results/backtest.json").read_text(encoding="utf-8"))}
    result = make(data, os.environ["GROQ_API_KEY"])
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    append_history(args.history, result)
    for lang, w in result["languages"].items():
        print(f"--- {lang}: {w['check']['numbers']} numbers, flagged {w['check']['flagged']}, published {w['published']}")
        print(w["text"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
