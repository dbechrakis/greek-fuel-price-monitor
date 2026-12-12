import datetime as dt
import json
import re

import pytest
from pathlib import Path

from fuelmon import fallback as fb
from fuelmon import ingest
from fuelmon.parse_bulletin import parse
from test_ingest_market import FakeStore, available_and_cache, no_fetch

PDF = Path(__file__).parent / "fixtures" / "bulletins" / "IMERISIO_DELTIO_ANA_NOMO_11_06_2025.pdf"
DAY = dt.date(2025, 6, 11)
FUELS = ["u95", "u100", "diesel", "autogas"]


def honest_answer(text):
    """What a correct model returns: each printed row with its printed prices, in column order."""
    rows = []
    for line in text.splitlines():
        m = re.match(r"^(.*?)\s+((?:\d,\d{3}\s*){4})$", line.strip())
        if m:
            rows.append([m.group(1), *m.group(2).split()])
    return {"fuels": FUELS, "rows": rows}


def model(change=None):
    def post(url, payload, token):
        answer = honest_answer(payload["messages"][0]["content"].split("BULLETIN TEXT:\n", 1)[1])
        if change:
            change(answer)
        return {"choices": [{"message": {"content": "```json\n" + json.dumps(answer, ensure_ascii=False) + "\n```"}}]}
    return post


def test_an_honest_extraction_is_accepted_and_matches_the_parser():
    r = fb.extract(PDF, DAY, None, "t", model())
    assert r["accepted"], r["reasons"]
    cells, equal = fb.compare(parse(PDF, DAY), r["bulletin"])
    assert cells == 51 * 4 and equal == cells
    assert r["bulletin"].national["u95"] is not None and r["bulletin"].columns_source == "llm"


def test_an_invented_price_is_refused():
    def invent(a):
        a["rows"][0][1] = "1,799"
    r = fb.extract(PDF, DAY, None, "t", model(invent))
    assert not r["accepted"] and r["bulletin"] is None
    assert any("not printed on its line" in x for x in r["reasons"])


def test_a_price_from_another_row_is_refused():
    def borrow(a):
        a["rows"][0][1] = a["rows"][5][1]
    assert not fb.extract(PDF, DAY, None, "t", model(borrow))["accepted"]


def test_an_extraction_that_fails_validation_is_refused():
    def drop(a):
        a["rows"] = a["rows"][:20]  # most prefectures missing
    r = fb.extract(PDF, DAY, None, "t", model(drop))
    assert not r["accepted"] and r["reasons"]


def test_the_date_comes_from_the_parser_not_the_model():
    r = fb.extract(PDF, dt.date(2025, 6, 12), None, "t", model())
    assert not r["accepted"] and any("bulletin says 2025-06-11" in x for x in r["reasons"])


def test_ingest_writes_an_accepted_fallback_as_ok_llm(tmp_path, monkeypatch):
    available = available_and_cache(tmp_path, {DAY: PDF.name})
    monkeypatch.setattr(ingest, "parse", lambda path, day: (_ for _ in ()).throw(ingest.ParseError("broken layout")))
    store = FakeStore()
    out = ingest.process([DAY], available, store, tmp_path, stop_on_failure=True, fetcher=no_fetch,
                         fallback=lambda path, day, prev: fb.extract(path, day, prev, "t", model()))
    assert out.ok == [DAY] and not out.failed
    assert store.runs[0]["status"] == "ok_llm" and "broken layout" in store.runs[0]["warnings"][0]
    assert len(store.prices) == 51 * 4


def test_ingest_writes_nothing_when_the_fallback_refuses(tmp_path, monkeypatch):
    available = available_and_cache(tmp_path, {DAY: PDF.name})
    monkeypatch.setattr(ingest, "parse", lambda path, day: (_ for _ in ()).throw(ingest.ParseError("broken layout")))

    def invent(a):
        a["rows"][0][1] = "1,799"
    store = FakeStore()
    out = ingest.process([DAY], available, store, tmp_path, stop_on_failure=True, fetcher=no_fetch,
                         fallback=lambda path, day, prev: fb.extract(path, day, prev, "t", model(invent)))
    assert out.failed and not store.prices
    assert store.runs[0]["status"] == "parse_failed" and "LLM fallback refused" in store.runs[0]["errors"][-1]


def test_the_sample_is_fixed():
    s = fb.sample_days()
    assert len(s) == 20 and s[0] == dt.date(2017, 4, 15) and s[-1] == dt.date(2026, 10, 15)


def test_an_api_error_refuses_the_bulletin_without_stopping():
    def fail(url, payload, token):
        raise RuntimeError("the model API answered 400: json_validate_failed")
    r = fb.extract(PDF, DAY, None, "t", fail)
    assert not r["accepted"] and "400" in r["reasons"][0]


def test_a_row_with_the_wrong_number_of_cells_is_refused():
    def short(a):
        a["rows"][0] = a["rows"][0][:3]
    r = fb.extract(PDF, DAY, None, "t", model(short))
    assert not r["accepted"] and any("wrong number of cells" in x for x in r["reasons"])


def test_column_names_map_to_fuel_keys_or_refuse():
    assert [fb.column_key(x) for x in ["u95", "Unleaded 100", "diesel_heating", "Diesel Θέρμανσης", "LPG",
                                       "Diesel Κίνησης", "super"]] == \
        ["u95", "u100", "heating", "heating", "autogas", "diesel", "super"]
    assert fb.column_key("kerosene") is None


def test_named_columns_are_accepted():
    def rename(a):
        a["fuels"] = ["unleaded_95", "unleaded_100", "diesel", "lpg"]
    r = fb.extract(PDF, DAY, None, "t", model(rename))
    assert r["accepted"], r["reasons"]
    assert r["columns"] == ["unleaded_95", "unleaded_100", "diesel", "lpg"]


def test_an_unknown_or_doubled_column_refuses_the_whole_answer():
    def unknown(a):
        a["fuels"] = ["u95", "u100", "kerosene", "autogas"]
    r = fb.extract(PDF, DAY, None, "t", model(unknown))
    assert not r["accepted"] and r["reasons"][0] == "unknown fuel column: kerosene"

    def doubled(a):
        a["fuels"] = ["u95", "u95", "diesel", "autogas"]
    assert not fb.extract(PDF, DAY, None, "t", model(doubled))["accepted"]


def test_the_second_sample_is_fixed_and_new():
    s = fb.sample_days(2)
    assert len(s) == 20 and s[0] == dt.date(2017, 1, 15) and not set(s) & set(fb.sample_days(1))


def test_a_zero_cell_is_read_as_empty():
    def zero(a):
        a["rows"][0][2] = "0,000"  # the bulletin prints 1,932 there, so the cell must also be grounded
    r = fb.extract(PDF, DAY, None, "t", model(zero))
    assert not r["accepted"] and any("not printed on its line" in x for x in r["reasons"])
    b, refused = fb.to_bulletin({"fuels": ["u95"], "rows": [["ΝΟΜΟΣ X", "0,000"]]}, "ΝΟΜΟΣ X 0,000", DAY)
    assert not refused and b.unknown_names == ["ΝΟΜΟΣ X"]
    b, _ = fb.to_bulletin({"fuels": ["u95"], "rows": [["ΝΟΜΟΣ ΑΤΤΙΚΗΣ", "0,000"]]}, "ΝΟΜΟΣ ΑΤΤΙΚΗΣ 0,000", DAY)
    assert list(b.prices.values()) == [{"u95": None}]


def test_a_daily_limit_stops_the_evaluation_and_keeps_what_was_done(monkeypatch):
    from fuelmon import download
    from fuelmon import brief
    days = fb.sample_days(3)
    monkeypatch.setattr(download, "bulletins_by_day", lambda: {d: object() for d in days})
    monkeypatch.setattr(download, "cached", lambda b, cache: PDF)
    calls = []

    def fake_extract(path, day, previous, token):
        calls.append(day)
        if len(calls) == 3:
            raise brief.RateLimited("daily limit")
        return {"accepted": False, "reasons": ["x"], "columns": None, "tokens": 7000}
    monkeypatch.setattr(fb, "extract", fake_extract)
    slept = []
    previous = {"sample": [{"day": str(days[0]), "accepted": True, "reasons": []},
                           {"day": str(days[1]), "accepted": False, "reasons": ["the model API answered 429"]}]}
    out = fb.evaluate([], "t", PDF.parent, 3, previous=previous, pace=65, sleep=slept.append)
    assert out["stopped"] == "daily limit"
    assert calls[0] == days[1]  # the finished day is kept, the one refused by the API is tried again
    assert [x["day"] for x in out["sample"]] == [str(days[0]), str(days[1]), str(days[2])]
    assert slept == [65, 65] and out["summary"]["tokens_max"] == 7000


def test_a_daily_limit_answer_is_not_retried():
    import io
    import urllib.error
    from fuelmon import brief
    err = urllib.error.HTTPError("u", 429, "x", {"retry-after": "5"},
                                 io.BytesIO(b'{"error":{"message":"Limit 200000, tokens per day (TPD)"}}'))

    def opener(*a, **k):
        raise err
    import urllib.request
    old = urllib.request.urlopen
    urllib.request.urlopen = opener
    try:
        with pytest.raises(brief.RateLimited):
            brief.http_post("https://example.invalid/v1", {}, "t", sleep=lambda s: (_ for _ in ()).throw(AssertionError("retried")))
    finally:
        urllib.request.urlopen = old
