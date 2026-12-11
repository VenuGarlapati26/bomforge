# EBOM → MBOM rules

`bomforge transform EBOM --rules rules.yaml` builds a manufacturing BOM. See [`examples/mbom_rules.yaml`](../examples/mbom_rules.yaml) for a complete file.

## Top-level keys

| Key | Default | Meaning |
|---|---|---|
| `name` | `MBOM` | Label for reports |
| `plant` | – | Plant code, used by `renumber` and the SAP export |
| `renumber` | `{id}` | MBOM part number template: `{id}`, `{revision}`, `{plant}` |
| `find_number_step` | `10` | Find numbers are reassigned per parent: 10, 20, 30… |
| `default_operation` | – | Routing operation for lines no rule assigns |
| `rules` | `[]` | Ordered `match` → `action` rules |
| `add` | `[]` | Plant-only lines: `{parent: "@root" or id, child, quantity, uom, name, status, operation}` |

Unknown keys are rejected, so typos fail loudly instead of being ignored.

## Matching

`match` keys: `id`, `name`, `status`, `part_type`, `make_buy`, `revision`, `parent` (the EBOM parent id) and `attr.<column>` for any extra column. Values can be exact (case-insensitive), a list (any of), a glob (`RES-*`) or a regex in slashes (`/(?i)screw|bolt/`). All keys in one `match` must hold.

## Actions

| Action | Effect |
|---|---|
| `exclude` | Drop the line and everything under it (drawings, specs, reference parts). |
| `phantom` | Dissolve the part: its children move up to its parent with quantities multiplied. The same part arriving through several phantoms is merged into one line with the summed quantity. |
| `consumable` | Keep, and mark `consumable: true` (bulk issue, backflush). |
| `operation` | Assign the line to a routing operation (`operation: "0020"`), exported as SAP sort string. |
| `set` | Add attributes to the line (`set: {procurement: F}`). `make_buy`, `part_type`, `status`, `name` update the MBOM part itself. |
| `keep` | Match without changing anything (useful to stop later rules reading as unmatched). |

The first `exclude`/`phantom` that matches decides structure. `set`, `operation` and `consumable` from every matching rule accumulate in order.

## Traceability

Every MBOM line has `source_paths` (the EBOM path or paths it came from) and `ebom_find_number`, and every MBOM part keeps `ebom_id`. Run `bomforge transform … --to json` to see them, or `bomforge validate` on the MBOM to check it before it goes to ERP.
