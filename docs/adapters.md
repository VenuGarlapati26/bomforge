# Adding a PLM platform

## Option 1: a column profile (most platforms, ~20 lines)

Most systems export tables. Add a `Profile` in `src/bomforge/adapters/tabular.py`:

```python
register_profile(Profile(
    "odoo", "Odoo MRP (BoM export)",
    _merge(GENERIC, {
        "item_id": ["product/internal reference", "default code"],
        "parent_id": ["bom/product/internal reference"],
        "quantity": ["product quantity"],
        "uom": ["product unit of measure"],
    }),
    signature=("bom/product/internal reference", "product quantity"),  # distinctive headers
    status_map={"draft": "in work", "done": "released"},              # optional
))
```

- `columns` maps each canonical field to the header names that system uses. Matching ignores case, spaces and punctuation.
- `signature` lists headers distinctive enough to auto-detect the platform. The profile with the most signature hits wins.
- `status_map` translates platform states to words the rules understand (`released`, `obsolete`, …).

Canonical fields: `item_id, revision, name, parent_id, find_number, quantity, uom, status, level, make_buy, part_type, cost, mass, ref_des, substitutes, eff_date_from, eff_date_to, eff_unit_from, eff_unit_to, has_design`.

Then add an anonymised sample under `examples/<platform>/` and a line to `PLATFORM_FILES` in `tests/test_adapters.py`. That's the whole PR.

## Option 2: a new file format

Write a function `load_xyz(path, **options) -> Bom` that builds `Part`s and `Usage`s, register its suffix in `LOADERS` in `adapters/__init__.py`, and add tests. Use `_parse_xml()` from `xmlformats.py` for XML so it gets the entity-expansion guard.

## Option 3: a plugin package

Third-party packages can add loaders without changing bomforge, through an entry point:

```toml
[project.entry-points."bomforge.adapters"]
".ifc" = "my_package.loader:load_ifc"
```
