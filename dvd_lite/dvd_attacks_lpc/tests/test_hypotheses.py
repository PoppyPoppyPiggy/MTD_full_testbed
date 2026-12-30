"""Every function, log field, arm and test named in tifs/hypotheses.py exists, and the design document is up to date."""
import ast
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from stage_report import design_table  # noqa: E402
from tifs.hypotheses import HYPOTHESES  # noqa: E402

RUNNER_SOURCE = {f: (ROOT / f).read_text() for f in ("mtd/stage_run.py", "mtd/closed_loop_rate.py")}


def defines(ref: str) -> bool:
    file, _, name = ref.replace("::", ":").partition(":")
    tree = ast.parse((ROOT / file).read_text())
    return name in {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}


@pytest.mark.parametrize("h", HYPOTHESES, ids=lambda h: h.id)
def test_code_and_tests_exist(h):
    for ref in (h.producer, h.analysis, *h.guards):
        assert defines(ref), ref


@pytest.mark.parametrize("h", HYPOTHESES, ids=lambda h: h.id)
def test_fields_are_written_by_the_producer(h):
    src = RUNNER_SOURCE[h.producer.split(":")[0]]
    for f in h.fields:
        assert re.search(rf'"{f}"', src), f


@pytest.mark.parametrize("h", HYPOTHESES, ids=lambda h: h.id)
def test_arms_can_be_run(h):
    src = RUNNER_SOURCE[h.producer.split(":")[0]] + (ROOT / "tools/closed_loop_s41.py").read_text()
    for arm in h.arms:
        name, level = arm.rsplit("_", 1)
        assert f'"{name}"' in src and level in {"idle", "L0", "L1", "L2", "L3", "L4"}, arm


def test_ranks_are_unique():
    assert sorted(h.rank for h in HYPOTHESES) == list(range(1, len(HYPOTHESES) + 1))


def test_design_document_is_generated():
    doc = (ROOT / "docs/EXPERIMENT_DESIGN.md").read_text()
    assert doc.split("<!-- hypotheses -->\n")[1].split("<!-- /hypotheses -->")[0].strip() == design_table().strip()
