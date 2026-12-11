from pathlib import Path

import pytest

import bomforge as bf

EX = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture
def ex() -> Path:
    return EX


@pytest.fixture
def rev_a():
    return bf.load(EX / "teamcenter" / "rev_a.csv")


@pytest.fixture
def rev_b():
    return bf.load(EX / "teamcenter" / "rev_b.csv")


def csv_bom(text: str, **kw):
    from bomforge.adapters import load_csv_text

    return load_csv_text(text, **kw)
