# bomforge

**One BOM toolkit for every PLM platform.** Validate a bill of materials, see exactly what an engineering change touches, roll up cost and mass, turn an EBOM into an MBOM, and let AI assistants like Claude do all of it through MCP.

[![CI](https://github.com/VenuGarlapati26/bomforge/actions/workflows/ci.yml/badge.svg)](https://github.com/VenuGarlapati26/bomforge/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)

Every PLM system stores product structure differently: Teamcenter has BOM lines, Windchill has usage links, SAP has items under a header material, Aras has `Part BOM` relationships. bomforge reads all of them into **one neutral graph**, so every engine works on every platform, and adding a platform means writing one small adapter.

```mermaid
flowchart LR
  subgraph Adapters
    TC[Teamcenter CSV / PLM XML]
    WC[Windchill]
    SAP[SAP CS11-CS13]
    DX[3DEXPERIENCE]
    AR[Aras AML]
    MORE[Arena · Agile · OpenBOM · Fusion · JSON]
  end
  TC & WC & SAP & DX & AR & MORE --> G((Neutral BOM graph))
  G --> V[Validate<br/>EBOM + BF rules]
  G --> D[Diff & change impact]
  G --> R[Cost / mass roll-up]
  G --> T[EBOM → MBOM rules engine]
  V & D & R & T --> CLI[CLI] & MCP[MCP server<br/>for Claude] & GHA[GitHub Action] & PY[Python API]
```

## What it does

| | |
|---|---|
| **Validate** | 25 integrity rules: zero quantities, duplicate find numbers, cycles, revision conflicts, in-work parts under released assemblies, obsolete parts, overlapping effectivity, reference-designator count mismatches, duplicate designators, buy parts with children, unit mismatches, bad substitutes, part numbers that differ only by case, empty exports. Built on [ebom-validator](https://github.com/VenuGarlapati26/ebom-validator). |
| **Diff & impact** | Compares two revisions by *position*, so it tells a part swap from an add + remove. Classifies added, removed, replaced, quantity, revision, renumbered, moved and attribute changes, traces each one to the top assemblies it reaches, and shows cost and mass deltas. Outputs an ECN-ready Markdown or HTML report. |
| **What-if** | "What breaks if I obsolete / replace / re-quantify this part?" Applies the change to a copy and reports where-used paths, extended quantities, and the validation errors the change *would introduce*, before anyone raises the ECR. |
| **Roll-up** | Cost and mass roll-up with date or serial effectivity, a flattened buy list, and an explicit list of parts missing data. |
| **EBOM → MBOM** | A YAML rules engine: dissolve phantoms (quantities multiply), drop documents, flag consumables, assign routing operations, renumber, add plant-only items. Every MBOM line keeps a trace back to its EBOM path. Exports an SAP CS01 upload layout. |
| **MCP server** | 13 read-only, sandboxed tools so Claude and other assistants can load, query, validate, diff and transform BOMs. |

## Supported platforms

| Platform | Formats |
|---|---|
| Siemens Teamcenter | Structure Manager / Active Workspace CSV & XLSX (`bl_*` columns or the default `BOM Line` title column), **PLM XML** |
| PTC Windchill | BOM report / product structure export |
| SAP S/4HANA & ECC | CS11 / CS12 / CS13 explosions (dotted levels, decimal commas, `DD.MM.YYYY` validity, leading-zero material numbers), CS01 upload |
| Dassault 3DEXPERIENCE / ENOVIA | EBOM / Engineering Item export |
| Aras Innovator | **AML XML** (Part BOM, BOM Substitute) and grid export |
| Arena · Oracle Agile · OpenBOM · Autodesk Fusion Manage | BOM exports |
| Anything else | Generic CSV/TSV/XLSX with `--map field=Header`, nested JSON trees, flat JSON |

The platform is detected from the column headers. Parent-child, indented (level) and single-level layouts all work. Run `bomforge platforms` for the full list.

### Built for messy real exports

Real PLM exports are rarely clean. bomforge's test suite (`tests/test_real_world.py`) covers the problems engineers actually hit:

- **Numbers from any region**: `2,5`, `1.234,5`, `1 234,5`, `1,234.5`, `1'234.5`, and quantities typed with their unit (`4 EA`). Text such as `TBD` is reported, never guessed.
- **Unit spellings**: `EA`, `each`, `PCS`, `ST` and `Stk` are the same unit, so they don't raise false mismatches or false changes.
- **Part numbers**: SAP leading zeros (`000000000000001234` = `1234`), stray spaces, Excel turning `3003` into `3003.0`, and IDs that differ only by case.
- **Files**: Windows (cp1252) and UTF-8 encodings with or without Excel's byte-order mark, report title rows above the header, and `Total` footer rows.
- **Engineering changes**: renumbered find numbers are reported as *renumbered*, not as an add plus a remove.
- **Scale**: a 60,000-line BOM loads, validates, rolls up and diffs in a few seconds.

## Install

```bash
pip install "bomforge[all]"        # CLI + Excel + MCP server + hardened XML
```

## 60-second tour

```bash
# What's in it?
bomforge inspect examples/teamcenter/rev_a.csv --tree

# Is it correct?
bomforge validate examples/windchill/product_structure.csv
# ✖ ERROR EBOM021 MOT-2207/A.1 is 'INWORK' but its parent DRN-510 is released.
# ✖ ERROR EBOM006 Find no. 30 under DRN-500 is used by SCR-M3-8, STD-M3-20.
# ✖ ERROR EBOM020 STD-M3-20/A.1 has obsolete status 'OBSOLETE'.

# What changed between revisions, and what does it reach?
bomforge diff examples/teamcenter/rev_a.csv examples/teamcenter/rev_b.csv
# 9 change(s): 1 added, 1 removed, 1 replaced, 2 quantity, 1 revision, 1 attribute, 2 part
#   REPLACED  IC-MCU-01 → IC-MCU-02 under TRK-120 (find 20)  [reaches TRK-100]
#   QUANTITY  SCR-M3-8 under TRK-110 (find 30): qty 4 → 6    [reaches TRK-100]
#   ...

# What breaks if I change it?
bomforge impact examples/teamcenter/rev_a.csv RES-10K --action quantity --quantity 5
# Risk: HIGH — new issue BF104: quantity 5 but 4 designators (R1–R4)

# Cost, mass and buy list
bomforge rollup examples/teamcenter/rev_a.csv

# Build the manufacturing BOM and export it for SAP
bomforge transform examples/teamcenter/rev_a.csv --rules examples/mbom_rules.yaml --to sap
```

Reports come as text, Markdown, HTML, JSON or SARIF (`--format`). Structures export as JSON, CSV, indented CSV, SAP upload, Mermaid or GraphML (`bomforge convert --to …`).

## Use it from Claude (MCP)

```bash
claude mcp add bomforge -- bomforge mcp --allow-dir ~/boms
```

Or in Claude Desktop's `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "bomforge": { "command": "bomforge", "args": ["mcp", "--allow-dir", "/Users/you/boms"] }
  }
}
```

Then ask things like *"Load rev_a.csv and rev_b.csv and review the change as an ECO"*, *"Where is SCR-M3-8 used and how many per tracker?"* or *"If we obsolete IC-MCU-01, what breaks?"*. See [docs/mcp.md](docs/mcp.md) for every tool and the security model: read-only, sandboxed to `--allow-dir`, bounded output.

## In CI: check every BOM in a pull request

```yaml
# .github/workflows/bom.yml
on: pull_request
permissions:
  contents: read
jobs:
  bom:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with: { fetch-depth: 0 }
      - uses: VenuGarlapati26/bomforge@v0.1.0
        with:
          mode: both          # validate + diff each changed BOM against the base branch
          fail-on: error
```

The validation results and an ECN-style change report land in the job summary. Add `sarif: bomforge.sarif` and upload it to show issues in GitHub code scanning. A [pre-commit](https://pre-commit.com) hook is included too (`id: bomforge-validate`).

## Python API

```python
import bomforge as bf

a = bf.load("rev_a.csv")                 # any supported platform
b = bf.load("rev_b.csv")

report = bf.validate(b)                   # .errors, .warnings, .issues
change = bf.diff(a, b)                    # .counts, .changes, .roots (cost/mass deltas)
what_if = bf.impact(a, "IC-MCU-01", "replace", replacement="IC-MCU-02")
totals = bf.rollup(a)                     # .cost, .mass, .flat, .missing_cost
mbom = bf.transform(a, bf.RuleSet.load("mbom_rules.yaml")).mbom
print(bf.dump(mbom, "sap", plant="1000"))
```

## Validation rules

| ID | Severity | Rule | What it catches |
|---|---|---|---|
| EBOM001 | Error | `missing-item-id` | Line has no item/part number. |
| EBOM002 | Error | `orphan-line` | Line points to a parent that does not exist in the BOM. |
| EBOM003 | Warning | `multiple-roots` | BOM has more than one top-level item. |
| EBOM004 | Error | `circular-reference` | An assembly contains itself directly or indirectly. |
| EBOM005 | Warning | `duplicate-line` | Same child appears more than once under the same parent. |
| EBOM006 | Error | `duplicate-find-number` | Two different children share a find number under the same parent. |
| EBOM007 | Warning | `revision-conflict` | The same item appears with different revisions. |
| EBOM010 | Error | `invalid-quantity` | Quantity is missing, non-numeric, zero or negative. |
| EBOM011 | Warning | `missing-uom` | Unit of measure is missing or not in the allowed list. |
| EBOM012 | Info | `missing-name` | Line has no name/description. |
| EBOM013 | Error | `missing-design` | Part has no associated CAD/design data. |
| EBOM020 | Error | `obsolete-component` | An obsolete/cancelled part is used in the BOM. |
| EBOM021 | Error | `unreleased-under-released` | A released assembly contains a child that is not released. |
| EBOM022 | Info | `unreleased-component` | Part is not in a released state. |
| EBOM031 | Error | `level-jump` | An indented line skips a level below the preceding line. |
| EBOM032 | Warning | `whitespace-in-part-number` | Part number contains whitespace or non-printable characters. |
| BF101 | Error | `effectivity-overlap` | Two lines for the same position are effective at the same time. |
| BF102 | Warning | `uom-mismatch` | The same part is used with different units of measure. |
| BF103 | Warning | `buy-part-has-children` | A purchased part has its own BOM, so its children would be ordered twice. |
| BF104 | Error | `refdes-count-mismatch` | Number of reference designators differs from the quantity. |
| BF105 | Error | `duplicate-refdes` | A reference designator is used twice in one assembly. |
| BF106 | Warning | `bad-substitute` | A substitute is obsolete or the same as the primary part. |
| BF107 | Info | `missing-cost` | A purchased leaf part has no cost, so cost roll-ups are incomplete. |
| BF108 | Warning | `part-id-case-variant` | Two part numbers differ only by letter case or spacing, so they are probably the same part. |
| BF109 | Error | `empty-bom` | The file has no BOM lines, so nothing was checked. |

`EBOM0xx` rules come from ebom-validator and run unchanged. `BF1xx` rules need the graph model: effectivity, designators, substitutes, make/buy. Disable any rule with `--disable`, and set your own state names with `--released-states` / `--obsolete-states`.

## Documentation

- [Architecture](docs/architecture.md): the neutral model and how engines use it
- [Adding a platform](docs/adapters.md): a profile is ~20 lines; a new file format is one function
- [EBOM → MBOM rules](docs/mbom-rules.md)
- [MCP server](docs/mcp.md)

## Roadmap

- Live API adapters (read-only), starting with Aras (free edition) and OpenBOM, then Teamcenter REST and Windchill OData
- Where-used across many BOM files (a product-line index)
- Alternate BOMs, variant/option rules (150% BOM) and configured explosions
- Change-impact on routings and inventory

Ideas and adapters for other systems are very welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).

## Contributing

Issues labelled [`good first issue`](https://github.com/VenuGarlapati26/bomforge/labels/good%20first%20issue) are a good start. Supporting a new PLM platform is usually one profile in `adapters/tabular.py` plus a sample file and a test.

## License

MIT © Venu Garlapati. bomforge never sends BOM data anywhere; see [SECURITY.md](SECURITY.md).
