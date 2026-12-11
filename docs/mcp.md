# MCP server

`bomforge mcp` exposes bomforge to any [Model Context Protocol](https://modelcontextprotocol.io) client (Claude Code, Claude Desktop, IDEs).

```bash
pip install "bomforge[mcp]"
claude mcp add bomforge -- bomforge mcp --allow-dir ~/boms
```

`--transport streamable-http --port 8765` serves over HTTP on 127.0.0.1 instead of stdio.

## Tools

All tools are marked read-only and idempotent.

| Tool | Purpose |
|---|---|
| `list_supported_platforms` | Platforms and formats |
| `load_bom(path, name?, platform?)` | Load a file; returns its summary and the session name |
| `list_loaded_boms` | What's loaded |
| `show_structure(name, root?, max_lines?)` | Indented tree with quantities and statuses |
| `get_part(name, part)` | Attributes, parents and children of one part |
| `validate_bom(name, only?, min_severity?)` | Integrity issues |
| `list_validation_rules` | Every rule and what it checks |
| `where_used(name, part)` | All paths to the part and total quantity per top assembly |
| `impact_analysis(name, part, action, replacement?, quantity?, parent?)` | What-if for obsolete / replace / quantity / remove / release |
| `diff_boms(before, after)` | Change report between two loaded BOMs, with Markdown |
| `rollup_bom(name, root?, on_date?, unit?)` | Cost, mass, buy list |
| `transform_to_mbom(name, rules_path? or rules_yaml?, save_as?)` | Build an MBOM and keep it in the session |
| `export_bom(name, format)` | JSON, CSV, indented, SAP, Mermaid or GraphML text |

There is also a prompt, `review_engineering_change(before_path, after_path)`, that walks the assistant through an ECO review.

## Security model

- **Read-only.** No tool writes files, runs commands or contacts a PLM system.
- **Sandboxed.** Only files inside `--allow-dir` directories (default: the working directory) can be read. Paths are resolved first, so `..`, absolute paths and symlinks that point outside are refused with a clear message.
- **Bounded.** Lists are capped at 400 rows and exports at 200 kB, with a `truncated` flag, so one huge BOM can't flood the assistant's context.
- **Local.** HTTP transport binds to 127.0.0.1 by default.
