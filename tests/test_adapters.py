import json

import pytest

import bomforge as bf
from bomforge.adapters import detect_platform, dump, dump_native, load_aml_text, load_json_data, load_plmxml_text
from tests.conftest import csv_bom

PLATFORM_FILES = {
    "teamcenter/rev_a.csv": ("teamcenter", "TRK-100", 15),
    "windchill/product_structure.csv": ("windchill", "DRN-500", 7),
    "sap/cs12_explosion.csv": ("sap", "PUMP-9000", 8),
    "3dexperience/ebom.csv": ("3dexperience", "BIKE-1", 5),
    "arena/bom.csv": ("arena", "SNS-200", 4),
    "agile/bom.csv": ("agile", "CTRL-1", 4),
    "aras/part_bom.xml": ("aras", "VLV-300", 4),
    "plmxml/gearbox.xml": ("teamcenter-plmxml", "GBX-700", 3),
}


@pytest.mark.parametrize("rel,expected", PLATFORM_FILES.items())
def test_every_platform_example_loads(ex, rel, expected):
    platform, root, n_parts = expected
    bom = bf.load(ex / rel)
    assert bom.platform == platform
    assert bom.roots == [root]
    assert len(bom.parts) == n_parts


def test_indented_levels_build_parents(rev_a):
    assert {u.child for u in rev_a.children("TRK-110")} == {"TRK-111", "TRK-112", "SCR-M3-8"}
    assert rev_a.part("TRK-120").make_buy == "make"
    assert str(rev_a.part("TRK-111").cost) == "4.20"


def test_refdes_ranges_expand(rev_a):
    u = next(u for u in rev_a.usages if u.child == "RES-10K")
    assert u.ref_des == ("R1", "R2", "R3", "R4")


def test_sap_decimal_comma_dates_and_status_map(ex):
    bom = bf.load(ex / "sap" / "cs12_explosion.csv")
    oil = next(u for u in bom.usages if u.child == "OIL-ISO46")
    assert str(oil.quantity) == "0.25"
    imp = next(u for u in bom.usages if u.child == "IMP-9020")
    assert imp.effectivity.date_to.isoformat() == "2026-06-30"
    assert bom.part("SEAL-9030").status == "obsolete"


def test_aras_substitutes(ex):
    bom = bf.load(ex / "aras" / "part_bom.xml")
    oring = next(u for u in bom.usages if u.child == "ORING-25")
    assert oring.substitutes == ("ORING-25-V",)
    assert bom.part("VLV-310").make_buy == "buy"


def test_plmxml_quantities(ex):
    bom = bf.load(ex / "plmxml" / "gearbox.xml")
    assert bom.extended_quantity("BRG-6204") == {"GBX-700": 3}


def test_detect_platform_from_headers():
    assert detect_platform(["bl_item_item_id", "bl_quantity"]) == "teamcenter"
    assert detect_platform(["Number", "Life Cycle State", "Find Number"]) == "windchill"
    assert detect_platform(["IDNRK", "MENGE", "POSNR"]) == "sap"
    assert detect_platform(["part", "qty"]) == "generic"


def test_custom_column_map():
    bom = csv_bom("Teil,Menge,Baugruppe\nA,,\nB,2,A\n",
                  columns={"item_id": ["Teil"], "quantity": ["Menge"], "parent_id": ["Baugruppe"]})
    assert [(u.parent, u.child, str(u.quantity)) for u in bom.usages] == [("A", "B", "2")]


def test_single_level_file_uses_root():
    bom = csv_bom("part,qty\nX,1\nY,3\n", root="KIT-1")
    assert bom.roots == ["KIT-1"]
    assert len(bom.children("KIT-1")) == 2


def test_missing_part_column_has_helpful_error():
    with pytest.raises(ValueError, match="part-number column"):
        csv_bom("foo,bar\n1,2\n")


def test_json_tree_and_native_roundtrip(rev_a):
    tree = {"id": "A", "children": [{"id": "B", "quantity": 2, "children": [{"id": "C", "qty": 3}]}]}
    bom = load_json_data(tree)
    assert bom.extended_quantity("C") == {"A": 6}
    native = dump_native(rev_a)
    back = load_json_data(json.loads(json.dumps(native)))
    assert len(back.parts) == len(rev_a.parts)
    assert [(u.parent, u.child, u.quantity) for u in back.usages] == [(u.parent, u.child, u.quantity)
                                                                      for u in rev_a.usages]
    assert back.usages[6].ref_des == rev_a.usages[6].ref_des


def test_xml_entities_are_rejected():
    evil = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><AML><Item type="Part"/></AML>'
    with pytest.raises(ValueError):
        load_aml_text(evil)
    with pytest.raises(ValueError):
        load_plmxml_text(evil.replace("AML", "PLMXML"))


def test_excel(tmp_path, ex):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Engineering BOM report"])  # title row above the header
    ws.append(["Level", "Part Number", "Qty", "Status"])
    ws.append([0, "A", None, "Released"])
    ws.append([1, "B", 2, "Released"])
    p = tmp_path / "bom.xlsx"
    wb.save(p)
    bom = bf.load(p)
    assert bom.extended_quantity("B") == {"A": 2}


@pytest.mark.parametrize("fmt", ["json", "csv", "indented", "sap", "mermaid", "graphml"])
def test_writers(rev_a, fmt):
    out = dump(rev_a, fmt)
    assert "TRK-111" in out


def test_unsupported_suffix(tmp_path):
    p = tmp_path / "x.pdf"
    p.write_text("x")
    with pytest.raises(ValueError, match="Unsupported"):
        bf.load(p)
