import asyncio
import json

import pytest

from bomforge.cli import main


def run(capsys, *args):
    code = main(list(args))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_validate_exit_codes(capsys, ex):
    assert run(capsys, "validate", str(ex / "teamcenter/rev_a.csv"))[0] == 0
    assert run(capsys, "validate", str(ex / "windchill/product_structure.csv"))[0] == 1
    assert run(capsys, "validate", str(ex / "windchill/product_structure.csv"), "--fail-on", "never")[0] == 0


def test_validate_sarif(capsys, ex):
    code, out, _ = run(capsys, "validate", str(ex / "arena/bom.csv"), "--format", "sarif")
    assert json.loads(out)["runs"][0]["results"]


def test_diff_formats(capsys, ex):
    a, b = str(ex / "teamcenter/rev_a.csv"), str(ex / "teamcenter/rev_b.csv")
    assert "replaced" in run(capsys, "diff", a, b)[1].lower()
    assert "## BOM change report" in run(capsys, "diff", a, b, "--format", "markdown")[1]
    assert "<table>" in run(capsys, "diff", a, b, "--format", "html")[1]
    assert json.loads(run(capsys, "diff", a, b, "--format", "json")[1])["counts"]["replaced"] == 1
    assert run(capsys, "diff", a, b, "--fail-on-change")[0] == 1
    assert run(capsys, "diff", a, a, "--fail-on-change")[0] == 0


def test_other_commands(capsys, ex, tmp_path):
    f = str(ex / "teamcenter/rev_a.csv")
    assert "TRK-100" in run(capsys, "inspect", f, "--tree")[1]
    assert "TRK-100 → TRK-110 → SCR-M3-8" in run(capsys, "where-used", f, "SCR-M3-8")[1]
    assert "38.78" in run(capsys, "rollup", f)[1]
    assert "Risk:** HIGH" in run(capsys, "impact", f, "SCR-M3-8")[1]
    assert run(capsys, "impact", f, "SCR-M3-8", "--action", "replace")[0] == 2
    assert "PKG-BOX-01" in run(capsys, "transform", f, "--rules", str(ex / "mbom_rules.yaml"), "--to", "sap")[1]
    out = tmp_path / "x.mmd"
    assert run(capsys, "convert", f, "--to", "mermaid", "-o", str(out))[0] == 0
    assert out.read_text().startswith("graph TD")
    assert "teamcenter" in run(capsys, "platforms")[1]
    assert "BF101" in run(capsys, "rules")[1]
    assert run(capsys, "inspect", "missing.csv")[0] == 2


def test_mcp_server_tools_and_sandbox(ex):
    pytest.importorskip("mcp")
    from bomforge.mcp_server import build_server

    server = build_server([str(ex)])

    async def go():
        names = {t.name for t in await server.list_tools()}
        assert {"load_bom", "validate_bom", "diff_boms", "impact_analysis", "transform_to_mbom"} <= names
        await server.call_tool("load_bom", {"path": "teamcenter/rev_a.csv", "name": "a"})
        await server.call_tool("load_bom", {"path": "teamcenter/rev_b.csv", "name": "b"})
        res = await server.call_tool("diff_boms", {"before": "a", "after": "b"})
        assert "replaced" in str(res)
        for bad in ("../pyproject.toml", "/etc/passwd"):
            with pytest.raises(Exception, match="outside the allowed"):
                await server.call_tool("load_bom", {"path": bad})

    asyncio.run(go())
