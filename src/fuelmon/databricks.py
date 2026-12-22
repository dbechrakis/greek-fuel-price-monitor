"""A small client for the two Databricks REST APIs this project needs.

* SQL Statement Execution: run SQL on a SQL warehouse.
* Files: upload a file into a Unity Catalog volume.

Only the standard library is used. The token is read from the environment and
never printed: error messages carry the HTTP status and the API's message only.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

# A transport takes (method, url, headers, body) and returns (status, body).
Transport = Callable[[str, str, dict, bytes | None], tuple[int, bytes]]


class DatabricksError(RuntimeError):
    pass


def urllib_transport(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def normalise_host(value: str) -> str:
    """Keep only https://<domain>. A URL copied from the browser often carries a path or ?o=<id>."""
    value = value.strip()
    if "://" not in value:
        value = "https://" + value
    netloc = urllib.parse.urlsplit(value).netloc
    if not netloc:
        raise DatabricksError("DATABRICKS_HOST has no domain")
    return "https://" + netloc


def normalise_warehouse_id(value: str) -> str:
    """Accept the id or the whole HTTP path /sql/1.0/warehouses/<id>."""
    return value.strip().rstrip("/").rsplit("/", 1)[-1]


@dataclass
class Client:
    host: str
    token: str
    warehouse_id: str
    transport: Transport = urllib_transport
    poll_seconds: float = 2.0

    @classmethod
    def from_env(cls) -> "Client":
        missing = [k for k in ("DATABRICKS_HOST", "DATABRICKS_TOKEN", "DATABRICKS_WAREHOUSE_ID") if not os.environ.get(k)]
        if missing:
            raise DatabricksError(f"missing environment variables {missing}")
        raw_host, raw_id = os.environ["DATABRICKS_HOST"].strip(), os.environ["DATABRICKS_WAREHOUSE_ID"].strip()
        host, warehouse_id = normalise_host(raw_host), normalise_warehouse_id(raw_id)
        # Say what was dropped without printing the values.
        if host not in (raw_host, raw_host.rstrip("/")):
            print("DATABRICKS_HOST had more than the domain, only the domain is used", file=sys.stderr)
        if warehouse_id != raw_id:
            print("DATABRICKS_WAREHOUSE_ID looked like a path, only its last part is used", file=sys.stderr)
        return cls(host, os.environ["DATABRICKS_TOKEN"].strip(), warehouse_id)

    def _call(self, method: str, path: str, payload: Any = None, raw: bytes | None = None,
              content_type: str = "application/json") -> dict:
        body = raw if raw is not None else (json.dumps(payload).encode() if payload is not None else None)
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": content_type}
        status, data = self.transport(method, self.host + path, headers, body)
        if status >= 400:
            try:
                answer = json.loads(data)
                message = " ".join(x for x in (answer.get("error_code", ""), answer.get("message", "")) if x)
            except (ValueError, AttributeError):
                message = ""
            path = path.replace(self.warehouse_id, "<id>")
            hint = " (check DATABRICKS_HOST and DATABRICKS_WAREHOUSE_ID)" if status == 404 and not message else ""
            raise DatabricksError(f"{method} {path.split('?')[0]} failed with HTTP {status}: {message[:300]}{hint}")
        if not data:
            return {}
        try:
            return json.loads(data)
        except ValueError as exc:
            # Seen when the host is wrong: the workspace login page comes back as HTML.
            raise DatabricksError(f"{method} {path.split('?')[0]} did not return JSON, check DATABRICKS_HOST") from exc

    def sql(self, statement: str, parameters: list[dict] | None = None, timeout_seconds: float = 600) -> list[list]:
        """Run one statement and return its rows (strings or None), waiting until it ends."""
        payload: dict[str, Any] = {
            "warehouse_id": self.warehouse_id,
            "statement": statement,
            "wait_timeout": "30s",
            "on_wait_timeout": "CONTINUE",
            "format": "JSON_ARRAY",
            "disposition": "INLINE",
        }
        if parameters:
            payload["parameters"] = parameters
        try:
            resp = self._call("POST", "/api/2.0/sql/statements", payload)
        except DatabricksError as exc:
            # Normally a statement wakes a stopped warehouse. In December 2026 it answered HTTP 400 for days instead.
            if "HTTP 400" not in str(exc) or not self.start_if_stopped():
                raise
            resp = self._call("POST", "/api/2.0/sql/statements", payload)
        deadline = time.monotonic() + timeout_seconds
        while resp.get("status", {}).get("state") in ("PENDING", "RUNNING"):
            if time.monotonic() > deadline:
                raise DatabricksError("statement timed out")
            time.sleep(self.poll_seconds)
            resp = self._call("GET", f"/api/2.0/sql/statements/{resp['statement_id']}")
        state = resp.get("status", {}).get("state")
        if state != "SUCCEEDED":
            error = resp.get("status", {}).get("error", {}).get("message", "")
            raise DatabricksError(f"statement {state}: {error[:500]}")
        result = resp.get("result", {})
        rows = list(result.get("data_array") or [])
        # Large answers come in chunks: follow next_chunk_index until there is none.
        while result.get("next_chunk_index") is not None:
            result = self._call("GET", f"/api/2.0/sql/statements/{resp['statement_id']}/result/chunks/"
                                       f"{result['next_chunk_index']}")
            rows.extend(result.get("data_array") or [])
        return rows

    def start_if_stopped(self, timeout_seconds: float = 300) -> bool:
        """Start the warehouse and wait until it runs. False if it was running already, so the fault is elsewhere."""
        path = f"/api/2.0/sql/warehouses/{self.warehouse_id}"
        if self._call("GET", path).get("state") == "RUNNING":
            return False
        print("the SQL warehouse is not running, starting it", file=sys.stderr)
        self._call("POST", f"{path}/start", {})
        deadline = time.monotonic() + timeout_seconds
        while True:
            time.sleep(self.poll_seconds)
            warehouse = self._call("GET", path)
            state = warehouse.get("state")
            if state == "RUNNING":
                return True
            if state != "STARTING" or time.monotonic() > deadline:
                health = warehouse.get("health") or {}
                why = " ".join(str(health[k]) for k in ("status", "summary", "message", "details") if health.get(k))
                raise DatabricksError(f"the SQL warehouse did not start, state {state}. {why[:500]}".strip())

    def diagnose(self) -> str:
        """Say what the token can see, to explain a failed call. Never prints the host, id or token."""
        try:
            warehouses = self._call("GET", "/api/2.0/sql/warehouses").get("warehouses", [])
        except DatabricksError as exc:
            return f"Listing SQL warehouses also failed: {exc}"
        if not warehouses:
            return "The token sees no SQL warehouses in this workspace."
        found = any(w.get("id") == self.warehouse_id for w in warehouses)
        names = ", ".join(f"{w.get('name', '?')} ({w.get('state', '?')})" for w in warehouses)
        verdict = "is one of them" if found else "is NOT one of them, so DATABRICKS_WAREHOUSE_ID is wrong"
        return f"The token sees {len(warehouses)} SQL warehouse(s): {names}. The configured id {verdict}."

    def put_file(self, volume_path: str, content: bytes) -> None:
        """Upload bytes to a path such as /Volumes/workspace/fuel/landing/x.csv, replacing it."""
        if not volume_path.startswith("/Volumes/"):
            raise ValueError("volume_path must start with /Volumes/")
        quoted = urllib.parse.quote(volume_path)
        self._call("PUT", f"/api/2.0/fs/files{quoted}?overwrite=true", raw=content,
                   content_type="application/octet-stream")
