"""Entry point for the bomforge GitHub Action (see action.yml).

Kept in Python rather than shell so file names with spaces or shell
metacharacters are handled safely.
"""

from __future__ import annotations

import glob
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def sh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(list(args), capture_output=True, text=True, check=check)


def changed_files(base: str, pattern: str) -> list[str]:
    if not base:
        return [f for f in sh("git", "ls-files").stdout.splitlines() if re.search(pattern, f, re.I)]
    sh("git", "fetch", "--no-tags", "--depth=1", "origin", base, check=False)
    out = sh("git", "diff", "--name-only", "--diff-filter=AMR", f"origin/{base}...HEAD", check=False).stdout
    if not out.strip():
        out = sh("git", "diff", "--name-only", "--diff-filter=AMR", f"origin/{base}", check=False).stdout
    return [f for f in out.splitlines() if re.search(pattern, f, re.I) and Path(f).is_file()]


def main() -> int:
    mode = os.environ.get("MODE", "both")
    base = os.environ.get("BASE_REF", "")
    fail_on = os.environ.get("FAIL_ON", "error")
    platform = os.environ.get("PLATFORM", "auto")
    sarif = os.environ.get("SARIF", "")
    if os.environ.get("FILES", "").strip():
        files = sorted({f for pat in os.environ["FILES"].split() for f in glob.glob(pat, recursive=True)})
    else:
        files = changed_files(base, os.environ.get("PATTERN", r"bom.*\.(csv|xlsx|json|xml)$"))

    report: list[str] = ["# bomforge report", ""]
    code = 0
    if not files:
        report.append("No BOM files to check.")
    if mode in {"validate", "both"} and files:
        r = sh("bomforge", "validate", *files, "--format", "markdown", "--fail-on", fail_on, "--platform", platform,
               check=False)
        report += [r.stdout, r.stderr]
        code = max(code, r.returncode)
        if sarif:
            s = sh("bomforge", "validate", *files, "--format", "sarif", "--fail-on", "never", "--platform", platform,
                   check=False)
            Path(sarif).write_text(s.stdout, encoding="utf-8")
    if mode in {"diff", "both"} and files and base:
        with tempfile.TemporaryDirectory() as tmp:
            for f in files:
                old = sh("git", "show", f"origin/{base}:{f}", check=False)
                if old.returncode != 0:
                    report.append(f"\n`{f}` is new in this pull request.\n")
                    continue
                before = Path(tmp) / Path(f).name
                raw = subprocess.run(["git", "show", f"origin/{base}:{f}"], capture_output=True, check=False).stdout
                before.write_bytes(raw)
                d = sh("bomforge", "diff", str(before), f, "--format", "markdown", "--platform", platform,
                       "--title", f"Changes in {f}", check=False)
                report += [d.stdout.replace(str(before), f"{base}:{f}"), d.stderr]

    text = "\n".join(x for x in report if x)
    out = Path(os.environ.get("RUNNER_TEMP", tempfile.gettempdir())) / "bomforge-report.md"
    out.write_text(text, encoding="utf-8")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"report={out}\n")
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
