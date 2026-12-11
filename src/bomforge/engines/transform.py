"""EBOM → MBOM transformation driven by a rules file.

Every company restructures its engineering BOM differently for manufacturing,
so bomforge does not hard-code one conversion. A YAML (or JSON) rules file
lists ``match`` → ``action`` rules, applied top-down:

.. code-block:: yaml

    name: Plant 1000 MBOM
    plant: "1000"
    renumber: "{id}"              # MBOM part number template; {id} {revision} {plant}
    find_number_step: 10
    default_operation: "0010"
    rules:
      - match: {part_type: [document, drawing, cad]}
        action: exclude           # not manufactured: drop the line
      - match: {part_type: phantom}
        action: phantom           # dissolve: children move up, quantities multiply
      - match: {id: "GLUE-*"}
        action: consumable        # keep, flag as bulk/consumable
      - match: {name: "/(?i)bolt|screw|nut|washer/"}
        action: operation
        operation: "0020"         # assign to a routing operation
      - match: {make_buy: buy}
        action: set
        set: {procurement: F}
    add:                          # plant-only items that the EBOM never has
      - {parent: "@root", child: PKG-BOX-01, quantity: 1, uom: EA,
         name: Shipping box, status: Released, operation: "0090"}

Match keys: ``id``, ``name``, ``status``, ``part_type``, ``make_buy``,
``parent``, ``revision`` and ``attr.<column>``. Values are exact (case
insensitive), lists (any of), globs (``TRK-1*``) or ``/regex/``.

Actions: ``exclude``, ``phantom``, ``consumable``, ``operation``, ``set``,
``keep``. The first ``exclude``/``phantom`` that matches decides structure;
``set``/``operation``/``consumable`` from every matching rule accumulate.

Every MBOM line records where it came from (``source_path``) so changes can
be traced back to the engineering structure.
"""

from __future__ import annotations

import fnmatch
import json
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from ..model import Bom, Part, Usage, fmt_num, to_decimal

STRUCTURAL = {"exclude", "phantom"}
ACTIONS = STRUCTURAL | {"consumable", "operation", "set", "keep"}
MATCH_KEYS = {"id", "name", "status", "part_type", "make_buy", "parent", "revision"}
TOP_KEYS = {"name", "plant", "renumber", "find_number_step", "default_operation", "rules", "add", "description"}


class RulesError(ValueError):
    pass


@dataclass
class Rule:
    match: Dict[str, Any]
    action: str
    set: Dict[str, Any] = field(default_factory=dict)
    operation: Optional[str] = None
    index: int = 0

    def matches(self, part: Part, parent: str) -> bool:
        for key, want in self.match.items():
            if key == "parent":
                have: Any = parent
            elif key.startswith("attr."):
                have = part.attrs.get(key[5:])
            else:
                have = getattr(part, key, None)
            if not _match_value(have, want):
                return False
        return True


def _match_value(have: Any, want: Any) -> bool:
    if isinstance(want, list):
        return any(_match_value(have, w) for w in want)
    if want is None:
        return have is None
    if have is None:
        return False
    h, w = str(have), str(want)
    if len(w) >= 2 and w.startswith("/") and w.endswith("/"):
        return re.search(w[1:-1], h) is not None
    if any(ch in w for ch in "*?["):
        return fnmatch.fnmatchcase(h.lower(), w.lower())
    return h.lower() == w.lower()


@dataclass
class RuleSet:
    name: str = "MBOM"
    plant: Optional[str] = None
    renumber: str = "{id}"
    find_number_step: int = 10
    default_operation: Optional[str] = None
    rules: List[Rule] = field(default_factory=list)
    add: List[Dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> RuleSet:
        if not isinstance(data, dict):
            raise RulesError("rules file must be a mapping at the top level")
        unknown = set(data) - TOP_KEYS
        if unknown:
            raise RulesError(f"unknown top-level key(s): {', '.join(sorted(unknown))}")
        rules = []
        for i, r in enumerate(data.get("rules") or [], start=1):
            if not isinstance(r, dict) or "action" not in r:
                raise RulesError(f"rule {i}: needs an 'action'")
            action = str(r["action"]).lower()
            if action not in ACTIONS:
                raise RulesError(f"rule {i}: unknown action {action!r} (use {', '.join(sorted(ACTIONS))})")
            match = r.get("match") or {}
            bad = [k for k in match if k not in MATCH_KEYS and not k.startswith("attr.")]
            if bad:
                raise RulesError(f"rule {i}: unknown match key(s) {bad}")
            extra = set(r) - {"match", "action", "set", "operation"}
            if extra:
                raise RulesError(f"rule {i}: unknown key(s) {sorted(extra)}")
            if action == "operation" and not r.get("operation"):
                raise RulesError(f"rule {i}: 'operation' action needs an 'operation' value")
            rules.append(Rule(match, action, dict(r.get("set") or {}),
                              None if r.get("operation") is None else str(r.get("operation")), i))
        for j, a in enumerate(data.get("add") or [], start=1):
            if not isinstance(a, dict) or "child" not in a:
                raise RulesError(f"add {j}: needs at least 'child'")
        try:
            step = int(data.get("find_number_step", 10))
        except (TypeError, ValueError):
            raise RulesError("find_number_step must be an integer") from None
        return cls(
            name=str(data.get("name") or "MBOM"),
            plant=None if data.get("plant") is None else str(data.get("plant")),
            renumber=str(data.get("renumber") or "{id}"),
            find_number_step=step,
            default_operation=None if data.get("default_operation") is None else str(data["default_operation"]),
            rules=rules,
            add=list(data.get("add") or []),
        )

    @classmethod
    def load(cls, path: Union[str, Path]) -> RuleSet:
        p = Path(path)
        text = p.read_text(encoding="utf-8")
        if p.suffix.lower() == ".json":
            return cls.from_dict(json.loads(text))
        try:
            import yaml
        except ImportError as e:  # pragma: no cover
            raise ImportError("YAML rules need PyYAML: pip install pyyaml (or use a .json rules file)") from e
        return cls.from_dict(yaml.safe_load(text))


@dataclass
class TransformResult:
    mbom: Bom
    ruleset: str
    excluded: List[Tuple[str, str]]  # (parent, child)
    phantoms: List[str]
    applied: Dict[int, int]  # rule index → times matched

    def to_dict(self) -> Dict[str, Any]:
        return {"ruleset": self.ruleset, "mbom_parts": len(self.mbom.parts), "mbom_lines": len(self.mbom.usages),
                "excluded": [list(x) for x in self.excluded], "phantoms": self.phantoms,
                "rules_applied": {str(k): v for k, v in sorted(self.applied.items())}}


def transform(ebom: Bom, rules: Union[RuleSet, Dict[str, Any]], root: Optional[str] = None, *,
              on: Optional[date] = None, unit: Optional[int] = None) -> TransformResult:
    rs = rules if isinstance(rules, RuleSet) else RuleSet.from_dict(rules)
    r = root or (ebom.roots[0] if ebom.roots else None)
    if r is None:
        raise ValueError("EBOM has no root")
    applied: Dict[int, int] = {}
    excluded: List[Tuple[str, str]] = []
    phantoms: List[str] = []

    def mid(p: Part) -> str:
        return rs.renumber.format(id=p.id, revision=p.revision or "", plant=rs.plant or "")

    parts: Dict[str, Part] = {}
    lines: Dict[Tuple[str, str, Optional[str]], Usage] = {}
    order: List[Tuple[str, str, Optional[str]]] = []
    built: set = set()

    def ensure(p: Part) -> str:
        m = mid(p)
        if m not in parts:
            parts[m] = Part(m, p.revision, p.name, p.status, p.uom, p.make_buy, p.part_type, p.cost, p.mass,
                            p.has_design, {**p.attrs, "ebom_id": p.id})
        return m

    def build(node: str, mparent: str, mult: Decimal, path: Tuple[str, ...]) -> None:
        for u in ebom.children(node):
            if not u.effectivity.applies(on, unit):
                continue
            child = ebom.parts[u.child]
            if u.child in path:
                continue  # cycle: validation reports it; don't loop forever
            hits = [rule for rule in rs.rules if rule.matches(child, node)]
            for h in hits:
                applied[h.index] = applied.get(h.index, 0) + 1
            structural = next((h.action for h in hits if h.action in STRUCTURAL), None)
            qty = (u.quantity if u.quantity is not None else Decimal(0)) * mult
            if structural == "exclude":
                excluded.append((node, u.child))
                continue
            if structural == "phantom":
                phantoms.append(u.child)
                build(u.child, mparent, qty, path + (u.child,))
                continue
            attrs: Dict[str, Any] = {}
            op = rs.default_operation
            for h in hits:
                if h.action == "operation":
                    op = h.operation
                elif h.action == "consumable":
                    attrs["consumable"] = True
                if h.set:
                    attrs.update(h.set)
                    if h.action == "operation" and "operation" in h.set:
                        op = str(h.set["operation"])
            if op is not None:
                attrs["operation"] = op
            m = ensure(child)
            mp = parts[m]
            for k in ("make_buy", "part_type", "status", "name"):
                if k in attrs:
                    setattr(mp, k, attrs.pop(k))
            key = (mparent, m, op)
            if key in lines:  # phantom flattening can bring the same part twice
                ex = lines[key]
                ex.quantity = (ex.quantity or Decimal(0)) + qty
                ex.quantity_raw = fmt_num(ex.quantity)
                ex.attrs.setdefault("source_paths", []).append("/".join(path + (u.child,)))
                ex.ref_des = tuple(dict.fromkeys(ex.ref_des + u.ref_des))
            else:
                lines[key] = Usage(
                    parent=mparent, child=m, quantity=qty, quantity_raw=fmt_num(qty), uom=u.uom,
                    ref_des=u.ref_des, effectivity=u.effectivity, substitutes=u.substitutes,
                    attrs={**attrs, "source_paths": ["/".join(path + (u.child,))], "ebom_find_number": u.find_number},
                    child_revision=u.child_revision, child_status=u.child_status,
                )
                order.append(key)
            if m not in built:
                built.add(m)
                build(u.child, m, Decimal(1), path + (u.child,))

    root_m = ensure(ebom.part(r))
    built.add(root_m)
    build(r, root_m, Decimal(1), (r,))

    for a in rs.add:
        parent = root_m if a.get("parent", "@root") == "@root" else str(a["parent"])
        cid = str(a["child"])
        parts.setdefault(parent, Part(parent))
        parts.setdefault(cid, Part(cid, a.get("revision"), a.get("name"), a.get("status"), a.get("uom"),
                                   a.get("make_buy", "buy"), a.get("part_type"), to_decimal(a.get("cost"))))
        q = to_decimal(a.get("quantity", 1)) or Decimal(1)
        op = a.get("operation", rs.default_operation)
        key = (parent, cid, None if op is None else str(op))
        lines[key] = Usage(parent=parent, child=cid, quantity=q, quantity_raw=fmt_num(q), uom=a.get("uom"),
                           attrs={"operation": key[2], "added_by_rules": True})
        order.append(key)

    # renumber find numbers per parent in first-seen order
    counters: Dict[str, int] = {}
    usages: List[Usage] = []
    for i, key in enumerate(order, start=1):
        u = lines[key]
        counters[u.parent] = counters.get(u.parent, 0) + rs.find_number_step
        u.find_number = str(counters[u.parent])
        u.row = i
        usages.append(u)

    fields = set(ebom.present_fields) | {"item_id", "parent_id", "find_number", "quantity"}
    fields.discard("level")
    mbom = Bom(parts.values(), usages, source=f"{ebom.source or 'ebom'} → {rs.name}", platform="mbom",
               present_fields=fields, root_hint=root_m)
    return TransformResult(mbom, rs.name, excluded, sorted(set(phantoms)), applied)


__all__ = ["transform", "RuleSet", "RulesError", "TransformResult"]
