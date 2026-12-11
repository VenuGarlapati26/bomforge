"""Tabular exports (CSV, TSV, Excel) from any PLM platform.

Each platform has a *profile*: canonical field → accepted column headers,
plus a few headers that are distinctive enough to identify the platform.
Headers are compared case-insensitively with punctuation removed, so
``Find No.`` == ``find_no`` == ``FindNo``.

Three structure layouts are understood:

* **parent-child** - every row names its parent (``Parent``, ``Header material``…)
* **indented** - a level column (``0, 1, 2`` or SAP-style ``.1``, ``..2``)
  in pre-order; parents are derived from the levels
* **single-level** - no parent and no level column; every row is a child of
  one root given with ``root=`` or taken from the file name
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from ..model import Bom, Effectivity, Part, Usage, to_decimal

FIELDS = (
    "item_id", "revision", "name", "parent_id", "find_number", "quantity", "uom", "status",
    "level", "make_buy", "part_type", "cost", "mass", "ref_des", "substitutes",
    "eff_date_from", "eff_date_to", "eff_unit_from", "eff_unit_to", "has_design",
)

GENERIC: Dict[str, List[str]] = {
    "item_id": ["item_id", "item", "part_number", "part_no", "part", "number", "pn", "component", "item_number_id"],
    "revision": ["revision", "rev", "version", "rev_level"],
    "name": ["name", "description", "object_name", "part_name", "title"],
    "parent_id": ["parent_id", "parent", "parent_item", "parent_number", "parent_part", "assembly"],
    "find_number": ["find_number", "find_no", "find_num", "line_number", "item_no", "position", "pos", "seq"],
    "quantity": ["quantity", "qty", "amount"],
    "uom": ["uom", "unit", "unit_of_measure", "units"],
    "status": ["status", "release_status", "state", "lifecycle_state", "lifecycle", "lifecycle_phase", "maturity"],
    "level": ["level", "bom_level", "lvl", "indent", "depth"],
    "make_buy": ["make_buy", "make_or_buy", "source", "procurement_type", "sourcing"],
    "part_type": ["part_type", "type", "item_type", "category", "object_type"],
    "cost": ["cost", "unit_cost", "price", "standard_cost", "std_cost"],
    "mass": ["mass", "weight", "unit_mass", "unit_weight"],
    "ref_des": ["ref_des", "reference_designators", "refdes", "designators", "reference_designator"],
    "substitutes": ["substitutes", "alternates", "substitute_parts", "alternate_parts"],
    "eff_date_from": ["effective_from", "eff_from", "start_date", "valid_from", "effectivity_start"],
    "eff_date_to": ["effective_to", "eff_to", "end_date", "valid_to", "effectivity_end"],
    "eff_unit_from": ["unit_from", "serial_from", "eff_unit_from", "from_unit"],
    "eff_unit_to": ["unit_to", "serial_to", "eff_unit_to", "to_unit"],
    "has_design": ["has_design", "has_cad", "cad_attached", "cad"],
}


@dataclass
class Profile:
    name: str
    title: str
    columns: Dict[str, List[str]]
    signature: Tuple[str, ...] = ()  # headers that strongly indicate this platform
    notes: str = ""
    status_map: Dict[str, str] = field(default_factory=dict)  # platform state → canonical
    strip_leading_zeros: bool = False  # SAP shows material 000000000000001234 and 1234 for the same part


def _merge(base: Mapping[str, List[str]], extra: Mapping[str, List[str]]) -> Dict[str, List[str]]:
    out = {k: list(v) for k, v in base.items()}
    for k, v in extra.items():
        out[k] = list(v) + [a for a in out.get(k, []) if a not in v]
    return out


PROFILES: Dict[str, Profile] = {}


def register_profile(profile: Profile) -> Profile:
    PROFILES[profile.name] = profile
    return profile


register_profile(Profile("generic", "Generic CSV / spreadsheet", GENERIC))
register_profile(Profile(
    "teamcenter", "Siemens Teamcenter (Structure Manager / Active Workspace export)",
    _merge(GENERIC, {
        "item_id": ["bl_item_item_id", "item_id", "item id"],
        "revision": ["bl_rev_item_revision_id", "item_revision_id", "revision id"],
        "name": ["bl_rev_object_name", "object_name", "object name"],
        "parent_id": ["parent_item_id", "parent item id", "bl_parent_item_id"],
        "find_number": ["bl_sequence_no", "find no", "sequence no"],
        "quantity": ["bl_quantity", "quantity"],
        "uom": ["bl_uom", "unit of measure"],
        "status": ["bl_rev_release_status_list", "release_status_list", "release status"],
        "level": ["bl_level_starting_0", "level"],
        "ref_des": ["bl_ref_designator", "ref designator"],
        "substitutes": ["bl_substitute_list", "substitutes"],
        "eff_unit_from": ["bl_occ_effectivity_unit_from"],
        "eff_unit_to": ["bl_occ_effectivity_unit_to"],
    }),
    signature=("bl_item_item_id", "bl_rev_item_revision_id", "bl_sequence_no", "bl_quantity", "bl_level_starting_0",
               "bl_rev_release_status_list", "item revision id", "bl_indented_title", "bom line"),
))
register_profile(Profile(
    "windchill", "PTC Windchill (BOM report / Product Structure export)",
    _merge(GENERIC, {
        "item_id": ["number", "part number"],
        "revision": ["version", "revision"],
        "parent_id": ["parent number"],
        "find_number": ["find number", "line number"],
        "uom": ["quantity unit", "unit"],
        "status": ["state", "life cycle state", "lifecycle state"],
        "make_buy": ["source"],
        "part_type": ["assembly mode", "part type"],
        "ref_des": ["reference designator range", "reference designator"],
        "substitutes": ["substitute parts", "alternates"],
    }),
    signature=("life cycle state", "find number", "quantity unit", "assembly mode", "reference designator range",
               "parent number"),
))
register_profile(Profile(
    "sap", "SAP S/4HANA & ECC (CS11/CS12/CS13 explosion, CS01 upload)",
    _merge(GENERIC, {
        "item_id": ["component", "component number", "idnrk", "material"],
        "revision": ["revision level", "revlv"],
        "name": ["object description", "component description", "maktx"],
        "parent_id": ["header material", "parent material", "matnr", "assembly material"],
        "find_number": ["item", "item number", "posnr"],
        "quantity": ["component quantity", "comp qty (bun)", "comp qty", "component qty", "qty (bun)", "menge",
                     "quantity"],
        "uom": ["component unit", "base unit", "meins", "bun", "un"],
        "status": ["material status", "x-plant matl status", "mstae", "status"],
        "level": ["explosion level", "level", "stufe", "lv"],
        "make_buy": ["procurement type", "beskz"],
        "part_type": ["item category", "postp", "ict"],
        "eff_date_from": ["valid from", "datuv"],
        "eff_date_to": ["valid to", "datub"],
        "cost": ["standard price", "stprs"],
    }),
    signature=("idnrk", "posnr", "menge", "meins", "explosion level", "component quantity", "header material",
               "item category", "stufe", "datuv"),
    status_map={"01": "in work", "02": "in work", "z1": "released", "99": "obsolete"},
    strip_leading_zeros=True,
))
register_profile(Profile(
    "3dexperience", "Dassault 3DEXPERIENCE / ENOVIA (EBOM / Engineering Item export)",
    _merge(GENERIC, {
        "item_id": ["part number", "name", "title"],
        "name": ["title", "description"],
        "revision": ["revision", "version"],
        "parent_id": ["parent name", "parent part number", "parent"],
        "status": ["maturity state", "maturity", "current"],
        "quantity": ["quantity", "instance quantity"],
        "ref_des": ["reference designator"],
        "level": ["level", "depth"],
    }),
    signature=("maturity state", "maturity", "instance quantity", "parent name", "engineering item"),
    status_map={"private": "in work", "in_work": "in work", "frozen": "released", "release": "released"},
))
register_profile(Profile(
    "aras", "Aras Innovator (Part BOM grid export; AML XML has its own adapter)",
    _merge(GENERIC, {
        "item_id": ["item_number", "part number", "item number"],
        "name": ["name", "description"],
        "revision": ["major_rev", "revision"],
        "parent_id": ["source_id", "parent item_number", "parent"],
        "find_number": ["sort_order", "find no"],
        "status": ["state", "lifecycle state"],
        "make_buy": ["make_buy"],
        "part_type": ["classification"],
        "ref_des": ["reference_designator"],
    }),
    signature=("item_number", "major_rev", "sort_order", "source_id", "make_buy"),
))
register_profile(Profile(
    "arena", "Arena PLM (BOM export)",
    _merge(GENERIC, {
        "item_id": ["item number", "number"],
        "revision": ["item revision", "revision"],
        "name": ["item name", "description"],
        "parent_id": ["parent item number"],
        "find_number": ["item number on bom", "line", "find number"],
        "status": ["lifecycle phase", "phase"],
        "ref_des": ["ref des", "reference designators"],
        "level": ["level"],
    }),
    signature=("lifecycle phase", "item revision", "ref des", "item name"),
))
register_profile(Profile(
    "agile", "Oracle Agile PLM (BOM tab export)",
    _merge(GENERIC, {
        "item_id": ["item number", "bom.item number"],
        "revision": ["rev", "bom.item rev"],
        "name": ["item description", "bom.item description"],
        "parent_id": ["parent item number", "parent"],
        "find_number": ["find num", "bom.find num"],
        "quantity": ["qty", "bom.qty"],
        "status": ["lifecycle phase", "bom.item lifecycle phase"],
        "ref_des": ["ref des", "bom.ref des"],
        "level": ["level", "bom.level"],
    }),
    signature=("find num", "bom.find num", "bom.qty", "item description", "bom.item number"),
))
register_profile(Profile(
    "openbom", "OpenBOM (CSV/XLSX export)",
    _merge(GENERIC, {
        "item_id": ["part number"],
        "name": ["description"],
        "quantity": ["quantity"],
        "status": ["release status", "status"],
        "cost": ["cost", "total cost"],
        "make_buy": ["type"],
        "parent_id": ["parent part number", "parent"],
        "level": ["level"],
    }),
    signature=("part number", "thumbnail image", "vendor", "catalog"),
))
register_profile(Profile(
    "fusion", "Autodesk Fusion Manage / Vault (BOM export)",
    _merge(GENERIC, {
        "item_id": ["number", "item number", "part number"],
        "name": ["title", "description"],
        "revision": ["revision", "rev"],
        "parent_id": ["parent"],
        "find_number": ["item", "bom item"],
        "status": ["lifecycle", "lifecycle state", "state"],
        "level": ["level"],
    }),
    signature=("bom item", "lifecycle", "title"),
))

_TRUE = {"1", "true", "yes", "y", "x"}
_FALSE = {"0", "false", "no", "n"}


def norm_header(h: str) -> str:
    return "".join(ch for ch in str(h).strip().lower() if ch.isalnum())


def resolve_columns(headers: Sequence[str], columns: Mapping[str, Sequence[str]]) -> Dict[str, str]:
    """canonical field → actual header. Each header is used at most once.

    Fields are resolved in a fixed priority order so that, for example, a
    3DEXPERIENCE ``Name`` column is taken as the item id before ``name``.
    """
    by_norm: Dict[str, str] = {}
    for h in headers:
        by_norm.setdefault(norm_header(h), h)
    used: set = set()
    out: Dict[str, str] = {}
    order = [f for f in FIELDS if f in columns] + [f for f in columns if f not in FIELDS]
    for fld in order:
        for alias in list(columns[fld]) + [fld]:
            h = by_norm.get(norm_header(alias))
            if h is not None and h not in used:
                out[fld] = h
                used.add(h)
                break
    return out


def detect_platform(headers: Sequence[str]) -> str:
    """Pick the profile whose distinctive headers match best; ``generic`` if none."""
    normed = {norm_header(h) for h in headers}
    best, best_score = "generic", 0
    for name, prof in PROFILES.items():
        if name == "generic":
            continue
        score = sum(1 for s in prof.signature if norm_header(s) in normed)
        if score > best_score:
            best, best_score = name, score
    return best


# ── value parsing ──────────────────────────────────────────────────────────


def clean(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    return text or None


def parse_bool(value: Any) -> Optional[bool]:
    t = clean(value)
    if t is None:
        return None
    t = t.lower()
    if t in _TRUE:
        return True
    if t in _FALSE:
        return False
    return None


def parse_level(value: Any) -> Optional[int]:
    """``2`` → 2; SAP ``..2`` / ``.2`` → 2; ``+--`` indentation is not supported."""
    t = clean(value)
    if t is None:
        return None
    t = t.lstrip(".*+- ")
    try:
        return int(float(t))
    except ValueError:
        return None


def parse_date(value: Any) -> Optional[date]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    t = str(value).strip()
    if not t or t in {"9999-12-31", "31.12.9999", "12/31/9999"}:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y", "%Y/%m/%d", "%d-%b-%Y", "%Y%m%d"):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            continue
    return None


def parse_int(value: Any) -> Optional[int]:
    d = to_decimal(clean(value))
    return int(d) if d is not None else None


def split_list(value: Any) -> Tuple[str, ...]:
    t = clean(value)
    if not t:
        return ()
    parts = re.split(r"[;,|\s]+", t)
    out: List[str] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        m = re.fullmatch(r"([A-Za-z]+)(\d+)-\1?(\d+)", p)  # R1-R4 or R1-4
        if m and int(m.group(3)) - int(m.group(2)) < 1000:
            out.extend(f"{m.group(1)}{i}" for i in range(int(m.group(2)), int(m.group(3)) + 1))
        else:
            out.append(p)
    return tuple(out)


def norm_make_buy(value: Any) -> Optional[str]:
    t = clean(value)
    if t is None:
        return None
    lt = t.lower()
    if lt in {"make", "m", "e", "in-house", "inhouse", "manufactured", "fabricated"}:
        return "make"
    if lt in {"buy", "b", "f", "purchased", "purchase", "external", "cots", "vendor"}:
        return "buy"
    return lt


# ── rows → Bom ─────────────────────────────────────────────────────────────


def rows_to_bom(
    rows: Iterable[Mapping[str, Any]],
    headers: Sequence[str],
    *,
    platform: str = "auto",
    columns: Optional[Mapping[str, Sequence[str]]] = None,
    root: Optional[str] = None,
    source: Optional[str] = None,
) -> Bom:
    headers = list(headers)
    rows, headers = _expand_title_column(rows, headers)
    name = detect_platform(headers) if platform == "auto" else platform
    if name not in PROFILES:
        raise ValueError(f"Unknown platform {name!r}. Known: {', '.join(sorted(PROFILES))}")
    prof = PROFILES[name]
    colmap = _merge(prof.columns, columns) if columns else prof.columns
    resolved = resolve_columns(headers, colmap)
    if "item_id" not in resolved:
        raise ValueError(
            f"Could not find a part-number column in {list(headers)}. "
            "Pass columns={'item_id': ['<your header>']} or --map item_id=<header>."
        )

    parts: Dict[str, Part] = {}
    usages: List[Usage] = []
    level_stack: List[Tuple[int, str]] = []
    has_parent_col = "parent_id" in resolved
    has_level_col = "level" in resolved
    root_id = root
    if not has_parent_col and not has_level_col and root_id is None:
        root_id = Path(source).stem if source else "ROOT"

    def get(row: Mapping[str, Any], fld: str) -> Any:
        h = resolved.get(fld)
        return row.get(h) if h is not None else None

    def pid_of(value: Any) -> Optional[str]:
        t = clean(value)
        if t is not None and prof.strip_leading_zeros and t.isdigit():
            t = t.lstrip("0") or "0"
        return t

    for i, row in enumerate(rows, start=2):  # row 1 is the header
        pid = pid_of(get(row, "item_id"))
        if pid is None:
            if not any(clean(v) for v in row.values()):
                continue  # blank line
            if _is_footer(row) or (
                    (has_parent_col or has_level_col)
                    and clean(get(row, "parent_id")) is None and clean(get(row, "level")) is None):
                continue  # report footer ("Total", "End of report") or a note line with no structure
            pid = ""  # keep it so validation reports EBOM001
        status = clean(get(row, "status"))
        if status and prof.status_map:
            status = prof.status_map.get(status.lower(), status)
        rev = clean(get(row, "revision"))
        part = parts.get(pid)
        if part is None:
            part = Part(pid)
            parts[pid] = part
        # merge: first non-empty value wins, so repeated rows don't clobber
        for attr, val in (
            ("revision", rev),
            ("name", clean(get(row, "name"))),
            ("status", status),
            ("uom", clean(get(row, "uom"))),
            ("make_buy", norm_make_buy(get(row, "make_buy"))),
            ("part_type", (clean(get(row, "part_type")) or "").lower() or None),
            ("cost", to_decimal(clean(get(row, "cost")))),
            ("mass", to_decimal(clean(get(row, "mass")))),
            ("has_design", parse_bool(get(row, "has_design"))),
        ):
            if getattr(part, attr) is None and val is not None:
                setattr(part, attr, val)
        extras = {h: row.get(h) for h in headers if h not in resolved.values() and clean(row.get(h)) is not None}
        for k, v in extras.items():
            part.attrs.setdefault(k, v)

        level = parse_level(get(row, "level")) if has_level_col else None
        parent: Optional[str]
        if has_parent_col:
            parent = pid_of(get(row, "parent_id"))
        elif has_level_col and level is not None:
            while level_stack and level_stack[-1][0] >= level:
                level_stack.pop()
            parent = level_stack[-1][1] if level_stack else root_id
            level_stack.append((level, pid))
        else:
            parent = root_id
        if parent is None or parent == pid and not has_parent_col:
            continue  # a root row
        attrs: Dict[str, Any] = {}
        raw_pid = get(row, "item_id")
        if isinstance(raw_pid, str) and raw_pid != pid:
            attrs["_raw_item_id"] = raw_pid
        if level is not None:
            attrs["_level"] = level
        raw_qty = clean(get(row, "quantity"))
        qty = to_decimal(raw_qty) if raw_qty is not None else (Decimal(1) if "quantity" not in resolved else None)
        eff = Effectivity(
            parse_date(get(row, "eff_date_from")), parse_date(get(row, "eff_date_to")),
            parse_int(get(row, "eff_unit_from")), parse_int(get(row, "eff_unit_to")),
        )
        usages.append(Usage(
            parent=parent, child=pid, quantity=qty, quantity_raw=raw_qty,
            find_number=clean(get(row, "find_number")), uom=clean(get(row, "uom")),
            ref_des=split_list(get(row, "ref_des")), effectivity=eff,
            substitutes=split_list(get(row, "substitutes")), row=i, attrs=attrs,
            child_revision=rev, child_status=status,
        ))

    present = {f for f in resolved}
    if has_level_col and not has_parent_col:
        present.add("parent_id")
    bom = Bom(parts.values(), usages, source=source, platform=name, present_fields=present, root_hint=root_id)
    return bom


_FOOTER = re.compile(r"^\s*(grand\s+)?(total|sum|subtotal|end of (report|list|bom)|\*\*\*)\b", re.I)


def _is_footer(row: Mapping[str, Any]) -> bool:
    return any(isinstance(v, str) and _FOOTER.match(v) for v in row.values())


# Teamcenter Structure Manager's default export puts everything in one title column:
#   "TRK-110/A;1-Bracket assembly"  →  item id, revision, sequence, name
_TITLE_HEADERS = {"blindentedtitle", "bomline", "bomlinetitle", "indentedtitle", "bltitle"}
_TITLE_RE = re.compile(r"^\s*(?P<id>[^/;]+?)/(?P<rev>[^;/]+?)(?:;(?P<seq>\d+))?(?:-(?P<name>.*))?\s*$")


def _expand_title_column(rows: Iterable[Mapping[str, Any]], headers: List[str]):
    title = next((h for h in headers if norm_header(h) in _TITLE_HEADERS), None)
    if title is None or any(norm_header(h) in {"blitemitemid", "itemid", "item"} for h in headers):
        return rows, headers
    out = []
    for r in rows:
        r = dict(r)
        m = _TITLE_RE.match(str(r.get(title) or ""))
        if m:
            r["bl_item_item_id"] = m.group("id").strip()
            r.setdefault("bl_rev_item_revision_id", m.group("rev").strip())
            if m.group("name") and not r.get("bl_rev_object_name"):
                r["bl_rev_object_name"] = m.group("name").strip()
        out.append(r)
    extra = [h for h in ("bl_item_item_id", "bl_rev_item_revision_id", "bl_rev_object_name") if h not in headers]
    return out, headers + extra


def _sniff_delimiter(text: str) -> str:
    sample = text[:4096]
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return "\t" if sample.count("\t") > sample.count(",") else ","


_BOM_MARK = chr(0xFEFF)  # byte-order mark Excel puts at the start of UTF-8 CSVs


def load_csv_text(text: str, *, delimiter: Optional[str] = None, **kw) -> Bom:
    if text.startswith(_BOM_MARK):
        text = text[1:]
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter or _sniff_delimiter(text))
    headers = [h for h in (reader.fieldnames or []) if h is not None]
    rows = list(reader)
    return rows_to_bom(rows, headers, **kw)


def load_csv(path: Path, **kw) -> Bom:
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    kw.setdefault("source", str(path))
    return load_csv_text(text, **kw)


def load_excel(path: Path, *, sheet: Optional[str] = None, **kw) -> Bom:
    try:
        from openpyxl import load_workbook
    except ImportError as e:  # pragma: no cover - exercised only without the extra
        raise ImportError("Excel support needs openpyxl: pip install 'bomforge[excel]'") from e
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    it = ws.iter_rows(values_only=True)
    header_row: Optional[Tuple[Any, ...]] = None
    # skip title rows above the real header (common in PLM report exports)
    for _ in range(20):
        r = next(it, None)
        if r is None:
            break
        if sum(1 for c in r if clean(c)) >= 2:
            header_row = r
            break
    if header_row is None:
        raise ValueError(f"No header row found in {path}")
    headers = [str(h).strip() if h is not None else f"col{i}" for i, h in enumerate(header_row)]
    rows = [dict(zip(headers, r)) for r in it]
    wb.close()
    kw.setdefault("source", str(path))
    return rows_to_bom(rows, headers, **kw)
