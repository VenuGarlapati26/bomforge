"""MCP server: lets Claude and other AI assistants work with BOMs.

Run it with ``bomforge mcp`` (stdio) and register it in your MCP client, e.g.
Claude Code::

    claude mcp add bomforge -- bomforge mcp --allow-dir /path/to/boms

Security model
--------------
* **Read-only.** No tool writes files or talks to a PLM server; results are
  returned to the assistant, which decides what to show.
* **Sandboxed paths.** Tools can only read files inside ``--allow-dir``
  directories (default: the current directory). ``..``, symlinks and absolute
  paths that escape them are refused.
* **Bounded output.** Large structures are truncated so a huge BOM cannot
  flood the assistant's context.
"""

from __future__ import annotations

import functools
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__, reports
from .adapters import dump, load, platforms
from .engines import RuleSet, diff, impact, list_rules, rollup, transform, validate
from .engines.impact import ACTIONS
from .model import Bom

MAX_ROWS = 400
MAX_BOMS = 32

INSTRUCTIONS = """bomforge works with bills of materials exported from any PLM system
(Teamcenter, Windchill, SAP, 3DEXPERIENCE, Aras, Arena, Agile, OpenBOM, Fusion, PLM XML, JSON).
Start with load_bom(path) to open a file; it returns a short name to use in other tools.
Use validate_bom for integrity problems, where_used / impact_analysis before proposing a change,
diff_boms to review an engineering change between two revisions, rollup for cost and mass, and
transform_to_mbom to build a manufacturing BOM from a rules file. Never invent part numbers:
only cite parts that appear in tool results."""


class Workspace:
    """Loaded BOMs for this server process plus the path sandbox."""

    def __init__(self, allow_dirs: Optional[List[str]] = None) -> None:
        dirs = allow_dirs or [os.getcwd()]
        self.allowed = [Path(d).expanduser().resolve() for d in dirs]
        self.boms: Dict[str, Bom] = {}

    def resolve(self, path: str) -> Path:
        p = Path(path).expanduser()
        if not p.is_absolute():
            p = self.allowed[0] / p
        real = p.resolve()
        if not any(real == d or d in real.parents for d in self.allowed):
            raise PermissionError(
                f"{path} is outside the allowed directories ({', '.join(map(str, self.allowed))}). "
                "Restart the server with --allow-dir to permit it."
            )
        if not real.is_file():
            raise FileNotFoundError(f"{path} does not exist")
        return real

    def add(self, bom: Bom, name: Optional[str]) -> str:
        key = name or Path(bom.source or "bom").stem
        base, n = key, 2
        while key in self.boms and name is None:
            key = f"{base}-{n}"
            n += 1
        if len(self.boms) >= MAX_BOMS and key not in self.boms:
            self.boms.pop(next(iter(self.boms)))
        self.boms[key] = bom
        return key

    def get(self, name: str) -> Bom:
        try:
            return self.boms[name]
        except KeyError:
            raise KeyError(f"No BOM named {name!r}. Loaded: {', '.join(self.boms) or 'none'}. Use load_bom first.") \
                from None


def _truncate(items: List[Any], limit: int = MAX_ROWS) -> Dict[str, Any]:
    return {"items": items[:limit], "total": len(items), "truncated": len(items) > limit}


def build_server(allow_dirs: Optional[List[str]] = None):
    try:
        from mcp.server.mcpserver import MCPServer as Server  # mcp >= 2
    except ImportError:  # pragma: no cover - mcp 1.x
        try:
            from mcp.server.fastmcp import FastMCP as Server  # type: ignore
        except ImportError as e:
            raise ImportError("The MCP server needs the 'mcp' package: pip install 'bomforge[mcp]'") from e
    try:
        from mcp.types import ToolAnnotations

        ro = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
    except Exception:  # pragma: no cover
        ro = None

    ws = Workspace(allow_dirs)
    server = Server("bomforge", instructions=INSTRUCTIONS) if "instructions" in Server.__init__.__code__.co_varnames \
        else Server("bomforge")

    try:
        from mcp.server.mcpserver.exceptions import ToolError  # mcp >= 2
    except ImportError:  # pragma: no cover
        try:
            from mcp.server.fastmcp.exceptions import ToolError  # type: ignore
        except ImportError:
            ToolError = RuntimeError  # type: ignore

    def tool(fn):
        @functools.wraps(fn)
        def wrapped(*a, **kw):
            try:
                return fn(*a, **kw)
            except (ValueError, KeyError, PermissionError, FileNotFoundError, ImportError) as e:
                msg = e.args[0] if isinstance(e, KeyError) and e.args else str(e)
                raise ToolError(str(msg)) from None

        return server.tool(annotations=ro)(wrapped) if ro is not None else server.tool()(wrapped)

    @tool
    def list_supported_platforms() -> List[Dict[str, str]]:
        """List the PLM platforms and file formats bomforge can read."""
        return platforms()

    @tool
    def load_bom(path: str, name: Optional[str] = None, platform: str = "auto") -> Dict[str, Any]:
        """Load a BOM file (CSV/TSV/XLSX/JSON/XML) and return its summary and the name to use in other tools.

        path: file path inside an allowed directory. platform: 'auto' or a profile id from
        list_supported_platforms (e.g. teamcenter, windchill, sap, 3dexperience, aras).
        """
        bom = load(ws.resolve(path), platform=platform)
        key = ws.add(bom, name)
        return {"name": key, **bom.summary()}

    @tool
    def list_loaded_boms() -> List[Dict[str, Any]]:
        """List BOMs loaded in this session."""
        return [{"name": k, "source": b.source, "platform": b.platform, "parts": len(b.parts),
                 "roots": b.roots} for k, b in ws.boms.items()]

    @tool
    def show_structure(name: str, root: Optional[str] = None, max_lines: int = 200) -> str:
        """Indented multi-level tree with quantities and statuses."""
        return reports.tree_text(ws.get(name), root, max_lines=min(max_lines, MAX_ROWS))

    @tool
    def get_part(name: str, part: str) -> Dict[str, Any]:
        """All attributes of one part plus its parents and children."""
        bom = ws.get(name)
        p = bom.part(part)
        return {
            "id": p.id, "revision": p.revision, "name": p.name, "status": p.status, "uom": p.uom,
            "make_buy": p.make_buy, "type": p.part_type, "cost": None if p.cost is None else str(p.cost),
            "mass": None if p.mass is None else str(p.mass), "attributes": {k: str(v) for k, v in p.attrs.items()},
            "used_in": [{"parent": u.parent, "find_number": u.find_number, "quantity": u.quantity_raw}
                        for u in bom.parents(part)],
            "children": [{"child": u.child, "find_number": u.find_number, "quantity": u.quantity_raw}
                         for u in bom.children(part)],
        }

    @tool
    def validate_bom(name: str, only: Optional[List[str]] = None, min_severity: str = "INFO") -> Dict[str, Any]:
        """Run all integrity rules (EBOM0xx from ebom-validator, BF1xx graph rules). Returns issues by severity."""
        rep = validate(ws.get(name), only=only)
        rank = {"INFO": 0, "WARNING": 1, "ERROR": 2}[min_severity.upper()]
        issues = [i.to_dict() for i in rep.issues if i.severity.rank >= rank]
        return {"errors": rep.errors, "warnings": rep.warnings, "info": rep.infos, "issues": _truncate(issues)}

    @tool
    def list_validation_rules() -> List[Dict[str, str]]:
        """Every validation rule with id, severity and what it checks."""
        return list_rules()

    @tool
    def where_used(name: str, part: str) -> Dict[str, Any]:
        """Every path from a top assembly down to the part, and total quantity per top assembly."""
        bom = ws.get(name)
        return {"part": part, "paths": _truncate([list(p) for p in bom.where_used(part)]),
                "extended_quantity": {k: str(v) for k, v in bom.extended_quantity(part).items()}}

    @tool
    def impact_analysis(name: str, part: str, action: str = "obsolete", replacement: Optional[str] = None,
                        quantity: Optional[str] = None, parent: Optional[str] = None) -> Dict[str, Any]:
        """What-if analysis before an ECR. action: obsolete | replace | quantity | remove | release.

        Applies the change to a copy and reports affected assemblies, cost/mass movement, and validation
        problems the change would introduce or resolve. Nothing is modified.
        """
        if action not in ACTIONS:
            raise ValueError(f"action must be one of {ACTIONS}")
        kw = {k: v for k, v in {"replacement": replacement, "quantity": quantity, "parent": parent}.items() if v}
        rep = impact(ws.get(name), part, action, **kw)
        d = rep.to_dict()
        d["where_used"] = _truncate(d["where_used"])
        d["markdown"] = reports.impact_markdown(rep)
        return d

    @tool
    def diff_boms(before: str, after: str) -> Dict[str, Any]:
        """Compare two loaded BOMs (e.g. rev A vs rev B): added, removed, replaced, quantity, revision, moved and
        attribute changes, each traced to the top assemblies it reaches, plus cost/mass deltas."""
        d = diff(ws.get(before), ws.get(after))
        out = d.to_dict()
        out["changes"] = _truncate(out["changes"])
        out["markdown"] = reports.diff_markdown(d)
        return out

    @tool
    def rollup_bom(name: str, root: Optional[str] = None, on_date: Optional[str] = None,
                   unit: Optional[int] = None) -> Dict[str, Any]:
        """Cost and mass roll-up and a flattened buy list, optionally for a date or unit effectivity."""
        from datetime import date as _d

        r = rollup(ws.get(name), root, on=_d.fromisoformat(on_date) if on_date else None, unit=unit)
        d = r.to_dict()
        d["buy_list"] = _truncate(d["buy_list"])
        return d

    @tool
    def transform_to_mbom(name: str, rules_path: Optional[str] = None, rules_yaml: Optional[str] = None,
                          save_as: Optional[str] = None) -> Dict[str, Any]:
        """Build a manufacturing BOM from a loaded EBOM using a rules file (path) or inline YAML rules.
        The MBOM is kept in the session under save_as (default '<name>-mbom') for further tools."""
        if rules_path:
            rs = RuleSet.load(ws.resolve(rules_path))
        elif rules_yaml:
            import yaml

            rs = RuleSet.from_dict(yaml.safe_load(rules_yaml))
        else:
            raise ValueError("Give rules_path or rules_yaml")
        res = transform(ws.get(name), rs)
        key = ws.add(res.mbom, save_as or f"{name}-mbom")
        return {"saved_as": key, **res.to_dict(), "tree": reports.tree_text(res.mbom, max_lines=200)}

    @tool
    def export_bom(name: str, format: str = "csv") -> str:
        """Return a loaded BOM as text: json, csv, indented, sap (CS01 upload layout), mermaid or graphml."""
        text = dump(ws.get(name), format)
        return text if len(text) < 200_000 else text[:200_000] + "\n… truncated"

    try:
        @server.prompt()
        def review_engineering_change(before_path: str, after_path: str) -> str:
            """Prompt: review an ECO between two BOM revisions."""
            return (f"Load {before_path} and {after_path} with load_bom, run diff_boms, then validate_bom on the "
                    "new revision. Write a concise ECO review: what changed, which top assemblies are affected, "
                    "cost and mass impact, any new validation errors, and a go / no-go recommendation with reasons.")
    except Exception:  # pragma: no cover - prompts are optional
        pass

    server._bomforge_workspace = ws  # for tests
    return server


def run(transport: str = "stdio", host: str = "127.0.0.1", port: int = 8765,
        allow_dir: Optional[List[str]] = None) -> None:
    server = build_server(allow_dir)
    if transport == "stdio":
        server.run("stdio")
    else:
        server.run(transport, host=host, port=port)


__all__ = ["build_server", "run", "Workspace", "__version__"]
