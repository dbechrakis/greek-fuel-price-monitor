import datetime as dt
import json
from decimal import Decimal

import pytest

from fuelmon import refinery
from fuelmon.store import Store

TODAY = dt.date(2026, 12, 11)


def test_fuel_names_across_the_years():
    assert refinery.fuel_of("UNLEADED 95") == refinery.fuel_of("UNLEADED 95 BIO") == "u95"
    assert refinery.fuel_of("UNLEADED 100 BIO") == "u100"
    assert refinery.fuel_of("DIΕSEL AUTO BIO") == "diesel"  # Greek capital E, as published
    assert refinery.fuel_of("HEATING GASOIL") == refinery.fuel_of("HEATING GASOIL (ΧΠ)") == "heating"
    assert refinery.fuel_of("LPG AUTO") == "autogas"
    for other in ("UNLEADED LRP BIO", "LPG ΘΕΡΜΑΝΣΗΣ", "KERO", "Fuel Oil No 180 1%S"):
        assert refinery.fuel_of(other) is None


def _backend(details, posts=({"id": 991, "postDate": "2026-12-10T00:00:00"},)):
    return json.dumps({"posts": [dict(p, createdBy="someone") for p in posts],
                       "postDetails": [dict(d, createdBy="someone") for d in details]}).encode()


def test_backend_maps_vendors_and_keeps_no_user_names():
    body = _backend([
        {"iD_Post": 991, "productName": "UNLEADED 95 BIO", "iD_Vendor": 1, "value": 1356.573},
        {"iD_Post": 991, "productName": "UNLEADED 95 BIO", "iD_Vendor": 2, "value": 1355.536},
        {"iD_Post": 991, "productName": "UNLEADED LRP BIO", "iD_Vendor": 1, "value": None},
        {"iD_Post": 991, "productName": "LPG AUTO", "iD_Vendor": 1, "value": 1630.225},
    ])
    points, dropped = refinery.parse_backend(body, TODAY)
    assert [(p.fuel, p.vendor, p.value, p.unit) for p in points] == [
        ("autogas", "elpe", Decimal("1630.225"), "t"),
        ("u95", "elpe", Decimal("1356.573"), "m3"),
        ("u95", "motoroil", Decimal("1355.536"), "m3"),
    ]
    assert all(p.day == dt.date(2026, 12, 10) for p in points) and not dropped
    assert not any("someone" in repr(p) for p in points)


def test_backend_drops_future_days_and_values_out_of_range():
    body = _backend(
        [{"iD_Post": 2, "productName": "UNLEADED 95 BIO", "iD_Vendor": 1, "value": 1300},
         {"iD_Post": 1, "productName": "UNLEADED 95 BIO", "iD_Vendor": 1, "value": 13.0}],
        posts=({"id": 1, "postDate": "2026-12-10T00:00:00"}, {"id": 2, "postDate": "2027-12-26T00:00:00"}))
    points, dropped = refinery.parse_backend(body, TODAY)
    assert points == [] and dropped == {"day after the fetch day": 1, "value out of range": 1}


def test_backend_rejects_an_unexpected_answer():
    with pytest.raises(refinery.RefineryError):
        refinery.parse_backend(b'{"error": "x"}', TODAY)


MIRROR_HEADER = "date,category,notes,fuel,elpePrice,motoroilPrice,unit,meanPrice,vatPrice\n"


def test_mirror_keeps_the_last_value_and_fills_a_missing_vendor():
    body = (MIRROR_HEADER
            + '2021-03-09T00:00:00.000Z,c,"n",UNLEADED 95 BIO,1167.981,NaN,u,1167.981,NaN\n'
            + '2021-03-09T00:00:00.000Z,c,"n",UNLEADED 95 BIO,1167.981,1167.564,u,1167.773,1448.04\n'
            + '2027-12-26T00:00:00.000Z,c,"n",UNLEADED 95 BIO,1200,1201,u,1200.5,1488\n'
            + '2021-03-09T00:00:00.000Z,c,"n",KERO,900,901,u,900.5,1116\n').encode()
    points, dropped = refinery.parse_mirror(body, TODAY)
    assert [(p.day.isoformat(), p.vendor, str(p.value)) for p in points] == [
        ("2021-03-09", "elpe", "1167.981"), ("2021-03-09", "motoroil", "1167.564")]
    assert dropped == {"day after the fetch day": 2}


def test_mirror_rejects_another_header():
    with pytest.raises(refinery.RefineryError):
        refinery.parse_mirror(b"a,b\n1,2\n", TODAY)


def test_store_merges_refinery_points_on_the_key():
    class FakeClient:
        def __init__(self):
            self.files, self.statements = {}, []

        def put_file(self, path, body):
            self.files[path] = body.decode()

        def sql(self, statement, parameters=None):
            self.statements.append(statement)
            return []

    c = FakeClient()
    p = refinery.Point(dt.date(2026, 12, 10), "u95", "elpe", Decimal("1356.573"))
    assert Store(c, run_id="r").write_refinery([p], "backend") == 1
    (body,) = c.files.values()
    assert '"2026-12-10","u95","elpe","1356.573","m3","backend","r"' in body
    assert "MERGE INTO workspace.fuel.refinery_daily" in c.statements[0]
    assert "t.day = s.day AND t.fuel = s.fuel AND t.vendor = s.vendor" in c.statements[0]
    with pytest.raises(ValueError):
        Store(c).write_refinery([p], "elsewhere")


def test_ingest_refinery_history_loads_the_mirror_end_to_end(tmp_path, monkeypatch):
    from fuelmon import ingest

    written = []

    class FakeStore:
        run_id = "r"

        def __init__(self, client):
            pass

        def ensure_tables(self):
            pass

        def write_refinery(self, points, source):
            written.append((len(points), source))
            return len(points)

    pts = [refinery.Point(dt.date(2018, 12, 15), "u95", "elpe", Decimal("1090.851")),
           refinery.Point(dt.date(2026, 12, 10), "u95", "elpe", Decimal("1356.573"))]
    monkeypatch.setattr(ingest.Client, "from_env", classmethod(lambda cls: object()))
    monkeypatch.setattr(ingest, "Store", FakeStore)
    monkeypatch.setattr(refinery, "mirror", lambda: (pts, {"day after the fetch day": 20}))
    monkeypatch.setattr(ingest.download, "bulletins_by_day", lambda: pytest.fail("no bulletins in this mode"))
    summary = tmp_path / "s.md"
    assert ingest.main(["--summary", str(summary), "refinery-history"]) == 0
    assert written == [(2, "mirror")]
    text = summary.read_text(encoding="utf-8")
    assert "2 values on 2 days, 2018-12-15 to 2026-12-10" in text and "Dropped: 20 day after the fetch day" in text
