from datetime import date
from decimal import Decimal

from bomforge import Bom, Effectivity, Part, Usage


def make(edges):
    return Bom(usages=[Usage(p, c, Decimal(q), find_number=str(i * 10)) for i, (p, c, q) in enumerate(edges, 1)])


def test_explode_extended_quantities():
    bom = make([("A", "B", 2), ("B", "C", 3), ("A", "C", 1)])
    lines = bom.explode()
    assert [(ln.part_id, ln.level, str(ln.extended_qty)) for ln in lines] == [
        ("A", 0, "1"), ("B", 1, "2"), ("C", 2, "6"), ("C", 1, "1")]
    assert bom.extended_quantity("C") == {"A": Decimal(7)}


def test_cycles_found_and_explode_terminates():
    bom = make([("A", "B", 1), ("B", "C", 1), ("C", "B", 1)])
    assert bom.find_cycles() == [["B", "C", "B"]]
    lines = bom.explode("A")
    assert any(ln.cycle for ln in lines)
    assert len(lines) < 10


def test_where_used_paths():
    bom = make([("A", "X", 1), ("B", "X", 1), ("A", "M", 1), ("M", "X", 2)])
    assert bom.where_used("X") == [("A", "M", "X"), ("A", "X"), ("B", "X")]
    assert bom.ancestors("X") == {"A", "B", "M"}


def test_effectivity_filtering_and_overlap():
    e1 = Effectivity(date(2026, 1, 1), date(2026, 6, 30))
    e2 = Effectivity(date(2026, 7, 1), None)
    assert not e1.overlaps(e2)
    assert e1.overlaps(Effectivity(date(2026, 6, 1), None))
    assert Effectivity(unit_from=1, unit_to=99).applies(unit=50)
    bom = Bom(usages=[Usage("A", "OLD", Decimal(1), effectivity=e1), Usage("A", "NEW", Decimal(1), effectivity=e2)])
    assert [ln.part_id for ln in bom.explode(on=date(2026, 8, 1))] == ["A", "NEW"]


def test_deep_structure_no_recursion_error():
    edges = [(f"P{i}", f"P{i + 1}", 1) for i in range(3000)]
    bom = make(edges)
    assert len(bom.explode()) == 3001
    assert bom.find_cycles() == []


def test_part_document_flag():
    assert Part("D", part_type="Drawing").is_document
    assert not Part("X").is_document
