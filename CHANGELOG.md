# Changelog

## 0.1.0 — unreleased

First release.

- Neutral BOM graph model with effectivity, reference designators, substitutes and cycle-safe traversal.
- Adapters: Teamcenter (CSV/XLSX and PLM XML), Windchill, SAP CS11–CS13, 3DEXPERIENCE, Aras (AML and grid),
  Arena, Agile, OpenBOM, Fusion Manage, generic tables, JSON. Plugin entry point `bomforge.adapters`.
- Validation: ebom-validator EBOM rules plus graph rules BF101–BF109.
- Diff with change impact, what-if impact analysis, cost/mass roll-up, EBOM→MBOM rules engine.
- Outputs: text, Markdown, HTML, JSON, SARIF; JSON, CSV, indented CSV, SAP CS01, Mermaid, GraphML.
- CLI, MCP server (13 read-only sandboxed tools), GitHub Action, pre-commit hook.
- Real-world export handling, each covered by `tests/test_real_world.py`: regional number formats
  (`1.234,5`, `1 234,5`, `4 EA`), unit synonyms (`EA` = `each` = `PCS`), SAP leading-zero material numbers,
  Teamcenter `BOM Line` title column, report footer rows, renumbered find numbers in diffs, case-variant part
  numbers (BF108) and empty exports (BF109).
