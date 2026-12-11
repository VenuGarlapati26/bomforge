"""Validation: ebom-validator's EBOM rules plus graph-aware BF rules.

The EBOM0xx rules come from `ebom-validator <https://github.com/VenuGarlapati26/ebom-validator>`_
(quantities, find numbers, cycles, revisions, release state...). bomforge
converts its neutral graph to ebom-validator lines and runs them unchanged, so
the two projects never drift apart.

The BF1xx rules here need things only the graph model has: effectivity,
reference designators, substitutes, make/buy and per-usage units.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from itertools import combinations
from typing import Callable, Dict, Iterable, List, Optional

from ebom_validator import BOM as EBom
from ebom_validator import BOMLine, Config, Issue, Severity, ValidationReport
from ebom_validator import validate as ebom_validate

from ..model import Bom, Usage, fmt_num, norm_uom


def to_ebom(bom: Bom) -> EBom:
    """Convert the graph into ebom-validator's flat line list (file order)."""
    lines: List[BOMLine] = []
    with_level = bom.has_field("level")
    for r in bom.roots:
        p = bom.parts[r]
        lines.append(BOMLine(item_id=p.id, revision=p.revision, name=p.name, release_status=p.status,
                             uom=p.uom, has_design=p.has_design, level=0 if with_level else None, row=None))
    for u in sorted(bom.usages, key=lambda x: x.row or 0):
        p = bom.parts[u.child]
        qty = u.quantity_raw
        if qty is None and u.quantity is not None:
            qty = fmt_num(u.quantity)
        extra = {}
        if "_raw_item_id" in u.attrs:
            extra["_raw_item_id"] = u.attrs["_raw_item_id"]
        lines.append(BOMLine(
            item_id=u.child, revision=u.child_revision or p.revision, name=p.name, parent_id=u.parent,
            find_number=u.find_number, quantity=qty, uom=u.uom or p.uom,
            release_status=u.child_status if u.child_status is not None else p.status,
            has_design=p.has_design, level=u.attrs.get("_level") if with_level else None, row=u.row, extra=extra,
        ))
    fields = set(bom.present_fields)
    if "status" in fields:
        fields.add("release_status")
    if not with_level:
        fields.discard("level")
    return EBom(lines=lines, source=bom.source, present_fields=frozenset(fields))


# ── BF rules ────────────────────────────────────────────────────────────────


@dataclass
class BFRule:
    id: str
    name: str
    severity: Severity
    summary: str
    fn: Callable[[Bom, Config], List[Issue]]


BF_RULES: Dict[str, BFRule] = {}


def bf_rule(id: str, name: str, severity: Severity, summary: str):
    def deco(fn):
        BF_RULES[id] = BFRule(id, name, severity, summary, fn)
        return fn

    return deco


def _issue(rid: str, u: Optional[Usage], item: str, msg: str, rec: str = "",
           severity: Optional[Severity] = None) -> Issue:
    r = BF_RULES[rid]
    return Issue(rule_id=rid, rule_name=r.name, severity=severity or r.severity, item_id=item, message=msg,
                 recommendation=rec, row=u.row if u else None)


@bf_rule("BF101", "effectivity-overlap", Severity.ERROR,
         "Two lines for the same position are effective at the same time.")
def effectivity_overlap(bom: Bom, cfg: Config) -> List[Issue]:
    out = []
    groups: Dict[tuple, List[Usage]] = defaultdict(list)
    for u in bom.usages:
        if u.find_number:
            groups[(u.parent, u.find_number)].append(u)
    for (parent, fn), us in groups.items():
        if len(us) < 2 or all(u.effectivity.is_always for u in us):
            continue
        for a, b in combinations(us, 2):
            if a.effectivity.overlaps(b.effectivity):
                out.append(_issue("BF101", b, b.child,
                                  f"Find no. {fn} under {parent}: {a.child} ({a.effectivity}) and {b.child} "
                                  f"({b.effectivity}) are both effective.",
                                  "Close the old line's effectivity before the new one starts."))
    return out


@bf_rule("BF102", "uom-mismatch", Severity.WARNING, "The same part is used with different units of measure.")
def uom_mismatch(bom: Bom, cfg: Config) -> List[Issue]:
    by_child: Dict[str, Dict[str, Usage]] = defaultdict(dict)
    for u in bom.usages:
        unit = norm_uom(u.uom or bom.parts[u.child].uom) or ""
        if unit:
            by_child[u.child].setdefault(unit, u)
    return [_issue("BF102", list(units.values())[-1], child,
                   f"{child} is used in units {', '.join(sorted(units))}.",
                   "Use one base unit; convert quantities on the lines that differ.")
            for child, units in by_child.items() if len(units) > 1]


@bf_rule("BF103", "buy-part-has-children", Severity.WARNING,
         "A purchased part has its own BOM, so its children would be ordered twice.")
def buy_part_has_children(bom: Bom, cfg: Config) -> List[Issue]:
    return [_issue("BF103", None, p.id, f"{p.label} is a buy part but has {len(bom.children(p.id))} child line(s).",
                   "Mark it as make/phantom, or remove the child lines from the purchased assembly.")
            for p in bom.parts.values() if p.make_buy == "buy" and bom.children(p.id)]


@bf_rule("BF104", "refdes-count-mismatch", Severity.ERROR,
         "Number of reference designators differs from the quantity.")
def refdes_count(bom: Bom, cfg: Config) -> List[Issue]:
    out = []
    for u in bom.usages:
        if not u.ref_des or u.quantity is None or u.quantity != u.quantity.to_integral_value():
            continue
        if len(u.ref_des) != int(u.quantity):
            out.append(_issue("BF104", u, u.child,
                              f"{u.child} under {u.parent}: quantity {fmt_num(u.quantity)} but "
                              f"{len(u.ref_des)} designator(s) ({', '.join(u.ref_des[:6])}"
                              f"{'…' if len(u.ref_des) > 6 else ''}).",
                              "Make the quantity equal the designator count."))
    return out


@bf_rule("BF105", "duplicate-refdes", Severity.ERROR, "A reference designator is used twice in one assembly.")
def duplicate_refdes(bom: Bom, cfg: Config) -> List[Issue]:
    out = []
    for parent in {u.parent for u in bom.usages}:
        seen: Dict[str, Usage] = {}
        for u in bom.children(parent):
            for d in u.ref_des:
                if d in seen and seen[d] is not u and seen[d].effectivity.overlaps(u.effectivity):
                    msg = f"{d} under {parent} is used by {seen[d].child} and {u.child}."
                    out.append(_issue("BF105", u, u.child, msg, "Each designator must map to exactly one placement."))
                seen.setdefault(d, u)
    return out


@bf_rule("BF106", "bad-substitute", Severity.WARNING, "A substitute is obsolete or the same as the primary part.")
def bad_substitute(bom: Bom, cfg: Config) -> List[Issue]:
    out = []
    for u in bom.usages:
        for s in u.substitutes:
            if s == u.child:
                out.append(_issue("BF106", u, u.child, f"{u.child} lists itself as a substitute.", "Remove it.",
                                  severity=Severity.ERROR))
            elif s in bom.parts and cfg.is_obsolete(bom.parts[s].status):
                out.append(_issue("BF106", u, u.child,
                                  f"Substitute {s} for {u.child} is '{bom.parts[s].status}'.",
                                  "Drop the obsolete substitute or qualify a new one."))
    return out


@bf_rule("BF107", "missing-cost", Severity.INFO, "A purchased leaf part has no cost, so cost roll-ups are incomplete.")
def missing_cost(bom: Bom, cfg: Config) -> List[Issue]:
    if "cost" not in bom.present_fields:
        return []
    return [_issue("BF107", None, pid, f"{bom.parts[pid].label} has no cost.", "Add a standard cost.")
            for pid in bom.leaves
            if bom.parts[pid].cost is None and bom.parents(pid) and not bom.parts[pid].is_document]


@bf_rule("BF108", "part-id-case-variant", Severity.WARNING,
         "Two part numbers differ only by letter case or spacing, so they are probably the same part.")
def case_variant(bom: Bom, cfg: Config) -> List[Issue]:
    groups: Dict[str, List[str]] = defaultdict(list)
    for pid in bom.parts:
        if pid:
            groups["".join(pid.split()).upper()].append(pid)
    return [_issue("BF108", None, ids[0], f"Part numbers {', '.join(sorted(ids))} differ only by case or spacing.",
                   "Merge them under one part number, or confirm they really are different parts.")
            for ids in groups.values() if len(ids) > 1]


@bf_rule("BF109", "empty-bom", Severity.ERROR, "The file has no BOM lines, so nothing was checked.")
def empty_bom(bom: Bom, cfg: Config) -> List[Issue]:
    if bom.usages:
        return []
    return [_issue("BF109", None, "", "No BOM lines were found (no parent-child rows).",
                   "Check that the export includes the structure, not only a parts list or the header row.")]


def list_rules() -> List[dict]:
    from ebom_validator import list_rules as ebom_rules

    rows = [{"id": r.id, "name": r.name, "severity": r.severity.value, "summary": r.summary, "source": "ebom-validator"}
            for r in ebom_rules()]
    rows += [{"id": r.id, "name": r.name, "severity": r.severity.value, "summary": r.summary, "source": "bomforge"}
             for r in BF_RULES.values()]
    return rows


def validate(bom: Bom, config: Optional[Config] = None, only: Optional[Iterable[str]] = None) -> ValidationReport:
    cfg = config or Config()
    wanted = {o.upper() for o in only} if only else None
    eb = to_ebom(bom)
    ebom_only = [w for w in wanted if not w.startswith("BF")] if wanted else None
    report = ebom_validate(eb, cfg, only=ebom_only) if (wanted is None or ebom_only) else \
        ValidationReport(bom.source, len(eb), [], [])

    # Effectivity-split lines legitimately share a find number; drop EBOM006 for those.
    split_ok = set()
    groups: Dict[tuple, List[Usage]] = defaultdict(list)
    for u in bom.usages:
        if u.find_number:
            groups[(u.parent, u.find_number)].append(u)
    for us in groups.values():
        if len(us) > 1 and all(not a.effectivity.overlaps(b.effectivity) for a, b in combinations(us, 2)):
            split_ok.update(u.row for u in us)
    issues = [i for i in report.issues if not (i.rule_id == "EBOM006" and i.row in split_ok)]
    ran = list(report.rules_run)
    for r in BF_RULES.values():
        if r.id in cfg.disabled_rules or r.name in cfg.disabled_rules:
            continue
        if wanted is not None and r.id not in wanted and r.name.upper() not in wanted:
            continue
        ran.append(r.id)
        issues.extend(r.fn(bom, cfg))
    issues.sort(key=lambda i: (-i.severity.rank, i.row or 0, i.rule_id))
    return ValidationReport(source=bom.source, total_lines=len(eb), issues=issues, rules_run=ran)


__all__ = ["validate", "to_ebom", "list_rules", "BF_RULES", "Config", "Severity", "ValidationReport", "Decimal"]
