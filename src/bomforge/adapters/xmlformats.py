"""XML adapters: Aras Innovator AML and Siemens PLM XML.

Both parsers use only the standard library and are defensive about the many
variants these formats come in. Parsing is done with ``defusedxml`` when it is
installed and with a hardened :mod:`xml.etree` parser otherwise (entity
expansion is rejected), because BOM files often arrive from outside parties.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

from ..model import Bom, Effectivity, Part, Usage, to_decimal
from .tabular import norm_make_buy, parse_date, split_list


def _parse_xml(text: str) -> ET.Element:
    try:  # pragma: no cover - optional dependency
        from defusedxml.ElementTree import fromstring  # type: ignore

        return fromstring(text)
    except ImportError:
        pass
    if re.search(r"<!ENTITY", text, re.IGNORECASE):
        raise ValueError("XML entity declarations are not allowed in BOM files (possible XXE / billion-laughs attack).")
    return ET.fromstring(text)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el: ET.Element, name: str) -> Optional[ET.Element]:
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _text(el: Optional[ET.Element], name: str) -> Optional[str]:
    if el is None:
        return None
    c = _child(el, name)
    if c is None or c.text is None:
        return None
    t = c.text.strip()
    return t or None


# ── Aras AML ────────────────────────────────────────────────────────────────


def load_aml_text(text: str, source: Optional[str] = None) -> Bom:
    """Parse Aras AML: ``<Item type="Part">`` with ``<Relationships>`` of
    ``<Item type="Part BOM">`` whose ``<related_id>`` holds the child part."""
    root = _parse_xml(text)
    parts: Dict[str, Part] = {}
    usages: List[Usage] = []
    counter = [0]
    present = {"item_id"}

    def part_from(el: ET.Element) -> str:
        pid = _text(el, "item_number") or el.get("keyed_name") or el.get("id") or ""
        p = parts.get(pid) or Part(pid)
        parts[pid] = p
        for attr, tag in (("revision", "major_rev"), ("name", "name"), ("status", "state"),
                          ("uom", "unit"), ("part_type", "classification")):
            v = _text(el, tag)
            if v is not None and getattr(p, attr) is None:
                setattr(p, attr, v.lower() if attr == "part_type" else v)
                present.add({"status": "status", "revision": "revision", "name": "name", "uom": "uom"}.get(attr, attr))
        mb = norm_make_buy(_text(el, "make_buy"))
        if mb and p.make_buy is None:
            p.make_buy = mb
            present.add("make_buy")
        cost = to_decimal(_text(el, "cost"))
        if cost is not None and p.cost is None:
            p.cost = cost
            present.add("cost")
        weight = to_decimal(_text(el, "weight"))
        if weight is not None and p.mass is None:
            p.mass = weight
            present.add("mass")
        rels = _child(el, "Relationships")
        if rels is not None:
            for rel in rels:
                if _local(rel.tag) != "Item":
                    continue
                rtype = (rel.get("type") or "").lower()
                if rtype not in {"part bom", "part_bom"}:
                    continue
                related = _child(rel, "related_id")
                child_el = _child(related, "Item") if related is not None else None
                if child_el is None:
                    continue
                cid = part_from(child_el)
                counter[0] += 1
                raw_q = _text(rel, "quantity")
                if raw_q is not None:
                    present.add("quantity")
                fn = _text(rel, "sort_order")
                if fn is not None:
                    present.add("find_number")
                ref = split_list(_text(rel, "reference_designator"))
                subs: Tuple[str, ...] = ()
                rrels = _child(rel, "Relationships")
                if rrels is not None:
                    found = []
                    for s in rrels:
                        if (s.get("type") or "").lower() != "bom substitute":
                            continue
                        rel_id = _child(s, "related_id")
                        sub_item = _child(rel_id, "Item") if rel_id is not None else None
                        sid = _text(sub_item, "item_number") if sub_item is not None else None
                        if sid:
                            found.append(sid)
                    subs = tuple(found)
                usages.append(Usage(
                    parent=pid, child=cid, quantity=to_decimal(raw_q) if raw_q is not None else Decimal(1),
                    quantity_raw=raw_q, find_number=fn, ref_des=ref, substitutes=subs, row=counter[0],
                    child_revision=parts[cid].revision, child_status=parts[cid].status,
                ))
        return pid

    items = [e for e in root.iter() if _local(e.tag) == "Item" and (e.get("type") or "").lower() == "part"]
    # top-level parts are those not nested inside a related_id
    nested = set()
    for e in root.iter():
        if _local(e.tag) == "related_id":
            for c in e:
                nested.add(c)
    tops = [e for e in items if e not in nested]
    roots = [part_from(e) for e in tops]
    present.add("parent_id")
    return Bom(parts.values(), usages, source=source, platform="aras", present_fields=present,
               root_hint=roots[0] if roots else None)


# ── Siemens PLM XML ───────────────────────────────────────────────────────


def load_plmxml_text(text: str, source: Optional[str] = None) -> Bom:
    """Parse the core of Teamcenter PLM XML.

    Supported: ``ProductRevision``/``Product`` (item id, revision, name),
    ``Occurrence`` with ``instancedRef``/``occurrenceRefs``, quantity and
    find number from ``UserData``/``UserValue`` (``Quantity``,
    ``SequenceNumber``/``bl_sequence_no``), and release status from
    ``ReleaseStatus``/``associatedAttachmentRefs`` when present. Unknown
    elements are ignored.
    """
    root = _parse_xml(text)
    by_id: Dict[str, ET.Element] = {}
    for e in root.iter():
        i = e.get("id")
        if i:
            by_id[i] = e

    def deref(ref: Optional[str]) -> Optional[ET.Element]:
        if not ref:
            return None
        return by_id.get(ref.lstrip("#").split("#")[-1])

    def user_values(el: ET.Element) -> Dict[str, str]:
        vals: Dict[str, str] = {}
        for ud in el:
            if _local(ud.tag) != "UserData":
                continue
            for uv in ud:
                if _local(uv.tag) == "UserValue" and uv.get("title"):
                    vals[uv.get("title", "").lower()] = uv.get("value", "")
        return vals

    statuses: Dict[str, str] = {}
    for e in root.iter():
        if _local(e.tag) == "ReleaseStatus":
            statuses[e.get("id", "")] = e.get("name") or ""

    parts: Dict[str, Part] = {}
    rev_to_pid: Dict[str, str] = {}
    present = {"item_id", "parent_id"}
    for e in root.iter():
        if _local(e.tag) != "ProductRevision":
            continue
        master = deref(e.get("masterRef"))
        pid = (master.get("productId") if master is not None else None) or e.get("productId") or e.get("name") or ""
        p = parts.get(pid) or Part(pid)
        parts[pid] = p
        p.revision = p.revision or e.get("revision")
        p.name = p.name or e.get("name") or (master.get("name") if master is not None else None)
        uv = user_values(e)
        st = uv.get("release_status_list") or uv.get("release status")
        for ref in (e.get("releaseStatusRefs") or "").split():
            r = deref(ref)
            if r is not None and r.get("name"):
                st = st or r.get("name")
        if st:
            p.status = p.status or st
            present.add("status")
        if p.revision:
            present.add("revision")
        rev_to_pid[e.get("id", "")] = pid

    occ_part: Dict[str, str] = {}
    occs: List[ET.Element] = []
    for e in root.iter():
        if _local(e.tag) == "Occurrence":
            occs.append(e)
            target = (e.get("instancedRef") or "").lstrip("#")
            inst = by_id.get(target)
            if inst is not None and _local(inst.tag) == "Instance":
                target = (inst.get("partRef") or "").lstrip("#")
            pid = rev_to_pid.get(target)
            if pid is None:
                t = by_id.get(target)
                pid = (t.get("productId") or t.get("name")) if t is not None else target
                if pid and pid not in parts:
                    parts[pid] = Part(pid)
            occ_part[e.get("id", "")] = pid or ""

    usages: List[Usage] = []
    n = 0
    for e in occs:
        parent = occ_part.get(e.get("id", ""))
        for ref in (e.get("occurrenceRefs") or "").split():
            child_occ = by_id.get(ref.lstrip("#"))
            if child_occ is None:
                continue
            child = occ_part.get(child_occ.get("id", ""))
            if not parent or not child:
                continue
            uv = user_values(child_occ)
            raw_q = uv.get("quantity") or uv.get("bl_quantity")
            fn = uv.get("sequencenumber") or uv.get("bl_sequence_no") or uv.get("find no")
            if raw_q:
                present.add("quantity")
            if fn:
                present.add("find_number")
            n += 1
            usages.append(Usage(
                parent=parent, child=child, quantity=to_decimal(raw_q) if raw_q else Decimal(1),
                quantity_raw=raw_q or None, find_number=fn or None, row=n,
                effectivity=Effectivity(parse_date(uv.get("effectivity_start")), parse_date(uv.get("effectivity_end"))),
                child_revision=parts[child].revision, child_status=parts[child].status,
            ))
    roots = [occ_part[o.get("id", "")] for o in occs if not any(
        (o.get("id") or "") in (p.get("occurrenceRefs") or "").replace("#", "").split() for p in occs)]
    return Bom(parts.values(), usages, source=source, platform="teamcenter-plmxml", present_fields=present,
               root_hint=roots[0] if roots else None)


def load_xml(path: Path, **kw) -> Bom:
    text = Path(path).read_text(encoding="utf-8-sig")
    head = text[:2000]
    if "PLMXML" in head:
        return load_plmxml_text(text, source=str(path))
    if "<AML" in head or 'type="Part"' in text[:20000]:
        return load_aml_text(text, source=str(path))
    raise ValueError(f"{path}: unrecognised XML (expected Aras AML or Siemens PLM XML)")
