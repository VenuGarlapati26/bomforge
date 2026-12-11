"""JSON in and out.

Three shapes are read:

* **bomforge native** - ``{"format": "bomforge", "parts": [...], "usages": [...]}``,
  written by :func:`dump_native`; round-trips every field.
* **nested tree** - ``{"id": "A", "children": [{"id": "B", "quantity": 2, ...}]}``
  (keys like ``part_number``/``item_id``/``number`` and ``components`` also work)
* **flat list** - ``[{"item_id": ..., "parent_id": ...}, ...]`` or ``{"lines": [...]}``,
  handled by the tabular loader.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..model import Bom, Effectivity, Part, Usage, fmt_num, to_decimal
from .tabular import parse_date, rows_to_bom, split_list

_ID_KEYS = ("id", "item_id", "part_number", "number", "item", "pn")
_KID_KEYS = ("children", "components", "items", "bom")


def _first(d: Dict[str, Any], keys) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def load_tree(data: Dict[str, Any], source: Optional[str] = None) -> Bom:
    parts: Dict[str, Part] = {}
    usages: List[Usage] = []
    present = {"item_id", "parent_id"}
    counter = [0]

    def walk(node: Dict[str, Any], parent: Optional[str]) -> None:
        pid = str(_first(node, _ID_KEYS) or "")
        p = parts.get(pid) or Part(pid)
        parts[pid] = p
        for attr, keys in (("revision", ("revision", "rev")), ("name", ("name", "description")),
                           ("status", ("status", "state", "release_status")), ("uom", ("uom", "unit")),
                           ("make_buy", ("make_buy",)), ("part_type", ("type", "part_type"))):
            v = _first(node, keys)
            if v is not None and getattr(p, attr) is None:
                setattr(p, attr, str(v))
                present.add(attr)
        for attr in ("cost", "mass"):
            v = to_decimal(node.get(attr))
            if v is not None and getattr(p, attr) is None:
                setattr(p, attr, v)
                present.add(attr)
        counter[0] += 1
        if parent is not None:
            raw_q = node.get("quantity", node.get("qty"))
            if raw_q is not None:
                present.add("quantity")
            fn = _first(node, ("find_number", "find_no", "position"))
            if fn is not None:
                present.add("find_number")
            usages.append(Usage(
                parent=parent, child=pid,
                quantity=to_decimal(raw_q) if raw_q is not None else Decimal(1),
                quantity_raw=None if raw_q is None else str(raw_q),
                find_number=None if fn is None else str(fn),
                ref_des=split_list(node.get("ref_des")), substitutes=split_list(node.get("substitutes")),
                row=counter[0], child_revision=p.revision, child_status=p.status,
            ))
        kids = _first(node, _KID_KEYS) or []
        for k in kids:
            if isinstance(k, dict):
                walk(k, pid)

    walk(data, None)
    root = str(_first(data, _ID_KEYS) or "")
    return Bom(parts.values(), usages, source=source, platform="json-tree", present_fields=present, root_hint=root)


def load_native(data: Dict[str, Any], source: Optional[str] = None) -> Bom:
    parts = []
    for d in data.get("parts", []):
        parts.append(Part(
            id=d["id"], revision=d.get("revision"), name=d.get("name"), status=d.get("status"), uom=d.get("uom"),
            make_buy=d.get("make_buy"), part_type=d.get("part_type"), cost=to_decimal(d.get("cost")),
            mass=to_decimal(d.get("mass")), has_design=d.get("has_design"), attrs=d.get("attrs") or {},
        ))
    usages = []
    for i, d in enumerate(data.get("usages", []), start=1):
        eff = d.get("effectivity") or {}
        usages.append(Usage(
            parent=d["parent"], child=d["child"], quantity=to_decimal(d.get("quantity")),
            quantity_raw=d.get("quantity_raw", None if d.get("quantity") is None else str(d.get("quantity"))),
            find_number=d.get("find_number"), uom=d.get("uom"), ref_des=tuple(d.get("ref_des") or ()),
            effectivity=Effectivity(parse_date(eff.get("date_from")), parse_date(eff.get("date_to")),
                                    eff.get("unit_from"), eff.get("unit_to")),
            substitutes=tuple(d.get("substitutes") or ()), attrs=d.get("attrs") or {}, row=d.get("row", i),
            child_revision=d.get("child_revision"), child_status=d.get("child_status"),
        ))
    return Bom(parts, usages, source=source or data.get("source"), platform=data.get("platform") or "bomforge",
               present_fields=data.get("fields") or (), root_hint=data.get("root"))


def load_json_data(data: Any, source: Optional[str] = None, **kw) -> Bom:
    if isinstance(data, dict) and data.get("format") == "bomforge":
        return load_native(data, source)
    if isinstance(data, dict) and isinstance(data.get("lines"), list):
        data = data["lines"]
    if isinstance(data, list):
        headers: List[str] = []
        for row in data:
            for k in row:
                if k not in headers:
                    headers.append(k)
        return rows_to_bom(data, headers, source=source, **kw)
    if isinstance(data, dict):
        return load_tree(data, source)
    raise ValueError("Unsupported JSON BOM shape")


def load_json(path: Path, **kw) -> Bom:
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    return load_json_data(data, source=str(path), **kw)


def _num(v: Optional[Decimal]) -> Any:
    if v is None:
        return None
    s = fmt_num(v)
    return int(s) if s.lstrip("-").isdigit() else float(s)


def dump_native(bom: Bom) -> Dict[str, Any]:
    def eff(e: Effectivity):
        if e.is_always:
            return None
        return {"date_from": e.date_from.isoformat() if e.date_from else None,
                "date_to": e.date_to.isoformat() if e.date_to else None,
                "unit_from": e.unit_from, "unit_to": e.unit_to}

    def strip(d: Dict[str, Any]) -> Dict[str, Any]:
        return {k: v for k, v in d.items() if v not in (None, (), [], {}, "")}

    return {
        "format": "bomforge",
        "version": 1,
        "source": bom.source,
        "platform": bom.platform,
        "root": bom.roots[0] if bom.roots else None,
        "fields": sorted(bom.present_fields),
        "parts": [strip({
            "id": p.id, "revision": p.revision, "name": p.name, "status": p.status, "uom": p.uom,
            "make_buy": p.make_buy, "part_type": p.part_type, "cost": _num(p.cost), "mass": _num(p.mass),
            "has_design": p.has_design, "attrs": {k: str(v) for k, v in p.attrs.items()},
        }) for p in bom.parts.values()],
        "usages": [strip({
            "parent": u.parent, "child": u.child, "quantity": _num(u.quantity), "quantity_raw": u.quantity_raw,
            "find_number": u.find_number, "uom": u.uom, "ref_des": list(u.ref_des), "effectivity": eff(u.effectivity),
            "substitutes": list(u.substitutes), "attrs": {k: str(v) for k, v in u.attrs.items()},
            "child_revision": u.child_revision, "child_status": u.child_status,
        }) for u in bom.usages],
    }
