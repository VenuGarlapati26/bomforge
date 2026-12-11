"""Load BOMs from any PLM platform and write them back out.

``load()`` picks an adapter from the file type and, for tables, detects the
platform from the column headers. Third-party packages can add adapters via
the ``bomforge.adapters`` entry-point group: each entry point is a callable
``(path, **options) -> Bom`` registered under a file suffix such as ``.ifc``.
"""

from __future__ import annotations

import csv
import io
from importlib import metadata
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union
from xml.sax.saxutils import escape

from ..model import Bom, fmt_num
from .jsonformats import dump_native, load_json, load_json_data
from .tabular import PROFILES, Profile, detect_platform, load_csv, load_csv_text, load_excel, register_profile
from .xmlformats import load_aml_text, load_plmxml_text, load_xml

Loader = Callable[..., Bom]

LOADERS: Dict[str, Loader] = {
    ".csv": load_csv,
    ".tsv": lambda p, **kw: load_csv(p, delimiter="\t", **kw),
    ".txt": load_csv,
    ".xlsx": load_excel,
    ".xlsm": load_excel,
    ".json": load_json,
    ".xml": load_xml,
    ".plmxml": load_xml,
    ".aml": load_xml,
}

_plugins_loaded = False


def _load_plugins() -> None:
    global _plugins_loaded
    if _plugins_loaded:
        return
    _plugins_loaded = True
    try:
        eps = metadata.entry_points(group="bomforge.adapters")
    except Exception:  # pragma: no cover
        return
    for ep in eps:
        suffix = ep.name if ep.name.startswith(".") else f".{ep.name}"
        LOADERS.setdefault(suffix.lower(), ep.load())


def load(path: Union[str, Path], platform: str = "auto", **options: Any) -> Bom:
    """Load a BOM file. ``platform`` forces a column profile for tables."""
    _load_plugins()
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(path)
    suffix = p.suffix.lower()
    loader = LOADERS.get(suffix)
    if loader is None:
        raise ValueError(f"Unsupported file type {suffix!r}. Supported: {', '.join(sorted(LOADERS))}")
    if suffix in {".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".json"}:
        options.setdefault("platform", platform)
    return loader(p, **options)


def platforms() -> List[Dict[str, str]]:
    rows = [{"id": n, "title": pr.title, "formats": "CSV, TSV, XLSX"} for n, pr in PROFILES.items()]
    rows.append({"id": "aras-aml", "title": "Aras Innovator AML (XML)", "formats": "XML/AML"})
    rows.append({"id": "teamcenter-plmxml", "title": "Siemens Teamcenter PLM XML", "formats": "XML/PLMXML"})
    rows.append({"id": "json", "title": "JSON tree, flat list or bomforge native", "formats": "JSON"})
    return rows


# ── writers ────────────────────────────────────────────────────────────────

CSV_COLUMNS = ["parent", "find_number", "child", "revision", "name", "quantity", "uom", "status", "make_buy",
               "ref_des", "substitutes", "effectivity"]


def to_csv(bom: Bom) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    for u in bom.usages:
        p = bom.parts[u.child]
        w.writerow([u.parent, u.find_number or "", u.child, u.child_revision or p.revision or "", p.name or "",
                    fmt_num(u.quantity), u.uom or p.uom or "", u.child_status or p.status or "", p.make_buy or "",
                    " ".join(u.ref_des), " ".join(u.substitutes),
                    "" if u.effectivity.is_always else str(u.effectivity)])
    return buf.getvalue()


def to_indented_csv(bom: Bom, root: Optional[str] = None) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["level", "item_id", "revision", "name", "find_number", "quantity", "extended_qty", "uom", "status"])
    for line in bom.explode(root):
        p = bom.parts[line.part_id]
        u = line.usage
        w.writerow([line.level, line.part_id, p.revision or "", p.name or "", u.find_number if u else "",
                    fmt_num(line.quantity) if u else "", fmt_num(line.extended_qty), p.uom or "",
                    p.status or ""])
    return buf.getvalue()


def to_sap_cs01(bom: Bom, plant: str = "1000", usage: str = "1", alternative: str = "1") -> str:
    """SAP BOM upload layout (one row per item, LSMW/Migration Cockpit friendly)."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["MATNR", "WERKS", "STLAN", "STLAL", "POSNR", "POSTP", "IDNRK", "MENGE", "MEINS", "SORTF",
                "DATUV"])
    for parent in sorted({u.parent for u in bom.usages}):
        items = bom.children(parent)
        for idx, u in enumerate(items, start=1):
            p = bom.parts[u.child]
            category = "N" if (p.part_type or "") in {"document", "text"} else "L"
            posnr = u.find_number if (u.find_number or "").isdigit() else f"{idx * 10:04d}"
            w.writerow([parent, plant, usage, alternative, posnr.zfill(4), category, u.child, fmt_num(u.quantity),
                        u.uom or p.uom or "EA", u.attrs.get("operation", ""),
                        u.effectivity.date_from.strftime("%d.%m.%Y") if u.effectivity.date_from else ""])
    return buf.getvalue()


def to_mermaid(bom: Bom, root: Optional[str] = None, max_nodes: int = 200) -> str:
    def nid(s: str) -> str:
        return "n" + "".join(ch if ch.isalnum() else "_" for ch in s)

    lines = ["graph TD"]
    seen = set()
    count = 0
    for line in bom.explode(root):
        if count >= max_nodes:
            lines.append("  more[\"…truncated\"]")
            break
        p = bom.parts[line.part_id]
        if line.part_id not in seen:
            label = p.label + (f"<br/>{p.name}" if p.name else "")
            lines.append(f'  {nid(line.part_id)}["{label.replace(chr(34), "")}"]')
            seen.add(line.part_id)
            count += 1
        if line.usage is not None:
            q = fmt_num(line.quantity)
            lines.append(f"  {nid(line.usage.parent)} -->|{q}| {nid(line.part_id)}")
    return "\n".join(dict.fromkeys(lines))  # drop duplicate edges, keep order


def to_graphml(bom: Bom) -> str:
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
           '<key id="name" for="node" attr.name="name" attr.type="string"/>',
           '<key id="rev" for="node" attr.name="revision" attr.type="string"/>',
           '<key id="status" for="node" attr.name="status" attr.type="string"/>',
           '<key id="qty" for="edge" attr.name="quantity" attr.type="double"/>',
           '<key id="fn" for="edge" attr.name="find_number" attr.type="string"/>',
           '<graph edgedefault="directed">']
    for p in bom.parts.values():
        out.append(f'<node id="{escape(p.id, {chr(34): "&quot;"})}">'
                   f'<data key="name">{escape(p.name or "")}</data><data key="rev">{escape(p.revision or "")}</data>'
                   f'<data key="status">{escape(p.status or "")}</data></node>')
    for i, u in enumerate(bom.usages):
        out.append(f'<edge id="e{i}" source="{escape(u.parent, {chr(34): "&quot;"})}" '
                   f'target="{escape(u.child, {chr(34): "&quot;"})}"><data key="qty">{fmt_num(u.quantity) or 0}</data>'
                   f'<data key="fn">{escape(u.find_number or "")}</data></edge>')
    out += ["</graph>", "</graphml>"]
    return "\n".join(out)


WRITERS: Dict[str, Callable[..., str]] = {
    "csv": to_csv,
    "indented": to_indented_csv,
    "sap": to_sap_cs01,
    "mermaid": to_mermaid,
    "graphml": to_graphml,
}


def dump(bom: Bom, fmt: str = "json", **kw: Any) -> str:
    if fmt == "json":
        import json

        return json.dumps(dump_native(bom), indent=2)
    try:
        return WRITERS[fmt](bom, **kw)
    except KeyError:
        raise ValueError(f"Unknown output format {fmt!r}. Choose from: json, {', '.join(WRITERS)}") from None


__all__ = [
    "load", "dump", "platforms", "LOADERS", "WRITERS", "PROFILES", "Profile", "register_profile", "detect_platform",
    "load_csv_text", "load_json_data", "load_aml_text", "load_plmxml_text", "dump_native", "load_excel",
]
