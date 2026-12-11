# Architecture

```
adapters/  ──►  model.Bom  ──►  engines/  ──►  cli · mcp_server · action · Python API
(read/write)    (neutral graph)  (validate, diff, impact, rollup, transform)
```

## The neutral model (`model.py`)

| Class | Meaning |
|---|---|
| `Part` | A node: one item (revision) with id, name, status, unit, make/buy, type, cost, mass and any extra columns in `attrs`. |
| `Usage` | An edge: *parent uses child*, with quantity (and the raw text the export had), find number, unit, reference designators, effectivity (date and/or unit range), substitutes, and a line-level snapshot of the child's revision and status. |
| `Bom` | The graph with parent/child indexes and the traversals every engine needs: `explode()` (extended quantities, effectivity filter, cycle-safe, iterative so 1000+-level structures work), `where_used()`, `ancestors()`, `descendants()`, `find_cycles()`, `extended_quantity()`. |

Why keep revision and status on the usage as well as the part? Real exports can list the same part at two revisions or states. Merging them silently would hide exactly the problems validation should catch, so each line keeps what it saw.

`present_fields` records which columns the export actually had. Rules that need a missing column are skipped, so a file without a status column never produces release-state noise.

## Engines (`engines/`)

| Engine | Notes |
|---|---|
| `validate` | Converts the graph to [ebom-validator](https://github.com/VenuGarlapati26/ebom-validator) lines and runs its EBOM rules unchanged, then the graph-aware BF rules. Lines split by non-overlapping effectivity may share a find number, so EBOM006 is suppressed for them, and BF101 flags them only if they overlap. |
| `diff` | Matches lines by position (parent + find number, or parent + child when there are no find numbers). Pairs inside a position match same-child first, which is what separates *replaced* from *added + removed*. A removed + added pair of the same child under the same parent becomes *renumbered*; under different parents it becomes *moved*. Every change is traced to the roots it reaches, and each root gets a cost/mass delta. |
| `impact` | `apply_change()` edits a copy; `impact()` diffs before/after and compares validation results to list issues the change introduces or resolves. Risk is *high* if it introduces an error. |
| `rollup` | Walks the explosion. Documents are skipped. Missing data is reported, never guessed. |
| `transform` | Rule-driven EBOM→MBOM; see [mbom-rules.md](mbom-rules.md). |

## Interfaces

- **CLI** (`cli.py`): exit code 0 = OK, 1 = threshold reached (`--fail-on`, `--fail-on-change`, `--fail-on-risk`), 2 = usage or input error.
- **MCP server** (`mcp_server.py`): see [mcp.md](mcp.md).
- **GitHub Action** (`action.yml` + `scripts/action_run.py`).
- **Python API**: everything is exported from `bomforge`.
