"""bomforge: one toolkit for bills of materials from every PLM platform.

>>> import bomforge as bf
>>> bom = bf.load("examples/teamcenter/rev_a.csv")
>>> bf.validate(bom).errors
>>> bf.diff(bom, bf.load("examples/teamcenter/rev_b.csv")).counts
"""

__version__ = "0.1.0"

from .adapters import dump, load, platforms  # noqa: E402
from .engines import (  # noqa: E402
    Change,
    DiffResult,
    ImpactReport,
    Rollup,
    RulesError,
    RuleSet,
    TransformResult,
    apply_change,
    diff,
    impact,
    list_rules,
    rollup,
    transform,
    validate,
)
from .engines.validate import Config  # noqa: E402
from .model import Bom, Effectivity, ExplodedLine, Part, Usage  # noqa: E402

__all__ = [
    "__version__", "load", "dump", "platforms", "Bom", "Part", "Usage", "Effectivity", "ExplodedLine",
    "validate", "Config", "list_rules", "diff", "Change", "DiffResult", "impact", "apply_change", "ImpactReport",
    "rollup", "Rollup", "transform", "RuleSet", "RulesError", "TransformResult",
]
