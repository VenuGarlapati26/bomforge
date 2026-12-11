# Contributing to bomforge

Thanks for helping! PLM people and Python people are both very welcome.

## Good ways to start

- **Add a platform.** Most are one column profile; see [docs/adapters.md](docs/adapters.md).
- **Add a rule.** A BF rule is one decorated function in `src/bomforge/engines/validate.py`.
  General line-level rules belong in [ebom-validator](https://github.com/VenuGarlapati26/ebom-validator) so both tools get them.
- **Share an anonymised export** from a system we don't support yet (open a "Support another PLM platform" issue).

## Development

```bash
git clone https://github.com/VenuGarlapati26/bomforge && cd bomforge
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
ruff check src tests scripts
```

## Pull requests

- One topic per PR, with tests: a case that triggers the behaviour and one that doesn't.
- Keep `pytest` and `ruff` green; CI runs Python 3.10–3.13 on Linux, Windows and macOS.
- **Never include real company BOM data.** Replace part numbers and names.
- First-time contributors' workflow runs need a maintainer's approval; that's normal.

By contributing you agree your work is released under the MIT license.
