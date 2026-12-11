import pytest

import bomforge as bf
from tests.conftest import csv_bom


def ids(report):
    return sorted({i.rule_id for i in report.issues})


def test_clean_teamcenter_bom_has_no_errors(rev_a):
    rep = bf.validate(rev_a)
    assert rep.errors == 0 and rep.warnings == 0


def test_platform_examples_find_real_problems(ex):
    assert {"EBOM006", "EBOM020", "EBOM021"} <= set(ids(bf.validate(bf.load(ex / "windchill/product_structure.csv"))))
    assert {"BF104", "BF105"} <= set(ids(bf.validate(bf.load(ex / "arena/bom.csv"))))
    assert {"BF101", "EBOM020"} <= set(ids(bf.validate(bf.load(ex / "sap/cs12_explosion.csv"))))


def test_effectivity_split_lines_are_not_duplicate_find_numbers():
    bom = csv_bom("parent,find_no,part,qty,valid_from,valid_to\n,,A,,,\nA,10,OLD,1,2026-01-01,2026-03-31\n"
                  "A,10,NEW,1,2026-04-01,\n")
    assert ids(bf.validate(bom)) == []


def test_bf_rules():
    bom = csv_bom("parent,part,qty,uom,make_buy,ref_des,substitutes,status\n,TOP,,EA,make,,,Released\n"
                  "TOP,BUY1,1,EA,buy,,,Released\nBUY1,X,1,EA,buy,,,Released\nTOP,X,2,M,buy,,,Released\n"
                  "TOP,S,1,EA,buy,,S,Released\n")
    assert {"BF102", "BF103", "BF106"} <= set(ids(bf.validate(bom)))


def test_only_and_disable(rev_a, ex):
    bom = bf.load(ex / "windchill/product_structure.csv")
    assert ids(bf.validate(bom, only=["EBOM020"])) == ["EBOM020"]
    cfg = bf.Config(disabled_rules={"EBOM020", "obsolete-component"})
    assert "EBOM020" not in ids(bf.validate(bom, cfg))


def test_diff_classifies_every_change(rev_a, rev_b):
    d = bf.diff(rev_a, rev_b)
    assert d.counts == {"added": 1, "removed": 1, "replaced": 1, "quantity": 2, "revision": 1, "renumbered": 0,
                        "moved": 0, "attribute": 1, "part": 2}
    rep = next(c for c in d.changes if c.kind == "replaced")
    assert rep.before["child"] == "IC-MCU-01" and rep.after["child"] == "IC-MCU-02"
    assert rep.affected_roots == ["TRK-100"]
    assert str(d.roots[0].cost_before) == "38.780" and str(d.roots[0].cost_after) == "38.170"


def test_diff_detects_moves_and_identical():
    a = csv_bom("parent,part,qty\n,T,\nT,A,1\nT,B,1\nA,X,2\n")
    b = csv_bom("parent,part,qty\n,T,\nT,A,1\nT,B,1\nB,X,2\n")
    d = bf.diff(a, b)
    assert [c.kind for c in d.changes] == ["moved"]
    assert bf.diff(a, a).is_empty


def test_impact_reports_new_problems(rev_a):
    r = bf.impact(rev_a, "RES-10K", "quantity", quantity=5)
    assert r.risk == "high"
    assert [i["rule_id"] for i in r.new_issues] == ["BF104"]
    r2 = bf.impact(rev_a, "SCR-M3-8", "obsolete")
    assert r2.extended_qty == {"TRK-100": "4"}
    assert "EBOM020" in [i["rule_id"] for i in r2.new_issues]
    r3 = bf.impact(rev_a, "LBL-99", "remove") if "LBL-99" in rev_a.parts else None
    assert r3 is None


def test_impact_bad_input(rev_a):
    with pytest.raises(ValueError):
        bf.impact(rev_a, "SCR-M3-8", "explode")
    with pytest.raises(KeyError):
        bf.impact(rev_a, "NOPE", "obsolete")
    with pytest.raises(ValueError):
        bf.impact(rev_a, "SCR-M3-8", "replace")


def test_apply_change_does_not_touch_original(rev_a):
    bf.apply_change(rev_a, "SCR-M3-8", "remove")
    assert any(u.child == "SCR-M3-8" for u in rev_a.usages)


def test_rollup(rev_a):
    r = bf.rollup(rev_a)
    assert str(r.cost) == "38.780"
    assert r.missing_cost == []
    assert str(r.flat["SCR-M3-8"]) == "4"
    assert "DOC-100" not in r.flat


def test_transform_rules(ex, rev_a):
    res = bf.transform(rev_a, bf.RuleSet.load(ex / "mbom_rules.yaml"))
    m = res.mbom
    assert res.excluded == [("TRK-100", "DOC-100")]
    assert res.phantoms == ["TRK-130"]
    assert "TRK-130" not in m.parts and "DOC-100" not in m.parts
    assert {u.child for u in m.children("TRK-100")} >= {"BAT-2000", "CBL-JST", "PKG-BOX-01"}
    screw = next(u for u in m.usages if u.child == "SCR-M3-8")
    assert screw.attrs["operation"] == "0020"
    assert next(u for u in m.usages if u.child == "GLUE-UV").attrs["consumable"] is True
    assert [u.find_number for u in m.children("TRK-110")] == ["10", "20", "30"]
    assert bf.validate(m).errors == 0


def test_phantom_flattening_merges_quantities():
    ebom = csv_bom("parent,part,qty,type\n,T,,\nT,K1,2,phantom\nT,K2,1,phantom\nK1,S,3,\nK2,S,4,\n")
    res = bf.transform(ebom, {"rules": [{"match": {"part_type": "phantom"}, "action": "phantom"}]})
    (u,) = res.mbom.children("T")
    assert (u.child, str(u.quantity)) == ("S", "10")
    assert len(u.attrs["source_paths"]) == 2


@pytest.mark.parametrize("bad", [
    {"rules": [{"action": "explode"}]},
    {"rules": [{"match": {"colour": "red"}, "action": "exclude"}]},
    {"rules": [{"action": "operation"}]},
    {"typo": 1},
])
def test_rules_validation(bad):
    with pytest.raises(bf.RulesError):
        bf.RuleSet.from_dict(bad)


def test_match_globs_and_regex(rev_a):
    rs = bf.RuleSet.from_dict({"rules": [{"match": {"id": "RES-*"}, "action": "exclude"},
                                         {"match": {"name": "/(?i)^cap/"}, "action": "exclude"}]})
    res = bf.transform(rev_a, rs)
    assert "RES-10K" not in res.mbom.parts and "CAP-100N" not in res.mbom.parts
