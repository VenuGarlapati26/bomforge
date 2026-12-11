# Security Policy

## Supported versions

Only the latest release of `bomforge` receives security fixes.

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Report privately
through GitHub: **Security → Report a vulnerability** on this repository.
Include steps to reproduce and the affected version. You should get a reply
within 7 days.

## Design choices that keep BOM data safe

- **Local only.** bomforge never sends BOM data anywhere. There is no telemetry.
- **MCP server is read-only and sandboxed.** It can only read files inside the
  directories you pass with `--allow-dir` (default: the current directory),
  refuses paths that escape them (including through `..` and symlinks), never
  writes files, and never connects to a PLM server.
- **Hardened XML parsing.** XML files with entity declarations are rejected
  (XXE / "billion laughs"); install `defusedxml` (included in `bomforge[all]`)
  for full protection.
- **Safe YAML.** Rules files are read with `yaml.safe_load`.
- **GitHub Action** passes inputs through environment variables and handles
  file names in Python, so a file name cannot inject shell commands. It
  installs bomforge from the action's own commit, not from a mutable tag.
- **Supply chain.** Releases are published to PyPI with Trusted Publishing
  (OIDC); no API token is stored in the repository.

Do not attach real company BOMs to issues or pull requests; anonymise part
numbers and names.
