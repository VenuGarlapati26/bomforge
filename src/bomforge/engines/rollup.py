"""Roll-ups: cost, mass and a flattened buy list.

Cost of an assembly is the sum over its children of ``quantity × child
roll-up``. An assembly that has its own cost *and* children contributes its
own cost plus its children (its own cost is treated as added labour or
overhead). Mass is summed over leaf parts only, because an assembly's own
mass normally already includes its children. Parts that lack data are listed so the user can see
exactly why a total is incomplete.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional

from ..model import Bom, fmt_num


@dataclass
class Rollup:
    root: str
    cost: Optional[Decimal]
    mass: Optional[Decimal]
    missing_cost: List[str] = field(default_factory=list)
    missing_mass: List[str] = field(default_factory=list)
    flat: Dict[str, Decimal] = field(default_factory=dict)  # leaf part → total quantity

    def to_dict(self) -> dict:
        return {
            "root": self.root,
            "cost": fmt_num(self.cost) if self.cost is not None else None,
            "mass": fmt_num(self.mass) if self.mass is not None else None,
            "cost_complete": not self.missing_cost,
            "mass_complete": not self.missing_mass,
            "missing_cost": self.missing_cost,
            "missing_mass": self.missing_mass,
            "buy_list": [{"part": k, "quantity": fmt_num(v)} for k, v in sorted(self.flat.items())],
        }


def rollup(bom: Bom, root: Optional[str] = None, *, on: Optional[date] = None, unit: Optional[int] = None) -> Rollup:
    r = root or (bom.roots[0] if bom.roots else None)
    if r is None:
        raise ValueError("BOM has no root assembly")
    cost = Decimal(0)
    mass = Decimal(0)
    any_cost = any_mass = False
    missing_cost, missing_mass = set(), set()
    flat: Dict[str, Decimal] = defaultdict(Decimal)
    root_part = bom.part(r)
    if root_part.cost is not None:
        cost += root_part.cost
        any_cost = True
    if root_part.mass is not None and not bom.children(r):
        mass += root_part.mass
        any_mass = True
    for line in bom.explode(r, on=on, unit=unit):
        if line.level == 0 or line.cycle:
            continue
        p = bom.parts[line.part_id]
        if p.is_document:
            continue
        is_leaf = not bom.children(p.id)
        if p.cost is not None:
            cost += p.cost * line.extended_qty
            any_cost = True
        elif is_leaf:
            missing_cost.add(p.id)
        if is_leaf:
            flat[p.id] += line.extended_qty
            if p.mass is not None:
                mass += p.mass * line.extended_qty
                any_mass = True
            else:
                missing_mass.add(p.id)
    return Rollup(r, cost if any_cost else None, mass if any_mass else None,
                  sorted(missing_cost), sorted(missing_mass), dict(flat))
