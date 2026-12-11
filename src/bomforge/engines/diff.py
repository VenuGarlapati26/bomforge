"""Structural BOM diff with change impact (ECO / ECN support).

Lines are matched by *position*: the same parent and find number. When find
numbers are missing, lines are matched by parent and child. That lets the
diff tell apart:

* ``added`` / ``removed`` - a position appears or disappears
* ``replaced`` - same position, different part (a part swap)
* ``quantity`` - same part, new quantity
* ``revision`` - same part, new revision
* ``renumbered`` - same part under the same parent, new find number
* ``moved`` - a part removed from one parent and added under another
* ``attribute`` - unit, reference designators, effectivity, substitutes
* ``part`` - part-level changes (status, name, make/buy, cost)

Every change is then propagated up the structure: which top-level
assemblies it reaches, by which paths, and how the extended quantity and
cost of each top assembly move.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from ..model import Bom, Usage, fmt_num, norm_uom
from .rollup import rollup

CHANGE_KINDS = ("added", "removed", "replaced", "quantity", "revision", "renumbered", "moved", "attribute", "part")


@dataclass
class Change:
    kind: str
    parent: Optional[str]
    child: str
    find_number: Optional[str] = None
    before: Dict[str, Any] = field(default_factory=dict)
    after: Dict[str, Any] = field(default_factory=dict)
    note: str = ""
    affected_roots: List[str] = field(default_factory=list)
    paths: List[List[str]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @property
    def summary(self) -> str:
        pos = f" (find {self.find_number})" if self.find_number else ""
        where = f" under {self.parent}" if self.parent else ""
        if self.kind == "replaced":
            return f"{self.before.get('child')} → {self.after.get('child')}{where}{pos}"
        if self.kind == "quantity":
            return f"{self.child}{where}{pos}: qty {self.before.get('quantity')} → {self.after.get('quantity')}"
        if self.kind == "revision":
            return f"{self.child}{where}: rev {self.before.get('revision')} → {self.after.get('revision')}"
        if self.kind == "renumbered":
            q = (f", qty {self.before['quantity']} → {self.after['quantity']}" if "quantity" in self.after else "")
            return (f"{self.child}{where}: find {self.before.get('find_number')} → "
                    f"{self.after.get('find_number')}{q}")
        if self.kind == "moved":
            return f"{self.child}: moved {self.before.get('parent')} → {self.after.get('parent')}"
        if self.kind in {"attribute", "part"}:
            keys = ", ".join(f"{k} {self.before.get(k)!s} → {self.after.get(k)!s}" for k in self.after)
            return f"{self.child}{where}{pos}: {keys}"
        return f"{self.child}{where}{pos}" + (f" × {self.after.get('quantity') or self.before.get('quantity')}"
                                            if self.kind in {"added", "removed"} else "")


@dataclass
class RootDelta:
    root: str
    cost_before: Optional[Decimal]
    cost_after: Optional[Decimal]
    mass_before: Optional[Decimal]
    mass_after: Optional[Decimal]
    parts_before: int
    parts_after: int

    def to_dict(self) -> Dict[str, Any]:
        return {k: (fmt_num(v) if isinstance(v, Decimal) else v) for k, v in asdict(self).items()}


@dataclass
class DiffResult:
    before_source: Optional[str]
    after_source: Optional[str]
    changes: List[Change]
    roots: List[RootDelta]

    @property
    def counts(self) -> Dict[str, int]:
        c = {k: 0 for k in CHANGE_KINDS}
        for ch in self.changes:
            c[ch.kind] += 1
        return c

    @property
    def is_empty(self) -> bool:
        return not self.changes

    def to_dict(self) -> Dict[str, Any]:
        return {"before": self.before_source, "after": self.after_source, "counts": self.counts,
                "changes": [c.to_dict() for c in self.changes], "roots": [r.to_dict() for r in self.roots]}


def _pos_key(u: Usage) -> Tuple[str, str]:
    return (u.parent, f"#{u.find_number}" if u.find_number else f"@{u.child}")


def _line(u: Usage, bom: Bom) -> Dict[str, Any]:
    p = bom.parts.get(u.child)
    return {"parent": u.parent, "child": u.child, "quantity": fmt_num(u.quantity),
            "revision": u.child_revision or (p.revision if p else None), "uom": u.uom,
            "ref_des": " ".join(u.ref_des), "effectivity": str(u.effectivity), "substitutes": " ".join(u.substitutes)}


def diff(before: Bom, after: Bom, *, propagate: bool = True) -> DiffResult:
    b_idx: Dict[Tuple[str, str], List[Usage]] = defaultdict(list)
    a_idx: Dict[Tuple[str, str], List[Usage]] = defaultdict(list)
    for u in before.usages:
        b_idx[_pos_key(u)].append(u)
    for u in after.usages:
        a_idx[_pos_key(u)].append(u)

    changes: List[Change] = []
    removed: List[Usage] = []
    added: List[Usage] = []
    for key in list(dict.fromkeys(list(b_idx) + list(a_idx))):
        bs, as_ = list(b_idx.get(key, [])), list(a_idx.get(key, []))
        # pair same-child first, then whatever is left in order
        pairs: List[Tuple[Usage, Usage]] = []
        for bu in list(bs):
            m = next((au for au in as_ if au.child == bu.child), None)
            if m is not None:
                pairs.append((bu, m))
                bs.remove(bu)
                as_.remove(m)
        while bs and as_:
            pairs.append((bs.pop(0), as_.pop(0)))
        removed.extend(bs)
        added.extend(as_)
        for bu, au in pairs:
            bl, al = _line(bu, before), _line(au, after)
            if bu.child != au.child:
                changes.append(Change("replaced", au.parent, au.child, au.find_number,
                                      {"child": bu.child, "quantity": bl["quantity"], "revision": bl["revision"]},
                                      {"child": au.child, "quantity": al["quantity"], "revision": al["revision"]}))
                continue
            if bu.quantity != au.quantity:
                changes.append(Change("quantity", au.parent, au.child, au.find_number,
                                      {"quantity": bl["quantity"]}, {"quantity": al["quantity"]}))
            if (bl["revision"] or "") != (al["revision"] or ""):
                changes.append(Change("revision", au.parent, au.child, au.find_number,
                                      {"revision": bl["revision"]}, {"revision": al["revision"]}))
            attr_b, attr_a = {}, {}
            for k in ("uom", "ref_des", "effectivity", "substitutes"):
                vb_, va_ = (norm_uom(bl[k]), norm_uom(al[k])) if k == "uom" else (bl[k], al[k])
                if (vb_ or "") != (va_ or ""):
                    attr_b[k], attr_a[k] = bl[k], al[k]
            if attr_a:
                changes.append(Change("attribute", au.parent, au.child, au.find_number, attr_b, attr_a))

    # renumbered: same child removed and re-added under the same parent with a new find number
    for ru in list(removed):
        m = next((au for au in added if au.child == ru.child and au.parent == ru.parent), None)
        if m is not None:
            removed.remove(ru)
            added.remove(m)
            b_val = {"find_number": ru.find_number}
            a_val = {"find_number": m.find_number}
            if ru.quantity != m.quantity:
                b_val["quantity"], a_val["quantity"] = fmt_num(ru.quantity), fmt_num(m.quantity)
            changes.append(Change("renumbered", m.parent, m.child, m.find_number, b_val, a_val))

    # moves: same child removed under one parent and added under another
    for ru in list(removed):
        m = next((au for au in added if au.child == ru.child and au.parent != ru.parent), None)
        if m is not None:
            removed.remove(ru)
            added.remove(m)
            changes.append(Change("moved", m.parent, m.child, m.find_number,
                                  {"parent": ru.parent, "quantity": fmt_num(ru.quantity)},
                                  {"parent": m.parent, "quantity": fmt_num(m.quantity)}))
    for ru in removed:
        changes.append(Change("removed", ru.parent, ru.child, ru.find_number, _line(ru, before), {}))
    for au in added:
        changes.append(Change("added", au.parent, au.child, au.find_number, {}, _line(au, after)))

    # part-level attribute changes
    for pid in sorted(set(before.parts) & set(after.parts)):
        pb, pa = before.parts[pid], after.parts[pid]
        cb, ca = {}, {}
        for k in ("status", "name", "make_buy", "cost", "mass", "uom"):
            vb, va = getattr(pb, k), getattr(pa, k)
            if vb is None or va is None:
                continue  # missing on one side is not a change - the column may just be absent
            if k == "uom" and norm_uom(vb) == norm_uom(va):
                continue  # "EA" and "each" are the same unit
            if (str(vb) if not isinstance(vb, Decimal) else vb) != (str(va) if not isinstance(va, Decimal) else va):
                cb[k], ca[k] = fmt_num(vb) if isinstance(vb, Decimal) else vb, \
                    fmt_num(va) if isinstance(va, Decimal) else va
        if pb.revision and pa.revision and pb.revision != pa.revision and not any(
                c.kind == "revision" and c.child == pid for c in changes):
            cb["revision"], ca["revision"] = pb.revision, pa.revision
        if ca:
            changes.append(Change("part", None, pid, None, cb, ca))

    order = {k: i for i, k in enumerate(CHANGE_KINDS)}
    changes.sort(key=lambda c: (order[c.kind], c.parent or "", c.find_number or "", c.child))

    roots: List[RootDelta] = []
    if propagate:
        for c in changes:
            src = after if c.kind != "removed" else before
            anchor = c.parent or c.child
            if anchor in src.parts:
                paths = src.where_used(anchor)
                c.paths = [list(p) + ([c.child] if c.parent else []) for p in paths][:20]
                c.affected_roots = sorted({p[0] for p in paths})
        for r in sorted(set(before.roots) | set(after.roots)):
            rb = rollup(before, r) if r in before.parts else None
            ra = rollup(after, r) if r in after.parts else None
            roots.append(RootDelta(
                r, rb.cost if rb else None, ra.cost if ra else None, rb.mass if rb else None,
                ra.mass if ra else None, len(before.descendants(r)) if r in before.parts else 0,
                len(after.descendants(r)) if r in after.parts else 0))
    return DiffResult(before.source, after.source, changes, roots)
