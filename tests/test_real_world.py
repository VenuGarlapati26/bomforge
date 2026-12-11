"""Problems that show up in real PLM exports, one test per problem.

Each test names the situation an engineer would actually hit, so a failure
reads as "bomforge would get this real export wrong".
"""

from __future__ import annotations

import time
from datetime import datetime

import pytest

import bomforge as bf
from bomforge.adapters.tabular import load_csv_text
from bomforge.model import norm_uom, to_decimal
from tests.conftest import csv_bom


def rule_ids(bom):
    return {i.rule_id for i in bf.validate(bom).issues}


# ── numbers and units ──────────────────────────────────────────────────────


@pytest.mark.parametrize("text, expected", [
    ("2", "2"), ("2,5", "2.5"), ("0,250", "0.250"),          # SAP / European decimal comma
    ("1.234,5", "1234.5"), ("1 234,5", "1234.5"),            # European thousands separators
    ("1,234.5", "1234.5"), ("1,234,567", "1234567"),         # US thousands separators
    ("1'234.5", "1234.5"),                                   # Swiss
    ("4 EA", "4"), ("2.5 kg", "2.5"), ("12pcs", "12"),       # quantity typed with its unit
    ("-1", "-1"),
])
def test_quantity_formats_from_different_regions(text, expected):
    assert to_decimal(text) == to_decimal(expected)


@pytest.mark.parametrize("text", ["", "abc", "nan", "inf", "TBD", "-"])
def test_non_numbers_are_not_silently_turned_into_numbers(text):
    assert to_decimal(text) is None


def test_european_thousands_are_not_misread_as_a_small_decimal():
    # 1.234,5 used to become 1.2345 - a silent 1000x error in a cost roll-up
    bom = csv_bom("parent,part,qty,cost\n,TOP,,\nTOP,X,1,\"1.234,50\"\n")
    assert bf.rollup(bom, "TOP").cost == to_decimal("1234.50")


@pytest.mark.parametrize("a, b", [("EA", "each"), ("EA", "PCS"), ("EA", "pc"), ("ST", "Stk"), ("M", "meter"),
                                  ("KG", "kgs"), ("L", "Ltr")])
def test_unit_spellings_that_mean_the_same(a, b):
    assert norm_uom(a) == norm_uom(b)


def test_same_unit_spelled_differently_is_not_a_unit_mismatch():
    bom = csv_bom("parent,part,qty,uom\n,TOP,,EA\nTOP,A,1,EA\nTOP,B,1,EA\nA,X,1,each\nB,X,2,PCS\nTOP,X,1,EA\n")
    assert "BF102" not in rule_ids(bom)


def test_real_unit_mismatch_is_still_caught():
    bom = csv_bom("parent,part,qty,uom\n,TOP,,EA\nTOP,A,1,EA\nA,CABLE,1,M\nTOP,CABLE,500,MM\n")
    assert "BF102" in rule_ids(bom)


# ── part numbers ───────────────────────────────────────────────────────────


def test_sap_leading_zeros_are_the_same_material():
    text = ("Explosion level;Component number;Object description;Comp. Qty (BUn);Component unit;Header material\n"
            "0;000000000000001000;Pump;;ST;\n"
            "1;000000000000002000;Bracket;2,000;ST;1000\n")
    bom = load_csv_text(text, platform="sap")
    assert set(bom.parts) == {"1000", "2000"}
    (line,) = bom.usages
    assert (line.parent, line.child, line.quantity) == ("1000", "2000", to_decimal("2"))


def test_leading_zeros_are_kept_outside_sap():
    bom = csv_bom("parent,part,qty\n,TOP,\nTOP,00123,1\n")
    assert "00123" in bom.parts


def test_part_numbers_differing_only_by_case_are_flagged():
    bom = csv_bom("parent,part,qty\n,TOP,\nTOP,abc-100,1\nTOP,ABC-100,1\n")
    assert "BF108" in rule_ids(bom)


def test_surrounding_spaces_are_trimmed():
    bom = csv_bom("parent,part,qty\n,TOP,\nTOP,  ABC-100  ,1\n")
    assert "ABC-100" in bom.parts


def test_teamcenter_bom_line_title_column():
    # Structure Manager's default export: everything in "BOM Line"
    bom = csv_bom("BOM Line,Level,Quantity\nTRK-100/B;1-Tracker,0,\nTRK-110/A;1-Bracket assembly,1,2\n"
                  "SCR-M3-8/A;1-Screw M3x8,2,4\n")
    assert bom.platform == "teamcenter"
    assert bom.parts["TRK-110"].revision == "A"
    assert bom.parts["TRK-110"].name == "Bracket assembly"
    assert [(u.parent, u.child, str(u.quantity)) for u in bom.usages] == [("TRK-100", "TRK-110", "2"),
                                                                           ("TRK-110", "SCR-M3-8", "4")]


# ── messy files ────────────────────────────────────────────────────────────


def test_windows_encoded_export_with_special_characters(tmp_path):
    p = tmp_path / "bom.csv"
    p.write_bytes("parent,part,description,qty\n,TOP,Top,\nTOP,C1,Cap 10µF Ø5,1\n".encode("cp1252"))
    assert bf.load(p).parts["C1"].name == "Cap 10µF Ø5"


def test_utf8_bom_marker_from_excel(tmp_path):
    p = tmp_path / "bom.csv"
    p.write_bytes(bytes([0xEF, 0xBB, 0xBF]) + b"parent,part,qty\n,TOP,\nTOP,X,1\n")  # UTF-8 byte-order mark
    assert set(bf.load(p).parts) == {"TOP", "X"}


def test_excel_report_with_title_rows_numbers_dates_and_total_row(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["BOM Report - generated 2026-12-01"])
    ws.append([])
    ws.append(["Level", "Part Number", "Description", "Qty", "Valid From"])
    ws.append([0, 1001, "Top", None, None])
    ws.append([1, 2002, "Bracket", 2, datetime(2026, 1, 1)])
    ws.append([1, 3003.0, "Screw", 4.0, None])          # Excel stores whole numbers as floats
    ws.append([None, None, "Total", 6, None])            # footer row
    p = tmp_path / "bom.xlsx"
    wb.save(p)
    bom = bf.load(p)
    assert set(bom.parts) == {"1001", "2002", "3003"}   # not "3003.0", and no blank footer part
    assert str(bom.usages[0].effectivity.date_from) == "2026-01-01"
    assert "EBOM001" not in rule_ids(bom)


def test_header_only_export_is_an_error_not_a_pass():
    bom = csv_bom("parent,part,qty\n")
    assert "BF109" in rule_ids(bom) and bf.validate(bom).errors >= 1


def test_line_missing_its_part_number_is_still_reported():
    bom = csv_bom("parent,part,qty\n,TOP,\nTOP,,2\n")
    assert "EBOM001" in rule_ids(bom)


def test_duplicate_rows_from_a_repeated_export():
    bom = csv_bom("parent,find_no,part,qty\n,,TOP,\nTOP,10,A,1\nTOP,10,A,1\n")
    assert rule_ids(bom) & {"EBOM005", "EBOM006"}


# ── structure ──────────────────────────────────────────────────────────────


def test_circular_reference_is_reported_and_nothing_hangs():
    bom = csv_bom("parent,part,qty,cost\n,A,,\nA,B,1,1\nB,A,1,1\n")
    start = time.time()
    assert "EBOM004" in rule_ids(bom)
    bf.rollup(bom, "A")
    assert time.time() - start < 2


def test_line_under_a_parent_that_is_not_in_the_file():
    bom = csv_bom("parent,part,qty\n,TOP,\nTOP,X,1\nGHOST,Y,1\n")
    assert "EBOM003" in rule_ids(bom)


def test_zero_and_negative_quantities():
    bom = csv_bom("parent,part,qty\n,TOP,\nTOP,X,0\nTOP,Y,-1\n")
    assert "EBOM010" in rule_ids(bom)


def test_shared_part_quantity_multiplies_through_levels():
    # 3 sub-assemblies, each with 4 screws, plus 2 loose screws = 14
    bom = csv_bom("parent,part,qty,cost\n,TOP,,\nTOP,SA,3,\nSA,SCREW,4,0.10\nTOP,SCREW,2,0.10\n")
    r = bf.rollup(bom, "TOP")
    assert r.flat["SCREW"] == 14
    assert r.cost == to_decimal("1.40")


def test_phantom_assembly_quantities_multiply_into_the_mbom():
    bom = csv_bom("parent,part,qty,part_type,status,uom\n,TOP,,assembly,Released,EA\n"
                  "TOP,PH,2,phantom,Released,EA\nPH,S,3,part,Released,EA\n")
    res = bf.transform(bom, {"rules": [{"match": {"part_type": "phantom"}, "action": "phantom"}]}, "TOP")
    assert [(u.parent, u.child, str(u.quantity)) for u in res.mbom.usages] == [("TOP", "S", "6")]


# ── engineering changes ────────────────────────────────────────────────────


def test_renumbered_find_numbers_are_not_reported_as_add_and_remove():
    a = csv_bom("parent,find_no,part,qty\n,,TOP,\nTOP,10,A,1\nTOP,20,B,2\n")
    b = csv_bom("parent,find_no,part,qty\n,,TOP,\nTOP,100,A,1\nTOP,200,B,3\n")
    d = bf.diff(a, b)
    assert d.counts["added"] == 0 and d.counts["removed"] == 0 and d.counts["renumbered"] == 2
    b_line = next(c for c in d.changes if c.child == "B")
    assert b_line.after == {"find_number": "200", "quantity": "3"}


def test_part_swap_at_same_position_is_a_replacement():
    a = csv_bom("parent,find_no,part,qty\n,,TOP,\nTOP,10,OLD,1\n")
    b = csv_bom("parent,find_no,part,qty\n,,TOP,\nTOP,10,NEW,3\n")
    assert [c.kind for c in bf.diff(a, b).changes] == ["replaced"]


def test_unit_respelling_is_not_an_engineering_change():
    a = csv_bom("parent,find_no,part,qty,uom\n,,TOP,,EA\nTOP,10,A,1,EA\n")
    b = csv_bom("parent,find_no,part,qty,uom\n,,TOP,,EA\nTOP,10,A,1,each\n")
    assert bf.diff(a, b).is_empty


def test_impact_of_obsoleting_a_shared_part_reaches_every_assembly():
    bom = csv_bom("parent,part,qty,status\n,P1,,Released\n,P2,,Released\nP1,SA,1,Released\nP2,SA,1,Released\n"
                  "SA,BOLT,4,Released\n")
    rep = bf.impact(bom, "BOLT", "obsolete")
    assert {path[0] for path in rep.where_used} == {"P1", "P2"}
    assert set(rep.extended_qty) == {"P1", "P2"}


# ── scale ──────────────────────────────────────────────────────────────────


def test_sixty_thousand_line_bom_is_fast():
    lines = ["parent,find_no,part,qty,cost", ",,TOP,,"]
    for i in range(200):
        lines.append(f"TOP,{i},SA{i},1,")
        lines += [f"SA{i},{j},P{i}_{j % 150},2,0.5" for j in range(300)]
    start = time.time()
    bom = csv_bom("\n".join(lines) + "\n")
    bf.validate(bom)
    bf.rollup(bom, "TOP")
    bf.diff(bom, bom)
    assert len(bom.usages) == 60200
    assert time.time() - start < 20


def test_source_has_no_invisible_characters():
    # A byte-order mark or no-break space pasted into code is invisible in review and has bitten us before.
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    invisible = {chr(0xFEFF), chr(0xA0), chr(0x200B)}
    bad = [str(p.relative_to(root)) for folder in ("src", "tests") for p in (root / folder).rglob("*.py")
           if invisible & set(p.read_text(encoding="utf-8"))]
    assert bad == []
