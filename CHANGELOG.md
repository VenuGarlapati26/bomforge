# Changelog

## 0.1.0 — unreleased

First release.

- Neutral BOM graph model with effectivity, reference designators, substitutes and cycle-safe traversal.
- Adapters: Teamcenter (CSV/XLSX and PLM XML), Windchill, SAP CS11–CS13, 3DEXPERIENCE, Aras (AML and grid),
  Arena, Agile, OpenBOM, Fusion Manage, generic tables, JSON. Plugin entry point `bomforge.adapters`.
- Validation: ebom-validator EBOM rules plus graph rules BF101–BF107.
- Diff with change impact, what-if impact analysis, cost/mass roll-up, EBOM→MBOM rules engine.
- Outputs: text, Markdown, HTML, JSON, SARIF; JSON, CSV, indented CSV, SAP CS01, Mermaid, GraphML.
- CLI, MCP server (13 read-only sandboxed tools), GitHub Action, pre-commit hook.
