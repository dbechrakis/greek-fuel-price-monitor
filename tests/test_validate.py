import copy
import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest

from fuelmon import parse_bulletin as pb
from fuelmon import validate as v

FIXTURES = Path(__file__).parent / "fixtures" / "bulletins"
DAY = dt.date(2025, 6, 11)


@pytest.fixture(scope="module")
def good() -> pb.Bulletin:
    return pb.parse(FIXTURES / "IMERISIO_DELTIO_ANA_NOMO_11_06_2025.pdf", DAY)


def fresh(b: pb.Bulletin) -> pb.Bulletin:
    return copy.deepcopy(b)


def test_every_fixture_passes():
    for f in sorted(FIXTURES.glob("IMERISIO_*.pdf")):
        d, m, y = (int(x) for x in f.stem.rsplit("_", 3)[-3:])
        report = v.validate(pb.parse(f, dt.date(y, m, d)))
        assert report.ok, (f.name, report.errors)


def test_wrong_date_fails(good):
    b = fresh(good)
    b.day = dt.date(2025, 6, 12)
    assert any("bulletin says" in e for e in v.validate(b).errors)


def test_shifted_columns_fail(good):
    # Autogas values pushed into the diesel column, as iMEdD has on some days.
    b = fresh(good)
    for row in b.prices.values():
        row["diesel"], row["autogas"] = row["autogas"], None
    errors = v.validate(b).errors
    assert any("outside" in e for e in errors) or any("order" in e for e in errors)


def test_u95_and_u100_swapped_fail_on_order(good):
    b = fresh(good)
    for row in b.prices.values():
        row["u95"], row["u100"] = row["u100"], row["u95"]
    assert any("order broken" in e for e in v.validate(b).errors)


def test_out_of_range_fails(good):
    b = fresh(good)
    b.prices["ΑΤΤΙΚΗΣ"]["u95"] = Decimal("17.08")  # decimal comma read wrong
    assert any("outside" in e for e in v.validate(b).errors)


def test_missing_prefectures(good):
    b = fresh(good)
    del b.prices["ΧΙΟΥ"]
    report = v.validate(b)
    assert report.ok and any("ΧΙΟΥ" in w for w in report.warnings)
    for name in ("ΣΑΜΟΥ", "ΛΕΣΒΟΥ"):
        del b.prices[name]
    assert any("3 prefectures missing" in e for e in v.validate(b).errors)


def test_unknown_name_and_orphan_values_fail(good):
    b = fresh(good)
    b.unknown_names = ["ΝΟΜΟΣ ΑΓΝΩΣΤΟΣ"]
    b.orphan_values = ["1,500 1,700"]
    errors = v.validate(b).errors
    assert any("unknown" in e for e in errors) and any("no prefecture" in e for e in errors)


def test_day_over_day_jumps(good):
    prev = fresh(good)
    prev.day = DAY - dt.timedelta(days=1)
    b = fresh(good)
    b.prices["ΑΤΤΙΚΗΣ"]["diesel"] += Decimal("0.15")
    report = v.validate(b, prev)
    assert report.ok and any("moved" in w for w in report.warnings)
    b.prices["ΑΤΤΙΚΗΣ"]["diesel"] += Decimal("0.20")
    assert any("moved" in e for e in v.validate(b, prev).errors)


def test_a_jump_in_a_thin_fuel_drops_the_cell_not_the_day(good):
    prev = fresh(good)
    prev.day = DAY - dt.timedelta(days=1)
    b = fresh(good)
    fuel = next(f for f in ("autogas", "super", "heating") if b.prices["ΑΤΤΙΚΗΣ"].get(f) is not None)
    b.prices["ΑΤΤΙΚΗΣ"][fuel] += Decimal("0.40")
    report = v.validate(b, prev)
    assert report.ok and b.prices["ΑΤΤΙΚΗΣ"][fuel] is None
    assert any("cell dropped" in w for w in report.warnings)
