import csv
import datetime as dt
import io
import json
from decimal import Decimal

import pytest

from fuelmon import store as st
from fuelmon.databricks import Client, DatabricksError, normalise_host, normalise_warehouse_id

TOKEN = "dapi-test-token-not-real"


class FakeTransport:
    """Records calls and answers like the SQL Statement Execution and Files APIs."""

    def __init__(self, sql_rows=None, fail_status=None, pending_once=False, html=False):
        self.calls = []
        self.sql_rows = sql_rows or []
        self.fail_status = fail_status
        self.pending_once = pending_once
        self.html = html

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        if self.fail_status:
            return self.fail_status, json.dumps({"message": "PERMISSION_DENIED: nope"}).encode()
        if self.html:
            return 200, b"<html>login</html>"
        if "/fs/files/" in url:
            return 204, b""
        if method == "POST" and self.pending_once:
            self.pending_once = False
            return 200, json.dumps({"statement_id": "s1", "status": {"state": "PENDING"}}).encode()
        return 200, json.dumps({"statement_id": "s1", "status": {"state": "SUCCEEDED"},
                                "result": {"data_array": self.sql_rows}}).encode()


def client(t):
    return Client("https://example.cloud.databricks.com", TOKEN, "wh1", transport=t, poll_seconds=0)


def test_sql_waits_for_a_pending_statement_and_returns_rows():
    t = FakeTransport(sql_rows=[["2026-12-09"]], pending_once=True)
    assert client(t).sql("SELECT 1") == [["2026-12-09"]]
    assert [c[0] for c in t.calls] == ["POST", "GET"]
    payload = json.loads(t.calls[0][3])
    assert payload["warehouse_id"] == "wh1" and payload["statement"] == "SELECT 1"
    assert t.calls[0][2]["Authorization"] == f"Bearer {TOKEN}"


def test_errors_never_contain_the_token():
    with pytest.raises(DatabricksError) as exc:
        client(FakeTransport(fail_status=403)).sql("SELECT 1")
    assert "403" in str(exc.value) and "PERMISSION_DENIED" in str(exc.value)
    assert TOKEN not in str(exc.value)


def test_html_answer_points_at_the_host():
    with pytest.raises(DatabricksError, match="DATABRICKS_HOST"):
        client(FakeTransport(html=True)).sql("SELECT 1")


def test_put_file_only_into_volumes():
    t = FakeTransport()
    client(t).put_file("/Volumes/workspace/fuel/landing/x.csv", b"a,b\n")
    assert t.calls[0][0] == "PUT" and "/api/2.0/fs/files/Volumes/workspace/fuel/landing/x.csv" in t.calls[0][1]
    with pytest.raises(ValueError):
        client(t).put_file("/tmp/x.csv", b"")


def test_from_env_reports_missing_names_only(monkeypatch):
    for k in ("DATABRICKS_HOST", "DATABRICKS_TOKEN", "DATABRICKS_WAREHOUSE_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DATABRICKS_TOKEN", TOKEN)
    with pytest.raises(DatabricksError) as exc:
        Client.from_env()
    assert "DATABRICKS_HOST" in str(exc.value) and TOKEN not in str(exc.value)
    monkeypatch.setenv("DATABRICKS_HOST", "dbc-1.cloud.databricks.com/")
    monkeypatch.setenv("DATABRICKS_WAREHOUSE_ID", "wh1")
    assert Client.from_env().host == "https://dbc-1.cloud.databricks.com"


def test_csv_quotes_commas_quotes_and_greek():
    data = st.to_csv(["day", "errors"], [[dt.date(2026, 12, 9), '["a, b", "say \\"x\\""]'], [None, "ΑΤΤΙΚΗΣ"]])
    rows = list(csv.reader(io.StringIO(data.decode("utf-8"))))
    assert rows[1] == ["2026-12-09", '["a, b", "say \\"x\\""]'] and rows[2] == ["", "ΑΤΤΙΚΗΣ"]


def test_write_prices_uploads_once_then_inserts_and_merges():
    t = FakeTransport()
    s = st.Store(client(t), run_id="r1")
    recs = [
        {"day": dt.date(2026, 12, 9), "prefecture": "ΑΤΤΙΚΗΣ", "fuel": "u95", "price": Decimal("1.857"),
         "pdf_sha256": "h", "source_url": "u"},
        {"day": dt.date(2026, 12, 9), "prefecture": "ΑΤΤΙΚΗΣ", "fuel": "super", "price": None,
         "pdf_sha256": "h", "source_url": "u"},
    ]
    assert s.write_prices(recs) == 1
    puts = [c for c in t.calls if c[0] == "PUT"]
    statements = [json.loads(c[3])["statement"] for c in t.calls if c[0] == "POST"]
    assert len(puts) == 1 and "/landing/bulletins/r1-0001.csv" in puts[0][1]
    assert "INSERT INTO workspace.fuel.bulletin_bronze" in statements[0]
    assert "MERGE INTO workspace.fuel.prices_silver" in statements[1] and "price IS NOT NULL" in statements[1]
    assert "ON t.day = s.day AND t.prefecture = s.prefecture AND t.fuel = s.fuel" in statements[1]


def test_prices_before_uses_a_parameter_not_string_formatting():
    t = FakeTransport(sql_rows=[["2026-12-08", "ΑΤΤΙΚΗΣ", "u95", "1.850"]])
    day, prices = st.Store(client(t)).prices_before(dt.date(2026, 12, 9))
    payload = json.loads(t.calls[0][3])
    assert payload["parameters"] == [{"name": "d", "value": "2026-12-09", "type": "DATE"}]
    assert "2026-12-09" not in payload["statement"]
    assert day == dt.date(2026, 12, 8) and prices["ΑΤΤΙΚΗΣ"]["u95"] == Decimal("1.850")


def test_write_series_rejects_unknown_tables():
    with pytest.raises(ValueError):
        st.Store(client(FakeTransport())).write_series("prices_silver; DROP", "x", "k", [(dt.date(2026, 1, 1), Decimal(1))])


@pytest.mark.parametrize("value", [
    "https://dbc-1.cloud.databricks.com",
    "https://dbc-1.cloud.databricks.com/",
    " dbc-1.cloud.databricks.com ",
    "https://dbc-1.cloud.databricks.com/?o=123456789",
    "https://dbc-1.cloud.databricks.com/browse?o=1",
    "https://dbc-1.cloud.databricks.com/sql/warehouses/abc",
])
def test_host_keeps_only_the_domain(value):
    assert normalise_host(value) == "https://dbc-1.cloud.databricks.com"


def test_warehouse_id_accepts_the_http_path():
    assert normalise_warehouse_id("/sql/1.0/warehouses/abc123") == "abc123"
    assert normalise_warehouse_id(" abc123 ") == "abc123"


def test_empty_404_points_at_the_settings():
    class NotFound(FakeTransport):
        def __call__(self, method, url, headers, body):
            return 404, b""
    with pytest.raises(DatabricksError, match="DATABRICKS_HOST and DATABRICKS_WAREHOUSE_ID"):
        client(NotFound()).sql("SELECT 1")


def test_ingest_writes_a_summary_when_databricks_is_unreachable(tmp_path, monkeypatch):
    from fuelmon import ingest
    monkeypatch.delenv("DATABRICKS_HOST", raising=False)
    summary = tmp_path / "s.md"
    with pytest.raises(DatabricksError):
        ingest.main(["--summary", str(summary), "daily"])
    assert "Could not reach Databricks" in summary.read_text(encoding="utf-8")


class Warehouses(FakeTransport):
    def __init__(self, listed):
        super().__init__()
        self.listed = listed

    def __call__(self, method, url, headers, body):
        if url.endswith("/api/2.0/sql/warehouses"):
            return 200, json.dumps({"warehouses": self.listed}).encode()
        return 404, json.dumps({"error_code": "NOT_FOUND", "message": "not found"}).encode()


def test_error_carries_the_error_code():
    with pytest.raises(DatabricksError, match="NOT_FOUND not found"):
        client(Warehouses([])).sql("SELECT 1")


def test_diagnose_says_when_the_warehouse_id_is_not_listed():
    text = client(Warehouses([{"id": "other", "name": "Serverless Starter Warehouse", "state": "STOPPED"}])).diagnose()
    assert "Serverless Starter Warehouse (STOPPED)" in text and "is NOT one of them" in text
    assert "wh1" not in text and TOKEN not in text


def test_diagnose_says_when_the_warehouse_id_is_listed():
    assert "is one of them" in client(Warehouses([{"id": "wh1", "name": "w", "state": "RUNNING"}])).diagnose()


def test_diagnose_reports_a_failed_listing():
    assert "also failed" in client(FakeTransport(fail_status=403)).diagnose()


def test_sql_follows_result_chunks():
    class Chunked(FakeTransport):
        def __call__(self, method, url, headers, body):
            self.calls.append((method, url, headers, body))
            if url.endswith("/result/chunks/1"):
                return 200, json.dumps({"data_array": [["b"]], "next_chunk_index": 2}).encode()
            if url.endswith("/result/chunks/2"):
                return 200, json.dumps({"data_array": [["c"]]}).encode()
            return 200, json.dumps({"statement_id": "s1", "status": {"state": "SUCCEEDED"},
                                    "result": {"data_array": [["a"]], "next_chunk_index": 1}}).encode()
    assert client(Chunked()).sql("SELECT x") == [["a"], ["b"], ["c"]]


class SleepingWarehouse:
    """Refuses SQL until it is started, then goes through the given states."""

    def __init__(self, *states, state="STOPPED"):
        self.states, self.state, self.starts = list(states), state, 0

    def __call__(self, method, url, headers, body):
        if url.endswith("/start"):
            self.starts += 1
            return (200, b"{}") if self.states else (400, json.dumps({"message": "Cannot create the resource"}).encode())
        if "/sql/warehouses/" in url:
            if self.starts and self.states:
                self.state = self.states.pop(0)
            return 200, json.dumps({"state": self.state, "health": {"summary": "Quota reached"}}).encode()
        if self.state != "RUNNING" or not self.starts:
            return 400, json.dumps({"error_code": "BAD_REQUEST", "message": "could not be processed"}).encode()
        return 200, json.dumps({"statement_id": "s1", "status": {"state": "SUCCEEDED"},
                                "result": {"data_array": [["1"]]}}).encode()


def test_a_stopped_warehouse_is_started_and_the_statement_runs():
    t = SleepingWarehouse("STARTING", "RUNNING")
    assert client(t).sql("SELECT 1") == [["1"]] and t.starts == 1


def test_a_warehouse_that_does_not_start_says_why():
    with pytest.raises(DatabricksError, match="did not start, state STOPPED. Quota reached"):
        client(SleepingWarehouse("STARTING", "STOPPED")).sql("SELECT 1")


def test_a_bad_statement_on_a_running_warehouse_starts_nothing():
    t = SleepingWarehouse(state="RUNNING")
    with pytest.raises(DatabricksError, match="HTTP 400"):
        client(t).sql("SELEC 1")
    assert t.starts == 0


def test_a_refused_start_gives_the_reason_and_not_the_warehouse_id():
    with pytest.raises(DatabricksError, match="/start failed with HTTP 400: Cannot create the resource") as e:
        client(SleepingWarehouse()).sql("SELECT 1")
    assert "wh1" not in str(e.value)
