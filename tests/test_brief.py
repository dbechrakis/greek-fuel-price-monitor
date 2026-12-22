import datetime as dt
import json
from pathlib import Path

import pandas as pd

from fuelmon import brief as br
from fuelmon import monitor as mo

ROOT = Path(__file__).resolve().parents[1]
SNAP = json.loads((ROOT / "tests/fixtures/snapshot.json").read_text(encoding="utf-8"))
MARGIN = json.loads((ROOT / "results/margin.json").read_text(encoding="utf-8"))
BACKTEST = json.loads((ROOT / "results/backtest.json").read_text(encoding="utf-8"))
MARKET = {"brent_eur": {"day": "2022-10-28", "value": 81.23, "day_before": "2022-10-21", "value_before": 84.5,
                        "change_percent": -3.9}}
DATA = {"snapshot": SNAP, "market": MARKET, "margin": MARGIN, "backtest": BACKTEST}


def test_checker_accepts_rounded_and_scaled_numbers_and_flags_others():
    out = [{"price": 1.857, "change_cents": -2.4, "change_percent": -1.3, "day": "2026-12-10"}]
    ok = br.check("Unleaded fell 2,4 cents (1.3%) to 1.86 EUR, or 185.7 cents, on 10 December 2026.", out)
    assert ok["flagged"] == [] and ok["numbers"] == 6
    bad = br.check("Prices fell 3 cents, the most since 2019.", out)
    assert bad["flagged"] == ["3", "2019"] and bad["flag_rate"] == 1.0


def test_dates_written_in_iso_are_not_counted_as_numbers():
    assert br.numbers_in("Data to 2026-12-10, up 1.2") == ["1.2"]
    assert br.numbers_in("Unleaded 95 and αμόλυβδη 95 rose 0,5, u95 too") == ["0,5"]
    assert br.numbers_in("Η βενζίνη 95 και της βενζίνης 95 έπεσαν 0,4") == ["0,4"]


def test_tools_return_national_and_prefecture_moves():
    nw = br.call_tool("national_week", {"fuel": "u95"}, DATA)
    assert nw["day"] == SNAP["data_last_day"] and "change_cents" in nw
    pm = br.call_tool("prefecture_moves", {"fuel": "diesel"}, DATA)
    assert pm["largest_rises"][0]["change_cents"] >= pm["largest_falls"][0]["change_cents"]
    assert br.call_tool("forecast", {"fuel": "x"}, DATA)["error"]
    f = br.call_tool("forecast", {"fuel": "u95"}, DATA)
    assert f["horizon_days"] == 7 and f["model_beats_naive_in_backtest"] is False


class FakeModel:
    """Asks for one tool, then writes a text that uses its numbers, or a made up one."""

    def __init__(self, invent=False):
        self.calls, self.invent = [], invent

    def __call__(self, url, payload, token):
        self.calls.append(payload)
        tool_msgs = [m for m in payload["messages"] if m["role"] == "tool"]
        if not tool_msgs:
            return {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "national_week", "arguments": '{"fuel": "u95"}'}}]}}]}
        nw = json.loads(tool_msgs[0]["content"])
        text = f"Unleaded 95 is at {nw['price']} EUR per litre."
        if self.invent:
            text += " Brent is at 99.9 dollars."
        return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def test_a_brief_with_only_tool_numbers_is_published():
    r = br.make(DATA, "t", FakeModel())
    for w in r["languages"].values():
        assert w["published"] and w["check"]["flagged"] == [] and w["tool_calls"][0]["name"] == "national_week"


def test_a_brief_with_an_invented_number_is_not_published(tmp_path):
    fake = FakeModel(invent=True)
    r = br.make(DATA, "t", fake)
    assert not r["languages"]["en"]["published"] and r["languages"]["en"]["check"]["flagged"] == ["99.9"]
    assert fake.calls[0]["model"] == br.MODEL and fake.calls[0]["tools"]
    h = br.append_history(tmp_path / "b.json", r)
    assert len(h) == 1 and h[0]["languages"]["el"]["flagged"] == ["99.9"]


def test_the_page_shows_only_published_briefs():
    good = br.make(DATA, "t", FakeModel())
    bad = br.make(DATA, "t", FakeModel(invent=True))
    hist = []
    for r in (good, bad):
        hist.append({"data_last_day": r["data_last_day"], "languages": {
            k: {"text": w["text"], "published": w["published"], **w["check"]} for k, w in r["languages"].items()}})
    empty = pd.DataFrame(columns=["horizon", "target_day", "model", "naive", "actual"])
    page, _ = mo.render(SNAP, mo.build_report(SNAP, empty, dt.date(2022, 10, 29), briefs=hist), mo.STALE_DAYS, mo.MIN_SCORED_DAYS)
    assert "Unleaded 95 is at" in page and "Brent is at 99.9" not in page


def test_an_answer_that_is_not_json_names_the_problem(monkeypatch):
    class R:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"OK"
    monkeypatch.setattr(br.urllib.request, "urlopen", lambda req, timeout: R())
    try:
        br.http_post(br.ENDPOINT, {}, "t")
    except RuntimeError as e:
        assert "did not answer with JSON" in str(e) and "OK" in str(e)
    else:
        raise AssertionError("no error")


def test_the_request_names_its_client_and_errors_show_the_answer(monkeypatch):
    import io
    seen = {}

    def refuse(req, timeout):
        seen["ua"] = req.get_header("User-agent")
        raise br.urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"error": "Invalid API Key"}'))
    monkeypatch.setattr(br.urllib.request, "urlopen", refuse)
    try:
        br.http_post(br.ENDPOINT, {}, "t")
    except RuntimeError as e:
        assert "401" in str(e) and "Invalid API Key" in str(e)
    else:
        raise AssertionError("no error")
    assert seen["ua"] == br.USER_AGENT


def test_a_rate_limit_is_waited_out_then_retried(monkeypatch):
    import io
    tries, waits = [], []

    class Ok:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"choices": []}'

    def limited(req, timeout):
        tries.append(1)
        if len(tries) < 3:
            raise br.urllib.error.HTTPError(req.full_url, 429, "Too Many", {"retry-after": "5"}, io.BytesIO(b"slow down"))
        return Ok()
    monkeypatch.setattr(br.urllib.request, "urlopen", limited)
    assert br.http_post(br.ENDPOINT, {}, "t", sleep=waits.append) == {"choices": []}
    assert len(tries) == 3 and waits == [6.0, 6.0]
