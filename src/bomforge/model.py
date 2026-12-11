"""Platform-neutral BOM model.

Every PLM system stores a product structure differently: Teamcenter has BOM
lines and occurrences, Windchill has usage links, SAP has BOM items under a
header material, Aras has ``Part BOM`` relationships. bomforge normalises all
of them into one graph:

* :class:`Part` - a node: one item revision with its attributes.
* :class:`Usage` - an edge: "parent uses child", with quantity, find number,
  reference designators, effectivity and substitutes.
* :class:`Bom` - the graph, with fast parent/child indexes and the traversal
  helpers every engine needs (explode, where-used, paths, roots, cycles).

Engines (validate, diff, impact, rollup, transform) only ever see this model,
so adding a PLM platform means writing one adapter and nothing else.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple


def to_decimal(value: Any) -> Optional[Decimal]:
    """Parse a quantity/cost/mass value. Returns ``None`` when not numeric."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip().replace(_NBSP, " ")
    if not text:
        return None
    # drop a trailing unit token: "4 EA", "2.5 kg", "1,5 m"
    m = _NUM_WITH_UNIT.fullmatch(text)
    if m:
        text = m.group(1)
    text = text.replace(" ", "").replace("'", "")  # "1 234,5" / Swiss "1'234.5"
    if "," in text and "." in text:
        # whichever separator comes last is the decimal mark
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")  # "1.234,5"
        else:
            text = text.replace(",", "")  # "1,234.5"
    elif text.count(",") == 1:
        text = text.replace(",", ".")  # decimal comma: "1,5"
    elif text.count(",") > 1:
        text = text.replace(",", "")  # "1,234,567"
    elif text.count(".") > 1:
        text = text.replace(".", "")  # "1.234.567"
    try:
        d = Decimal(text)
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


_NBSP = chr(0xA0)  # no-break space, common in Excel number formats
_MICRO = chr(0xB5)  # the micro sign in units such as "uF" written with mu
_NUM_WITH_UNIT = re.compile(r"([-+]?[\d.,' ]*\d)\s*[A-Za-z%" + _MICRO + r"]{1,6}\.?")

# Unit spellings that mean the same thing. Keys are upper-case.
UOM_SYNONYMS = {
    "EA": "EA", "EACH": "EA", "PC": "EA", "PCS": "EA", "PCE": "EA", "PIECE": "EA", "PIECES": "EA",
    "ST": "EA", "STK": "EA", "STUECK": "EA", "ST" + chr(0xDC) + "CK": "EA", "NOS": "EA", "NO": "EA",
    "UNIT": "EA", "UNITS": "EA", "U": "EA",
    "M": "M", "METER": "M", "METRE": "M", "METERS": "M", "METRES": "M", "MTR": "M",
    "MM": "MM", "MILLIMETER": "MM", "MILLIMETRE": "MM", "CM": "CM",
    "KG": "KG", "KILOGRAM": "KG", "KGS": "KG", "G": "G", "GR": "G", "GRAM": "G", "GRAMS": "G",
    "L": "L", "LTR": "L", "LITER": "L", "LITRE": "L", "ML": "ML",
    "FT": "FT", "FOOT": "FT", "FEET": "FT", "IN": "IN", "INCH": "IN", "LB": "LB", "LBS": "LB",
    "M2": "M2", "SQM": "M2", "M3": "M3", "SET": "SET", "KIT": "SET", "AR": "AR", "AS REQUIRED": "AR",
}


def norm_uom(value: Optional[str]) -> Optional[str]:
    """Canonical unit spelling, so ``each``, ``PC`` and ``EA`` compare equal."""
    if value is None:
        return None
    t = str(value).strip().upper().rstrip(".")
    if not t:
        return None
    return UOM_SYNONYMS.get(t, t)


def fmt_num(value: Optional[Decimal]) -> str:
    if value is None:
        return ""
    v = value.normalize()
    text = format(v, "f")
    return text


@dataclass(frozen=True)
class Effectivity:
    """When a usage applies. Either a date range, a unit/serial range, or both.

    Open ends are ``None``. ``Effectivity()`` means "always".
    """

    date_from: Optional[date] = None
    date_to: Optional[date] = None
    unit_from: Optional[int] = None
    unit_to: Optional[int] = None

    @property
    def is_always(self) -> bool:
        return self == Effectivity()

    def overlaps(self, other: Effectivity) -> bool:
        def rng(lo1, hi1, lo2, hi2) -> bool:
            if hi1 is not None and lo2 is not None and hi1 < lo2:
                return False
            return not (hi2 is not None and lo1 is not None and hi2 < lo1)

        dates = rng(self.date_from, self.date_to, other.date_from, other.date_to)
        units = rng(self.unit_from, self.unit_to, other.unit_from, other.unit_to)
        return dates and units

    def applies(self, on: Optional[date] = None, unit: Optional[int] = None) -> bool:
        if on is not None:
            if self.date_from is not None and on < self.date_from:
                return False
            if self.date_to is not None and on > self.date_to:
                return False
        if unit is not None:
            if self.unit_from is not None and unit < self.unit_from:
                return False
            if self.unit_to is not None and unit > self.unit_to:
                return False
        return True

    def __str__(self) -> str:
        bits = []
        if self.date_from or self.date_to:
            bits.append(f"{self.date_from or '…'}→{self.date_to or '…'}")
        if self.unit_from is not None or self.unit_to is not None:
            bits.append(f"units {self.unit_from if self.unit_from is not None else '…'}–"
                        f"{self.unit_to if self.unit_to is not None else '…'}")
        return ", ".join(bits) or "always"


@dataclass
class Part:
    """One item (revision) in the structure."""

    id: str
    revision: Optional[str] = None
    name: Optional[str] = None
    status: Optional[str] = None
    uom: Optional[str] = None
    make_buy: Optional[str] = None  # "make" | "buy" | None
    part_type: Optional[str] = None  # e.g. assembly, component, phantom, document, consumable
    cost: Optional[Decimal] = None  # unit cost
    mass: Optional[Decimal] = None  # unit mass
    has_design: Optional[bool] = None
    attrs: Dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return f"{self.id}/{self.revision}" if self.revision else self.id

    @property
    def is_document(self) -> bool:
        """Drawings, specs and CAD documents: in the EBOM, never built or bought."""
        return (self.part_type or "").lower() in NON_PHYSICAL_TYPES


NON_PHYSICAL_TYPES = frozenset({"document", "drawing", "cad", "specification", "spec", "reference", "text"})


@dataclass
class Usage:
    """Parent uses ``quantity`` of child (an edge in the product structure)."""

    parent: str
    child: str
    quantity: Optional[Decimal] = Decimal(1)
    quantity_raw: Optional[str] = None  # what the export actually said
    find_number: Optional[str] = None
    uom: Optional[str] = None
    ref_des: Tuple[str, ...] = ()
    effectivity: Effectivity = field(default_factory=Effectivity)
    substitutes: Tuple[str, ...] = ()
    attrs: Dict[str, Any] = field(default_factory=dict)
    row: Optional[int] = None  # 1-based source row/record for messages
    # Line-level snapshot of the child as this line saw it. Exports can list
    # the same part at two revisions or states; keeping them per line lets
    # validation catch that instead of silently merging.
    child_revision: Optional[str] = None
    child_status: Optional[str] = None

    @property
    def key(self) -> Tuple[str, str, str]:
        """Stable identity used by diff: parent, find number (or child), child."""
        return (self.parent, self.find_number or "", self.child)


class Bom:
    """A product structure graph.

    ``parts`` maps part id → :class:`Part`. ``usages`` is the edge list. Root
    parts are those that are never a child. Children that are not in
    ``parts`` are created as bare :class:`Part` objects so the graph is always
    closed.
    """

    def __init__(
        self,
        parts: Iterable[Part] = (),
        usages: Iterable[Usage] = (),
        *,
        source: Optional[str] = None,
        platform: Optional[str] = None,
        present_fields: Iterable[str] = (),
        root_hint: Optional[str] = None,
    ) -> None:
        self.parts: Dict[str, Part] = {}
        for p in parts:
            self.parts[p.id] = p
        self.usages: List[Usage] = list(usages)
        self.source = source
        self.platform = platform
        self.present_fields: Set[str] = set(present_fields)
        self.root_hint = root_hint
        for u in self.usages:
            self.parts.setdefault(u.parent, Part(u.parent))
            self.parts.setdefault(u.child, Part(u.child))
        self._reindex()

    # ── indexes ────────────────────────────────────────────────────────────────
    def _reindex(self) -> None:
        self._children: Dict[str, List[Usage]] = defaultdict(list)
        self._parents: Dict[str, List[Usage]] = defaultdict(list)
        for u in self.usages:
            self._children[u.parent].append(u)
            self._parents[u.child].append(u)

    def add_usage(self, usage: Usage) -> None:
        self.usages.append(usage)
        self.parts.setdefault(usage.parent, Part(usage.parent))
        self.parts.setdefault(usage.child, Part(usage.child))
        self._children[usage.parent].append(usage)
        self._parents[usage.child].append(usage)

    def copy(self) -> Bom:
        return Bom(
            [replace(p, attrs=dict(p.attrs)) for p in self.parts.values()],
            [replace(u, attrs=dict(u.attrs)) for u in self.usages],
            source=self.source,
            platform=self.platform,
            present_fields=self.present_fields,
            root_hint=self.root_hint,
        )

    # ── basic queries ──────────────────────────────────────────────────────────
    def __len__(self) -> int:
        return len(self.usages)

    def __contains__(self, part_id: str) -> bool:
        return part_id in self.parts

    def part(self, part_id: str) -> Part:
        try:
            return self.parts[part_id]
        except KeyError:
            raise KeyError(f"Part {part_id!r} is not in this BOM") from None

    def children(self, part_id: str) -> List[Usage]:
        return list(self._children.get(part_id, ()))

    def parents(self, part_id: str) -> List[Usage]:
        return list(self._parents.get(part_id, ()))

    def has_field(self, name: str) -> bool:
        return name in self.present_fields

    @property
    def roots(self) -> List[str]:
        """Top-level assemblies (never used as a child), in source order."""
        seen: List[str] = []
        for pid in self.parts:
            if not self._parents.get(pid) and (self._children.get(pid) or len(self.parts) == 1):
                seen.append(pid)
        if self.root_hint and self.root_hint in self.parts and self.root_hint not in seen:
            seen.insert(0, self.root_hint)
        return seen

    @property
    def leaves(self) -> List[str]:
        return [pid for pid in self.parts if not self._children.get(pid)]

    # ── graph algorithms ─────────────────────────────────────────────────────
    def find_cycles(self) -> List[List[str]]:
        """Return each distinct cycle once as a list of part ids (first == last)."""
        WHITE, GREY, BLACK = 0, 1, 2
        color: Dict[str, int] = defaultdict(int)
        stack: List[str] = []
        cycles: List[List[str]] = []
        seen_keys: Set[frozenset] = set()

        def visit(start: str) -> None:
            # iterative DFS to survive very deep structures
            work: List[Tuple[str, Iterator[Usage]]] = [(start, iter(self._children.get(start, ())))]
            color[start] = GREY
            stack.append(start)
            while work:
                node, it = work[-1]
                nxt = next(it, None)
                if nxt is None:
                    work.pop()
                    stack.pop()
                    color[node] = BLACK
                    continue
                c = nxt.child
                if color[c] == GREY:
                    cyc = stack[stack.index(c):] + [c]
                    k = frozenset(cyc)
                    if k not in seen_keys:
                        seen_keys.add(k)
                        cycles.append(cyc)
                elif color[c] == WHITE:
                    color[c] = GREY
                    stack.append(c)
                    work.append((c, iter(self._children.get(c, ()))))

        for pid in list(self.parts):
            if color[pid] == WHITE:
                visit(pid)
        return cycles

    def explode(
        self,
        root: Optional[str] = None,
        *,
        max_depth: Optional[int] = None,
        on: Optional[date] = None,
        unit: Optional[int] = None,
    ) -> List[ExplodedLine]:
        """Multi-level explosion with extended (rolled-up) quantities.

        Cycles are cut (the repeated node is reported but not expanded again).
        ``on``/``unit`` filter usages by effectivity.
        """
        roots = [root] if root else self.roots
        for r in roots:
            self.part(r)
        return _explode_ordered(self, roots, max_depth, on, unit)

    def where_used(self, part_id: str) -> List[Tuple[str, ...]]:
        """Every path from a root down to ``part_id`` (root first)."""
        self.part(part_id)
        paths: List[Tuple[str, ...]] = []

        def up(node: str, trail: Tuple[str, ...]) -> None:
            parents = self._parents.get(node, ())
            if not parents:
                paths.append(tuple(reversed(trail)))
                return
            for u in parents:
                if u.parent in trail:
                    continue  # cycle guard
                up(u.parent, trail + (u.parent,))

        up(part_id, (part_id,))
        paths.sort()
        return paths

    def ancestors(self, part_id: str) -> Set[str]:
        out: Set[str] = set()
        todo = [part_id]
        while todo:
            n = todo.pop()
            for u in self._parents.get(n, ()):
                if u.parent not in out:
                    out.add(u.parent)
                    todo.append(u.parent)
        return out

    def descendants(self, part_id: str) -> Set[str]:
        out: Set[str] = set()
        todo = [part_id]
        while todo:
            n = todo.pop()
            for u in self._children.get(n, ()):
                if u.child not in out:
                    out.add(u.child)
                    todo.append(u.child)
        return out

    def extended_quantity(self, part_id: str, root: Optional[str] = None) -> Dict[str, Decimal]:
        """Total quantity of ``part_id`` needed per root assembly."""
        res: Dict[str, Decimal] = {}
        for r in [root] if root else self.roots:
            total = Decimal(0)
            for line in self.explode(r):
                if line.part_id == part_id and line.level > 0:
                    total += line.extended_qty
            if total:
                res[r] = total
        return res

    def summary(self) -> Dict[str, Any]:
        depth = max((line.level for line in self.explode()), default=0) if self.parts else 0
        return {
            "source": self.source,
            "platform": self.platform,
            "parts": len(self.parts),
            "usages": len(self.usages),
            "roots": self.roots,
            "leaves": len(self.leaves),
            "max_depth": depth,
            "cycles": len(self.find_cycles()),
            "fields": sorted(self.present_fields),
        }


@dataclass
class ExplodedLine:
    part_id: str
    level: int
    path: Tuple[str, ...]
    usage: Optional[Usage]
    quantity: Decimal
    extended_qty: Decimal
    cycle: bool = False


def _find_sort_key(u: Usage):
    fn = u.find_number or ""
    num = to_decimal(fn)
    return (0, num, u.child) if num is not None else (1, Decimal(0), fn + u.child)


def _explode_ordered(bom: Bom, roots: Sequence[str], max_depth, on, unit) -> List[ExplodedLine]:
    out: List[ExplodedLine] = []
    for r in roots:
        out.append(ExplodedLine(r, 0, (r,), None, Decimal(1), Decimal(1)))

        def kids_of(node: str):
            ks = [u for u in bom._children.get(node, ()) if u.effectivity.applies(on, unit)]
            ks.sort(key=_find_sort_key)
            return ks

        frames: List[Tuple[Iterator[Usage], int, Tuple[str, ...], Decimal]] = [(iter(kids_of(r)), 0, (r,), Decimal(1))]
        while frames:
            it, depth, path, ext = frames[-1]
            u = next(it, None)
            if u is None:
                frames.pop()
                continue
            if max_depth is not None and depth + 1 > max_depth:
                continue
            qty = u.quantity if u.quantity is not None else Decimal(0)
            child_ext = ext * qty
            cyc = u.child in path
            out.append(ExplodedLine(u.child, depth + 1, path + (u.child,), u, qty, child_ext, cycle=cyc))
            if not cyc:
                frames.append((iter(kids_of(u.child)), depth + 1, path + (u.child,), child_ext))
    return out
