"""Command-line interface: ``bomforge <command> ...``."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from . import __version__, reports
from .adapters import dump, load, platforms
from .engines import RulesError, RuleSet, diff, impact, list_rules, rollup, transform, validate
from .engines.impact import ACTIONS
from .engines.validate import Config, Severity
from .model import Bom

EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2


def _colmap(pairs: Optional[List[str]]) -> Optional[Dict[str, List[str]]]:
    if not pairs:
        return None
    out: Dict[str, List[str]] = {}
    for p in pairs:
        if "=" not in p:
            raise SystemExit(f"--map expects field=Header, got {p!r}")
        k, v = p.split("=", 1)
        out.setdefault(k.strip(), []).append(v.strip())
    return out


def _load(args, path: str) -> Bom:
    opts = {}
    cm = _colmap(getattr(args, "map", None))
    if cm:
        opts["columns"] = cm
    if getattr(args, "sheet", None):
        opts["sheet"] = args.sheet
    if getattr(args, "single_level_root", None):
        opts["root"] = args.single_level_root
    return load(path, platform=getattr(args, "platform", "auto") or "auto", **opts)


def _emit(text: str, output: Optional[str]) -> None:
    if output:
        Path(output).write_text(text, encoding="utf-8")
        print(f"wrote {output}", file=sys.stderr)
    else:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")


def _date(s: Optional[str]) -> Optional[date]:
    return date.fromisoformat(s) if s else None


def _config(args) -> Config:
    cfg = Config()
    if getattr(args, "released_states", None):
        cfg.released_states = frozenset(s.strip().lower() for s in args.released_states.split(","))
    if getattr(args, "obsolete_states", None):
        cfg.obsolete_states = frozenset(s.strip().lower() for s in args.obsolete_states.split(","))
    if getattr(args, "disable", None):
        cfg.disabled_rules = {r.strip() for r in args.disable.split(",")}
    return cfg


# ── commands ────────────────────────────────────────────────────────────────


def cmd_platforms(args) -> int:
    rows = platforms()
    w = max(len(r["id"]) for r in rows)
    for r in rows:
        print(f"{r['id']:<{w}}  {r['formats']:<16} {r['title']}")
    return EXIT_OK


def cmd_rules(args) -> int:
    for r in list_rules():
        print(f"{r['id']:8} {r['severity']:8} {r['name']:28} {r['summary']}")
    return EXIT_OK


def cmd_inspect(args) -> int:
    bom = _load(args, args.file)
    if args.format == "json":
        _emit(reports.to_json(bom.summary()), args.output)
        return EXIT_OK
    s = bom.summary()
    head = (f"{s['source']}  [{s['platform']}]\n{s['parts']} parts, {s['usages']} lines, depth {s['max_depth']}, "
            f"roots: {', '.join(s['roots']) or '–'}, cycles: {s['cycles']}\nfields: {', '.join(s['fields'])}\n")
    _emit(head + ("\n" + reports.tree_text(bom, args.root) if args.tree else ""), args.output)
    return EXIT_OK


def cmd_validate(args) -> int:
    worst = EXIT_OK
    outs = []
    for f in args.files:
        bom = _load(args, f)
        rep = validate(bom, _config(args), only=args.only.split(",") if args.only else None)
        fmt = args.format
        if fmt == "json":
            outs.append(reports.validation_json(rep))
        elif fmt == "markdown":
            outs.append(reports.validation_markdown(rep))
        elif fmt == "sarif":
            outs.append(reports.validation_sarif(rep))
        else:
            outs.append(reports.validation_text(rep))
        if args.fail_on != "never" and rep.failed(Severity[args.fail_on.upper()]):
            worst = EXIT_FAIL
    _emit("\n".join(outs), args.output)
    return worst


def cmd_diff(args) -> int:
    a, b = _load(args, args.before), _load(args, args.after)
    d = diff(a, b)
    if args.format == "json":
        text = reports.to_json(d.to_dict())
    elif args.format == "markdown":
        text = reports.diff_markdown(d, args.title)
    elif args.format == "html":
        text = reports.diff_html(d, args.title)
    else:
        text = reports.diff_text(d)
    _emit(text, args.output)
    return EXIT_FAIL if (args.fail_on_change and not d.is_empty) else EXIT_OK


def cmd_impact(args) -> int:
    bom = _load(args, args.file)
    kw = {}
    if args.action == "replace":
        if not args.replacement:
            print("--with is required for --action replace", file=sys.stderr)
            return EXIT_USAGE
        kw["replacement"] = args.replacement
    if args.action == "quantity":
        if args.quantity is None:
            print("--quantity is required for --action quantity", file=sys.stderr)
            return EXIT_USAGE
        kw["quantity"] = args.quantity
    if args.parent:
        kw["parent"] = args.parent
    rep = impact(bom, args.part, args.action, **kw)
    _emit(reports.to_json(rep.to_dict()) if args.format == "json" else reports.impact_markdown(rep), args.output)
    return EXIT_FAIL if (args.fail_on_risk and rep.risk == "high") else EXIT_OK


def cmd_where_used(args) -> int:
    bom = _load(args, args.file)
    paths = bom.where_used(args.part)
    if args.format == "json":
        _emit(reports.to_json({"part": args.part, "paths": [list(p) for p in paths],
                               "extended_qty": {k: str(v) for k, v in bom.extended_quantity(args.part).items()}}),
              args.output)
    else:
        _emit("\n".join(" → ".join(p) for p in paths) or f"{args.part} is not used anywhere", args.output)
    return EXIT_OK


def cmd_rollup(args) -> int:
    bom = _load(args, args.file)
    r = rollup(bom, args.root, on=_date(args.date), unit=args.unit)
    if args.format == "json":
        _emit(reports.to_json(r.to_dict()), args.output)
    else:
        d = r.to_dict()
        cost_note = "" if d["cost_complete"] else \
            f"  (missing for {len(r.missing_cost)}: {', '.join(r.missing_cost[:8])})"
        mass_note = "" if d["mass_complete"] else f"  (missing for {len(r.missing_mass)})"
        lines = [f"Roll-up for {r.root}", f"  cost: {d['cost'] or '–'}{cost_note}",
                 f"  mass: {d['mass'] or '–'}{mass_note}", "  buy list:"]
        lines += [f"    {row['part']:24} {row['quantity']}" for row in d["buy_list"]]
        _emit("\n".join(lines), args.output)
    return EXIT_OK


def cmd_transform(args) -> int:
    ebom = _load(args, args.file)
    try:
        rs = RuleSet.load(args.rules)
    except RulesError as e:
        print(f"rules error: {e}", file=sys.stderr)
        return EXIT_USAGE
    res = transform(ebom, rs, args.root, on=_date(args.date), unit=args.unit)
    if args.to == "summary":
        _emit(reports.to_json(res.to_dict()) + "\n" + reports.tree_text(res.mbom), args.output)
    elif args.to == "sap":
        _emit(dump(res.mbom, "sap", plant=rs.plant or "1000"), args.output)
    else:
        _emit(dump(res.mbom, args.to), args.output)
    return EXIT_OK


def cmd_convert(args) -> int:
    bom = _load(args, args.file)
    kw = {"root": args.root} if args.to in {"indented", "mermaid"} and args.root else {}
    _emit(dump(bom, args.to, **kw), args.output)
    return EXIT_OK


def cmd_mcp(args) -> int:
    from .mcp_server import run

    run(transport=args.transport, host=args.host, port=args.port, allow_dir=args.allow_dir)
    return EXIT_OK


# ── parser ────────────────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bomforge",
                                description="BOM toolkit for every PLM platform: validate, diff, impact, roll-up, "
                                            "EBOM→MBOM, and an MCP server for AI assistants.")
    p.add_argument("--version", action="version", version=f"bomforge {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp: argparse.ArgumentParser, out: bool = True) -> None:
        sp.add_argument("--platform", default="auto", help="Force a column profile (see `bomforge platforms`).")
        sp.add_argument("--map", action="append", metavar="FIELD=HEADER",
                        help="Map a canonical field to your column header; repeatable.")
        sp.add_argument("--sheet", help="Excel sheet name (default: first sheet).")
        sp.add_argument("--single-level-root", metavar="ID",
                        help="Parent for single-level files with no parent or level column.")
        if out:
            sp.add_argument("-o", "--output", help="Write to a file instead of stdout.")

    sp = sub.add_parser("platforms", help="List supported PLM platforms and formats.")
    sp.set_defaults(fn=cmd_platforms)
    sp = sub.add_parser("rules", help="List validation rules.")
    sp.set_defaults(fn=cmd_rules)

    sp = sub.add_parser("inspect", help="Summarise a BOM; --tree prints the structure.")
    sp.add_argument("file")
    sp.add_argument("--tree", action="store_true")
    sp.add_argument("--root")
    sp.add_argument("--format", choices=["text", "json"], default="text")
    common(sp)
    sp.set_defaults(fn=cmd_inspect)

    sp = sub.add_parser("validate", help="Check BOMs for integrity problems.")
    sp.add_argument("files", nargs="+")
    sp.add_argument("--format", choices=["text", "json", "markdown", "sarif"], default="text")
    sp.add_argument("--fail-on", choices=["error", "warning", "info", "never"], default="error")
    sp.add_argument("--only", help="Comma-separated rule ids/names to run.")
    sp.add_argument("--disable", help="Comma-separated rule ids/names to skip.")
    sp.add_argument("--released-states", help="Comma-separated statuses that count as released.")
    sp.add_argument("--obsolete-states", help="Comma-separated statuses that count as obsolete.")
    common(sp)
    sp.set_defaults(fn=cmd_validate)

    sp = sub.add_parser("diff", help="Compare two BOMs and show change impact (ECN report).")
    sp.add_argument("before")
    sp.add_argument("after")
    sp.add_argument("--format", choices=["text", "markdown", "html", "json"], default="text")
    sp.add_argument("--title", default="BOM change report")
    sp.add_argument("--fail-on-change", action="store_true", help="Exit 1 when anything changed.")
    common(sp)
    sp.set_defaults(fn=cmd_diff)

    sp = sub.add_parser("impact", help="What-if analysis for obsoleting, replacing or re-quantifying a part.")
    sp.add_argument("file")
    sp.add_argument("part")
    sp.add_argument("--action", choices=ACTIONS, default="obsolete")
    sp.add_argument("--with", dest="replacement", help="Replacement part for --action replace.")
    sp.add_argument("--quantity", help="New quantity for --action quantity.")
    sp.add_argument("--parent", help="Limit the change to one parent assembly.")
    sp.add_argument("--format", choices=["markdown", "json"], default="markdown")
    sp.add_argument("--fail-on-risk", action="store_true", help="Exit 1 when risk is high.")
    common(sp)
    sp.set_defaults(fn=cmd_impact)

    sp = sub.add_parser("where-used", help="Every path from a top assembly to a part.")
    sp.add_argument("file")
    sp.add_argument("part")
    sp.add_argument("--format", choices=["text", "json"], default="text")
    common(sp)
    sp.set_defaults(fn=cmd_where_used)

    sp = sub.add_parser("rollup", help="Cost and mass roll-up plus a flattened buy list.")
    sp.add_argument("file")
    sp.add_argument("--root")
    sp.add_argument("--date", help="Only usages effective on this date (YYYY-MM-DD).")
    sp.add_argument("--unit", type=int, help="Only usages effective for this unit/serial number.")
    sp.add_argument("--format", choices=["text", "json"], default="text")
    common(sp)
    sp.set_defaults(fn=cmd_rollup)

    sp = sub.add_parser("transform", help="Build an MBOM from an EBOM with a rules file.")
    sp.add_argument("file")
    sp.add_argument("--rules", required=True)
    sp.add_argument("--root")
    sp.add_argument("--date")
    sp.add_argument("--unit", type=int)
    sp.add_argument("--to", choices=["summary", "json", "csv", "indented", "sap", "mermaid", "graphml"],
                    default="summary")
    common(sp)
    sp.set_defaults(fn=cmd_transform)

    sp = sub.add_parser("convert", help="Convert a BOM to another format.")
    sp.add_argument("file")
    sp.add_argument("--to", choices=["json", "csv", "indented", "sap", "mermaid", "graphml"], required=True)
    sp.add_argument("--root")
    common(sp)
    sp.set_defaults(fn=cmd_convert)

    sp = sub.add_parser("mcp", help="Run the MCP server so AI assistants can use bomforge.")
    sp.add_argument("--transport", choices=["stdio", "streamable-http", "sse"], default="stdio")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8765)
    sp.add_argument("--allow-dir", action="append", default=None,
                    help="Directory the server may read BOM files from (repeatable; default: current directory).")
    sp.set_defaults(fn=cmd_mcp)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (FileNotFoundError, ValueError, KeyError) as e:
        msg = e.args[0] if isinstance(e, KeyError) and e.args else e
        print(f"bomforge: error: {msg}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
