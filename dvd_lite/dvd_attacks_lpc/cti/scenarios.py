"""Compatibility shim: the scenario catalogue lives in tifs/scenarios.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.scenarios import SCENARIO_IDS, SCENARIOS, branch_prefixes  # noqa: E402,F401
