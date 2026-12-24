"""Parser tests on one real bulletin per layout era.

Expected values were read by eye from the PDFs. For 2017-03-14 the national
row also matches the iMEdD national file, and for 2025-06-11 the Attica row
matches iMEdD, which plain text extraction got wrong.
"""

import datetime as dt
from decimal import Decimal
from pathlib import Path

import pytest

from fuelmon import parse_bulletin as pb
from fuelmon import prefectures

FIXTURES = Path(__file__).parent / "fixtures" / "bulletins"


def parse(name: str, day: dt.date) -> pb.Bulletin:
    return pb.parse(FIXTURES / f"IMERISIO_DELTIO_ANA_NOMO_{name}.pdf", day)


def D(s: str | None) -> Decimal | None:
    return None if s is None else Decimal(s)


CASES = [
    # file, day, fuels, prefecture, expected prices in fuel order
    ("14_03_2017", dt.date(2017, 3, 14), ["u95", "u100", "super", "diesel", "autogas", "heating"],
     "ΧΙΟΥ", ["1.582", "1.765", "1.934", "1.294", None, "0.987"]),
    ("15_06_2018", dt.date(2018, 6, 15), ["u95", "u100", "super", "diesel", "autogas"],
     "ΚΥΚΛΑΔΩΝ", ["1.877", "1.992", None, "1.591", "0.959"]),
    ("11_12_2019", dt.date(2019, 12, 11), ["u95", "u100", "super", "diesel", "autogas", "heating"],
     "ΚΥΚΛΑΔΩΝ", ["1.796", "2.000", None, "1.543", "0.964", "1.200"]),
    ("10_06_2020", dt.date(2020, 6, 10), ["u95", "u100", "super", "diesel", "autogas"],
     "ΧΙΟΥ", ["1.433", "1.747", None, "1.231", "0.949"]),
    ("09_06_2021", dt.date(2021, 6, 9), ["u95", "u100", "super", "diesel", "autogas"],
     "ΧΙΟΥ", ["1.620", "1.831", None, "1.312", "1.029"]),
    ("4_03_2023", dt.date(2023, 3, 4), ["u95", "u100", "diesel", "autogas", "heating"],
     "ΧΙΟΥ", ["1.896", "2.084", "1.689", "1.289", "1.179"]),
    ("11_06_2025", dt.date(2025, 6, 11), ["u95", "u100", "diesel", "autogas"],
     "ΑΤΤΙΚΗΣ", ["1.708", "1.932", "1.454", "0.844"]),
    ("22_03_2026", dt.date(2026, 3, 22), ["u95", "u100", "diesel", "autogas", "heating"],
     "ΑΤΤΙΚΗΣ", ["2.030", "2.231", "2.036", "1.324", "1.649"]),
    ("09_12_2026", dt.date(2026, 12, 9), ["u95", "u100", "diesel", "autogas", "heating"],
     "ΧΙΟΥ", ["1.909", "2.319", "1.906", "1.439", "1.474"]),
]


@pytest.mark.parametrize("name,day,fuels,prefecture,expected", CASES, ids=[c[0] for c in CASES])
def test_era(name, day, fuels, prefecture, expected):
    b = parse(name, day)
    assert b.stated_day == day
    assert b.fuels == fuels
    assert b.unknown_names == [] and b.orphan_values == []
    assert [b.prices[prefecture][f] for f in fuels] == [D(x) for x in expected]


def test_2019_heating_sits_before_autogas_and_a_blank_super_cell_is_skipped():
    # In winter 2019 the heating column comes before autogas, the opposite of 2023 on.
    # The Kyklades row has no Super price, so it has five values for six columns.
    b = parse("11_12_2019", dt.date(2019, 12, 11))
    assert b.prices["ΑΤΤΙΚΗΣ"]["heating"] == Decimal("1.041")
    assert b.prices["ΑΤΤΙΚΗΣ"]["autogas"] == Decimal("0.757")
    assert b.prices["ΚΥΚΛΑΔΩΝ"]["super"] is None
    assert b.prices["ΚΥΚΛΑΔΩΝ"]["heating"] == Decimal("1.200")


def test_garbled_names_are_mapped_and_the_split_national_row_is_joined():
    b = parse("11_12_2019", dt.date(2019, 12, 11))
    assert set(b.prices) == set(prefectures.PREFECTURES)
    assert b.national["u95"] == Decimal("1.594") and b.national["autogas"] == Decimal("0.800")


def test_2025_row_shift_case():
    # pdftotext moved the autogas column one row down on this day. Positions keep it in place.
    b = parse("11_06_2025", dt.date(2025, 6, 11))
    assert b.prices["ΑΤΤΙΚΗΣ"]["autogas"] == Decimal("0.844")
    assert b.prices["ΑΙΤΩΛΙΑΣ ΚΑΙ ΑΚΑΡΝΑΝΙΑΣ"]["autogas"] == Decimal("0.896")
    assert b.prices["ΑΡΚΑΔΙΑΣ"]["autogas"] == Decimal("0.900")


def test_2017_national_matches_imedd_and_the_doubled_row_is_read_once():
    b = parse("14_03_2017", dt.date(2017, 3, 14))
    assert [b.national[f] for f in ("u95", "u100", "diesel", "autogas")] == \
        [Decimal("1.533"), Decimal("1.727"), Decimal("1.292"), Decimal("0.859")]
    # The Karditsa row is printed twice on top of itself. Before duplicate characters were
    # dropped, the row was skipped without an error and looked like a missing prefecture.
    assert len(b.prices) == 51
    assert [b.prices["ΚΑΡΔΙΤΣΗΣ"][f] for f in b.fuels] == \
        [Decimal("1.542"), Decimal("1.712"), None, Decimal("1.280"), Decimal("0.839"), Decimal("0.979")]


def test_records_are_long_format():
    b = parse("11_06_2025", dt.date(2025, 6, 11))
    recs = b.records()
    assert len(recs) == 51 * 4
    assert {"day", "prefecture", "fuel", "price"} == set(recs[0])


def test_every_garbled_name_is_unique():
    assert len({prefectures.garble(p) for p in prefectures.PREFECTURES}) == len(prefectures.PREFECTURES)
    assert prefectures.canonical(prefectures.garble("ΚΟΖΑΝΗΣ")) == "ΚΟΖΑΝΗΣ"
    assert prefectures.canonical("ΚΟΖΑΝΗΣ") == "ΚΟΖΑΝΗΣ"
    assert prefectures.canonical("ΑΓΙΟΝ ΟΡΟΣ") is None


def _w(text, x0, x1, top):
    return {"text": text, "x0": x0, "x1": x1, "top": top}


def test_value_far_from_every_column_stops_the_parse():
    columns = {"u95": 100.0, "u100": 160.0}
    with pytest.raises(pb.ParseError, match="points from the nearest column"):
        pb._assign([_w("1,500", 300, 320, 10)], columns, "ΝΟΜΟΣ Χ")


def test_two_values_in_one_column_stop_the_parse():
    columns = {"u95": 100.0, "u100": 160.0}
    with pytest.raises(pb.ParseError, match="two values"):
        pb._assign([_w("1,500", 90, 110, 10), _w("1,600", 95, 115, 10)], columns, "ΝΟΜΟΣ Χ")


def test_split_row_merge_only_joins_a_name_line():
    lines = [
        [_w("ΠΑΝΕΛΛΗΝΙΟΣ", 70, 140, 300)],
        [_w("1,594", 260, 285, 305)],
        [_w("Μ.Ο.", 140, 160, 311)],
        [_w("9,999", 260, 285, 400)],
    ]
    merged = pb._merge_split_rows(lines)
    assert [w["text"] for w in merged[0]] == ["ΠΑΝΕΛΛΗΝΙΟΣ", "1,594"]
    assert [w["text"] for w in merged[-1]] == ["9,999"]  # nothing to join, stays alone


def test_first_row_printed_over_the_header_is_read():
    # On 2023-01-07 the Attica row overlaps the bold header, so plain words interleave
    # header letters and digits. Splitting words by font separates them again.
    b = pb.parse(FIXTURES / "IMERISIO_DELTIO_ANA_NOMO_07_01_2023.pdf", dt.date(2023, 1, 7))
    assert b.fuels == ["u95", "u100", "diesel", "autogas", "heating"]
    assert [b.prices["ΑΤΤΙΚΗΣ"][f] for f in b.fuels] ==         [Decimal("1.825"), Decimal("2.023"), Decimal("1.762"), Decimal("0.894"), Decimal("1.229")]
    assert len(b.prices) == 51 and not b.unknown_names


def test_name_printed_over_the_price_columns_2017_03_27():
    # 'ΑΤΤΙΚΗ1Σ,485': the name runs into the unleaded columns. Values read by eye.
    b = parse("27_03_2017", dt.date(2017, 3, 27))
    assert len(b.prices) == 51 and not b.unknown_names
    assert b.prices["ΑΤΤΙΚΗΣ"]["u95"] == D("1.485") and b.prices["ΑΤΤΙΚΗΣ"]["u100"] == D("1.700")
    aitoloakarnania = b.prices["ΑΙΤΩΛΙΑΣ ΚΑΙ ΑΚΑΡΝΑΝΙΑΣ"]
    assert (aitoloakarnania["u95"], aitoloakarnania["u100"], aitoloakarnania["super"]) == (D("1.535"), D("1.737"), D("1.647"))


def test_national_list_below_the_table_is_not_read_2017_09_03():
    b = parse("03_09_2017", dt.date(2017, 9, 3))
    assert len(b.prices) == 51 and not b.orphan_values
    assert b.national["u95"] == D("1.492") and b.national["autogas"] == D("0.789")


def test_partly_garbled_names_2017_11_01():
    b = parse("01_11_2017", dt.date(2017, 11, 1))
    assert len(b.prices) == 51 and not b.unknown_names and b.national


def test_bulletin_with_no_autogas_column_2017_11_08():
    b = parse("08_11_2017", dt.date(2017, 11, 8))
    assert "autogas" not in b.fuels and len(b.prices) == 51
    assert b.prices["ΑΤΤΙΚΗΣ"] == {"u95": D("1.499"), "u100": D("1.700"), "super": D("1.632"),
                                  "diesel": D("1.267"), "heating": D("0.954")}


def test_partial_garble_maps_every_name_once():
    assert {prefectures.canonical(prefectures.garble_partial(p)) for p in prefectures.PREFECTURES} == set(prefectures.PREFECTURES)
    assert prefectures.canonical("ΑΣΣΙΚΗ΢") == "ΑΤΤΙΚΗΣ" and prefectures.canonical("ΣΡΙΚΑΛΩΝ") == "ΤΡΙΚΑΛΩΝ"


def test_digits_mixed_into_a_name_must_form_prices():
    def ch(t, x):
        return {"text": t, "x0": x, "x1": x + 1, "top": 10, "bottom": 12, "fontname": "f"}
    word = {"text": "ΑΒ1,2", "x0": 0, "x1": 5, "top": 10, "bottom": 12, "fontname": "f",
            "chars": [ch("Α", 0), ch("Β", 1), ch("1", 2), ch(",", 3), ch("2", 4)]}
    with pytest.raises(pb.ParseError, match="do not form prices"):
        pb._split_names_from_prices([word])


# Layouts found by the full backfill of 2017 to 2026. VALIDATION.md entry 7.

def test_no_header_columns_come_from_price_positions_2018_08_07():
    b = parse("07_08_2018", dt.date(2018, 8, 7))
    assert b.columns_source == "positions"
    assert b.fuels == ["u95", "u100", "super", "diesel", "autogas", "heating"]
    assert [b.prices["ΑΤΤΙΚΗΣ"][f] for f in b.fuels] == [D("1.618"), D("1.828"), D("1.719"), D("1.390"), D("0.784"), None]


def test_no_header_and_five_columns_2019_08_03():
    b = parse("03_08_2019", dt.date(2019, 8, 3))
    assert b.columns_source == "positions" and b.fuels == ["u95", "u100", "super", "diesel", "autogas"]
    assert b.prices["ΑΤΤΙΚΗΣ"]["autogas"] == D("0.740") and len(b.prices) == 51


def test_a_price_printed_as_two_touching_words_2019_10_01():
    b = parse("01_10_2019", dt.date(2019, 10, 1))
    assert b.unknown_names == [] and b.prices["ΙΩΑΝΝΙΝΩΝ"]["super"] == D("1.410")


def test_a_price_printed_with_a_dot_2020_02_12():
    b = parse("12_02_2020", dt.date(2020, 2, 12))
    assert b.unknown_names == [] and b.prices["ΚΕΦΑΛΛΗΝΙΑΣ"]["autogas"] == D("0.950")


def test_price_date_in_capitals_with_dashes_2018_03_15():
    b = parse("15_03_2018", dt.date(2018, 3, 15))
    assert b.stated_day == dt.date(2018, 3, 15) and b.day_source == "text"


def test_no_price_date_is_taken_from_the_issue_date_2020_05_05():
    b = parse("05_05_2020", dt.date(2020, 5, 5))
    assert b.stated_day == dt.date(2020, 5, 5) and b.day_source == "issue"


def test_national_row_with_another_garble_ends_the_table_2019_10_19():
    b = parse("19_10_2019", dt.date(2019, 10, 19))
    assert b.orphan_values == [] and b.national["u95"] == D("1.589") and len(b.prices) == 51


def test_garbled_diesel_header_2019_09_23():
    b = parse("23_09_2019", dt.date(2019, 9, 23))
    assert "diesel" in b.fuels and len(b.prices) == 51


def test_split_heating_header_2019_05_16():
    b = parse("16_05_2019", dt.date(2019, 5, 16))
    assert b.prices["ΑΤΤΙΚΗΣ"]["heating"] == D("1.058") and b.prices["ΑΤΤΙΚΗΣ"]["autogas"] == D("0.770")


def test_join_fragments_only_joins_touching_numbers():
    w = lambda t, x0, x1: {"text": t, "x0": x0, "x1": x1, "top": 0, "bottom": 8}
    joined = pb._join_fragments([w("1,4", 375, 388), w("10", 388, 398), w("1,394", 425, 447)])
    assert [x["text"] for x in joined] == ["1,410", "1,394"]
    apart = pb._join_fragments([w("1,4", 375, 388), w("10", 395, 405)])
    assert [x["text"] for x in apart] == ["1,4", "10"]
    assert [x["text"] for x in pb._join_fragments([w("000.,000", 496, 535)])] == ["0,000"]


def test_octane_label_with_digits_in_two_fonts_2026_12_13():
    # The header's '100' is '10' in one font and '0' in another. Values read by eye.
    b = parse("13_12_2026", dt.date(2026, 12, 13))
    assert b.stated_day == dt.date(2026, 12, 13) and len(b.prices) == 51 and not b.unknown_names
    assert b.fuels == ["u95", "u100", "diesel", "autogas", "heating"]
    assert [b.prices["ΑΤΤΙΚΗΣ"][f] for f in b.fuels] == [D("1.860"), D("2.151"), D("1.817"), D("1.231"), D("1.269")]
