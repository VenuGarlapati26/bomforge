"""What-if change impact: "what breaks if I obsolete / replace / re-quantify X?"

The analysis applies the proposed change to a copy of the BOM, then reports
every affected assembly (with paths and extended quantities), the cost/mass
movement of each top assembly, and any *new* validation problems the change
would introduce - before anyone raises the ECR.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional

from ..model import Bom, Usage, fmt_num, to_decimal
from .diff import DiffResult, diff
from .validate import validate

ACTIONS = ("obsolete", "replace", "quantity", "remove", "release")


@dataclass
class ImpactReport:
    part: str
    action: str
    detail: Dict[str, Any]
    where_used: List[List[str]]
    affected_assemblies: List[str]
    extended_qty: Dict[str, str]
    diff: Optional[DiffResult]
    new_issues: List[Dict[str, Any]] = field(default_factory=list)
    resolved_issues: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def risk(self) -> str:
        if any(i["severity"] == "ERROR" for i in self.new_issues):
            return "high"
        n = len(self.affected_assemblies)
        if n > 10 or any(i["severity"] == "WARNING" for i in self.new_issues):
            return "medium"
        return "low"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "part": self.part, "action": self.action, "detail": self.detail, "risk": self.risk,
            "where_used": self.where_used, "affected_assemblies": self.affected_assemblies,
            "extended_qty_per_top_assembly": self.extended_qty,
            "diff": self.diff.to_dict() if self.diff else None,
            "new_issues": self.new_issues, "resolved_issues": self.resolved_issues,
        }


def apply_change(bom: Bom, part: str, action: str, *, replacement: Optional[str] = None,
                 quantity: Any = None, parent: Optional[str] = None) -> Bom:
    """Return a copy of ``bom`` with the change applied."""
    if action not in ACTIONS:
        raise ValueError(f"action must be one of {ACTIONS}")
    bom.part(part)
    new = bom.copy()
    if action == "obsolete":
        new.parts[part].status = "Obsolete"
        for u in new.usages:
            if u.child == part:
                u.child_status = "Obsolete"
        new.present_fields.add("status")
    elif action == "release":
        new.parts[part].status = "Released"
        for u in new.usages:
            if u.child == part:
                u.child_status = "Released"
        new.present_fields.add("status")
    elif action == "replace":
        if not replacement:
            raise ValueError("replace needs a replacement part id")
        new.parts.setdefault(replacement, type(new.parts[part])(replacement))
        for u in new.usages:
            if u.child == part and (parent is None or u.parent == parent):
                u.child = replacement
                u.child_revision = new.parts[replacement].revision
                u.child_status = new.parts[replacement].status
        if not any(u.child == part for u in new.usages) and not new.children(part):
            new.parts.pop(part, None)
    elif action == "quantity":
        q = to_decimal(quantity)
        if q is None:
            raise ValueError("quantity change needs a numeric quantity")
        for u in new.usages:
            if u.child == part and (parent is None or u.parent == parent):
                u.quantity = q
                u.quantity_raw = fmt_num(q)
    elif action == "remove":
        new.usages = [u for u in new.usages if not (u.child == part and (parent is None or u.parent == parent))]
    new._reindex()
    return new


def impact(bom: Bom, part: str, action: str = "obsolete", **kw: Any) -> ImpactReport:
    paths = [list(p) for p in bom.where_used(part)]
    roots = sorted({p[0] for p in paths if p})
    affected = sorted(bom.ancestors(part))
    ext = {r: fmt_num(q) for r, q in bom.extended_quantity(part).items()}
    after = apply_change(bom, part, action, **kw)
    d = diff(bom, after)

    def key(i) -> tuple:
        return (i.rule_id, i.item_id, i.message)

    before_issues = {key(i): i for i in validate(bom).issues}
    after_issues = {key(i): i for i in validate(after).issues}
    new = [after_issues[k].to_dict() for k in after_issues if k not in before_issues]
    gone = [before_issues[k].to_dict() for k in before_issues if k not in after_issues]
    detail = {k: v for k, v in kw.items() if v is not None}
    if action == "replace" and kw.get("replacement") not in bom.parts:
        detail["note"] = (f"{kw.get('replacement')} is not in this BOM, so its status, name and cost are unknown; "
                          "issues about missing data on it are expected.")
    return ImpactReport(part, action, detail, paths, affected or roots, ext, d, new, gone)


__all__ = ["impact", "apply_change", "ImpactReport", "ACTIONS", "Usage", "Decimal"]
