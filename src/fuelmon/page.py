"""The public page: a map of prefectures, the price history with the forecast, and the monitoring report.

Everything comes from the published snapshot, the monitoring report and the committed results. No database is needed, so the
page can be rebuilt while the warehouse is down. page.html is the template, with {{name}} placeholders.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from statistics import median

TEMPLATE = Path(__file__).with_name("page.html")
FUELS = {"u95": "Unleaded 95", "u100": "Unleaded 100", "diesel": "Diesel", "autogas": "Autogas", "heating": "Heating oil"}

# Greek name in the data: (code, English name, column, row). One equal tile per prefecture, roughly where it lies.
TILES: dict[str, tuple[str, str, int, int]] = {
    "ΦΛΩΡΙΝΗΣ": ("FLO", "Florina", 2, 0), "ΠΕΛΛΗΣ": ("PEL", "Pella", 3, 0), "ΚΙΛΚΙΣ": ("KIL", "Kilkis", 4, 0),
    "ΣΕΡΡΩΝ": ("SER", "Serres", 5, 0), "ΔΡΑΜΑΣ": ("DRA", "Drama", 6, 0), "ΞΑΝΘΗΣ": ("XAN", "Xanthi", 7, 0),
    "ΡΟΔΟΠΗΣ": ("ROD", "Rodopi", 8, 0), "ΕΒΡΟΥ": ("EVR", "Evros", 9, 0),
    "ΚΑΣΤΟΡΙΑΣ": ("KAS", "Kastoria", 2, 1), "ΗΜΑΘΙΑΣ": ("IMA", "Imathia", 3, 1),
    "ΘΕΣΣΑΛΟΝΙΚΗΣ": ("THE", "Thessaloniki", 4, 1), "ΧΑΛΚΙΔΙΚΗΣ": ("CHA", "Chalkidiki", 5, 1),
    "ΚΑΒΑΛΑΣ": ("KAV", "Kavala", 6, 1),
    "ΙΩΑΝΝΙΝΩΝ": ("IOA", "Ioannina", 1, 2), "ΓΡΕΒΕΝΩΝ": ("GRE", "Grevena", 2, 2), "ΚΟΖΑΝΗΣ": ("KOZ", "Kozani", 3, 2),
    "ΠΙΕΡΙΑΣ": ("PIE", "Pieria", 4, 2),
    "ΚΕΡΚΥΡΑΣ": ("COR", "Corfu", 0, 3), "ΘΕΣΠΡΩΤΙΑΣ": ("TSP", "Thesprotia", 1, 3), "ΤΡΙΚΑΛΩΝ": ("TRI", "Trikala", 2, 3),
    "ΛΑΡΙΣΗΣ": ("LAR", "Larissa", 3, 3),
    "ΠΡΕΒΕΖΗΣ": ("PRE", "Preveza", 1, 4), "ΑΡΤΗΣ": ("ART", "Arta", 2, 4), "ΚΑΡΔΙΤΣΗΣ": ("KAR", "Karditsa", 3, 4),
    "ΜΑΓΝΗΣΙΑΣ": ("MAG", "Magnesia", 4, 4), "ΛΕΣΒΟΥ": ("LES", "Lesvos", 8, 4),
    "ΛΕΥΚΑΔΟΣ": ("LEF", "Lefkada", 0, 5), "ΑΙΤΩΛΙΑΣ ΚΑΙ ΑΚΑΡΝΑΝΙΑΣ": ("AET", "Aetolia-Acarnania", 1, 5),
    "ΕΥΡΥΤΑΝΙΑΣ": ("EVY", "Evrytania", 2, 5), "ΦΘΙΩΤΙΔΟΣ": ("FTH", "Fthiotida", 3, 5), "ΕΥΒΟΙΑΣ": ("EVI", "Evia", 4, 5),
    "ΧΙΟΥ": ("CHI", "Chios", 8, 5),
    "ΚΕΦΑΛΛΗΝΙΑΣ": ("KEF", "Kefalonia", 0, 6), "ΑΧΑΪΑΣ": ("ACH", "Achaia", 1, 6), "ΦΩΚΙΔΟΣ": ("FOK", "Fokida", 2, 6),
    "ΒΟΙΩΤΙΑΣ": ("BOE", "Boeotia", 3, 6), "ΑΤΤΙΚΗΣ": ("ATT", "Attica", 4, 6), "ΣΑΜΟΥ": ("SAM", "Samos", 8, 6),
    "ΖΑΚΥΝΘΟΥ": ("ZAK", "Zakynthos", 0, 7), "ΗΛΕΙΑΣ": ("ILI", "Ilia", 1, 7), "ΚΟΡΙΝΘΙΑΣ": ("KRN", "Corinthia", 2, 7),
    "ΑΡΓΟΛΙΔΟΣ": ("ARG", "Argolida", 3, 7), "ΚΥΚΛΑΔΩΝ": ("CYC", "Cyclades", 6, 7),
    "ΔΩΔΕΚΑΝΗΣΟΥ": ("DOD", "Dodecanese", 8, 7),
    "ΜΕΣΣΗΝΙΑΣ": ("MES", "Messinia", 1, 8), "ΑΡΚΑΔΙΑΣ": ("ARK", "Arcadia", 2, 8), "ΛΑΚΩΝΙΑΣ": ("LAK", "Laconia", 3, 8),
    "ΧΑΝΙΩΝ": ("CHN", "Chania", 4, 9), "ΡΕΘΥΜΝΗΣ": ("RET", "Rethymno", 5, 9), "ΗΡΑΚΛΕΙΟΥ": ("HER", "Heraklion", 6, 9),
    "ΛΑΣΙΘΙΟΥ": ("LAS", "Lasithi", 7, 9),
}


def english(prefecture: str, in_sentence: bool = False) -> str:
    name = TILES[prefecture][1] if prefecture in TILES else prefecture
    return f"the {name}" if in_sentence and name in ("Cyclades", "Dodecanese") else name


def page_data(snap: dict, report: dict) -> dict:
    """What the map and the chart need. Prices sit on one list of days, None where a bulletin had no price."""
    fuels = {}
    for fuel, label in FUELS.items():
        rows = {p: s[fuel] for p, s in snap["series"].items() if fuel in s and s[fuel]["history"]}
        if not rows:
            continue
        days = sorted({d for s in rows.values() for d, _ in s["history"]})
        prefectures = {}
        for name, s in rows.items():
            prices = dict(s["history"])
            prefectures[name] = {"prices": [prices.get(d) for d in days], "last": s["history"][-1][1],
                                 "forecast": [f["price"] for f in s["forecast"]]}
        current = {n: p["last"] for n, p in prefectures.items() if p["prices"][-1] is not None}
        if not current:
            continue
        low, high = min(current, key=lambda n: current[n]), max(current, key=lambda n: current[n])
        first = next(iter(rows.values()))
        fuels[fuel] = {
            "label": label, "days": days, "forecast_days": [f["day"] for f in first["forecast"]], "prefectures": prefectures,
            "median": round(median(current.values()), 4), "low": low, "high": high,
            "headline": headline(label, high, low, current[high] - current[low]),
        }
    return {
        "last_day": snap["data_last_day"], "fuels": fuels,
        "tiles": [{"id": n, "code": c, "name": e, "col": x, "row": y} for n, (c, e, x, y) in TILES.items()],
        "error": [report["backtest_mae_model"][str(h)] for h in range(1, 8)],
        "flags": [[f["prefecture"], f["fuel"]] for f in report["margin_flags"]],
    }


def headline(label: str, high: str, low: str, gap: float) -> str:
    return (f"{label} costs {gap * 100:.0f} cents a litre more in {english(high, True)} "
            f"than in {english(low, True)}")


def _cents(v) -> str:
    return "" if v is None else f"{v * 100:.2f}"


def render(snap: dict, report: dict, stale_days: int, min_scored_days: int) -> tuple[str, str]:
    """index.html and data.js."""
    e = html.escape
    data = page_data(snap, report)
    live = report["live"]
    scored = max((s["scored_days"] for s in live.values()), default=0)
    if report["alerts"]:
        status = "<p class=bad><b>Alert.</b> " + " ".join(e(a) for a in report["alerts"]) + "</p>"
    elif scored >= min_scored_days:
        status = "<p class=ok><b>No alert.</b> Data is fresh and live errors are within the rule.</p>"
    else:
        status = (f"<p class=ok><b>No alert.</b> Data is fresh. Fewer than {min_scored_days} days are scored at every "
                  "horizon, so the error rule cannot fire yet.</p>")
    if scored:
        rows = "".join(
            f"<tr><td>{e(h)}</td><td>{s['scored_days']}</td><td>{_cents(s['mae_model'])}</td><td>{_cents(s['mae_naive'])}</td>"
            f"<td>{_cents(report['backtest_mae_model'][h])}</td></tr>" for h, s in live.items())
        table = ("<div class=scroll><table><thead><tr><th>Days ahead</th><th>Days scored</th><th>Model</th><th>Naive</th>"
                 f"<th>Backtest</th></tr></thead><tbody>{rows}</tbody></table></div>")
    else:
        table = ("<p>No served forecast has been scored yet. A forecast is scored when the price of its day arrives, "
                 "so this table starts with the first days loaded after the forecasts.</p>")
    widest = max((f["relative_margin_window"] for f in report["margin_flags"]), default=1)
    flags = "".join(
        f"<li><span>{e(english(f['prefecture']))}, {e(FUELS.get(f['fuel'], f['fuel']).lower())}</span>"
        f"<i style='width:{100 * f['relative_margin_window'] / widest:.1f}%'>"
        f"<u style='width:{100 * max(0, f['relative_margin_history']) / f['relative_margin_window']:.1f}%'></u></i>"
        f"<b>{f['relative_margin_window'] * 100:.1f}</b><small>was {f['relative_margin_history'] * 100:.1f}</small></li>"
        for f in report["margin_flags"]) or "<li>None flagged.</li>"
    verdicts = "".join(f"<li>{e(_verdict_label(k))}: {e(v)}</li>" for k, v in report["passthrough_primary"].items())
    values = {
        "headline": e(data["fuels"]["u95"]["headline"] if "u95" in data["fuels"] else "Fuel prices in every prefecture"),
        "last_day": e(snap["data_last_day"]), "stale_days": str(stale_days), "status": status, "live_table": table,
        "window": f"{e(report['window'][0])} to {e(report['window'][1])}",
        "margin_window": f"{e(report['margin_window'][0])} to {e(report['margin_window'][1])}", "flags": flags,
        "brief": _brief(report.get("briefs") or []), "verdicts": verdicts,
        "model_version": e(str(report["model_version"])), "generated_at": e(report["generated_at"][:16].replace("T", " ")),
    }
    page = re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], TEMPLATE.read_text(encoding="utf-8"))
    return page, f"globalThis.DATA = {json.dumps(data, ensure_ascii=False, separators=(',', ':'))};\n"


def _verdict_label(key: str) -> str:
    """'stage2 u95 national' is the study's own name for refinery to pump, unleaded 95, the whole country."""
    parts = key.split()
    return FUELS.get(parts[1], key) if len(parts) == 3 else key


def _brief(briefs: list[dict]) -> str:
    e = html.escape
    latest = {lang: (b["data_last_day"], w["text"]) for b in briefs for lang, w in b["languages"].items() if w["published"]}
    if not latest:
        return "<p>No brief published yet.</p>"
    out = []
    for lang, (day, text) in sorted(latest.items(), reverse=True):
        text = text.replace("\u202f", " ")  # the model writes a hairline space even between words
        if lang == "en":
            for name in TILES:
                text = text.replace(name, english(name))
        out.append(f"<h3>{'Ελληνικά' if lang == 'el' else 'English'}, data to {e(day)}</h3><p lang={e(lang)}>{e(text)}</p>")
    checked = [w for b in briefs for w in b["languages"].values()]
    held = sum(not w["published"] for w in checked)
    out.append(f"<p class=small>{len(checked)} briefs written so far, {held} withheld by the number check.</p>")
    return "".join(out)
