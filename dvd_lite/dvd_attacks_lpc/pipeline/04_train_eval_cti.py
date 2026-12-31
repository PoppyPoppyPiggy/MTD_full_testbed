#!/usr/bin/env python3
"""Step 04 - two-stage CTI classifier: technique, scenario, next technique.
Runs cti/train_eval_scenario.py (offline); all arguments are passed through.  See pipeline/README.md."""
import runpy
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "cti/train_eval_scenario.py"
sys.argv[0] = str(TARGET)
sys.path.insert(0, str(TARGET.parent))
runpy.run_path(str(TARGET), run_name="__main__")
