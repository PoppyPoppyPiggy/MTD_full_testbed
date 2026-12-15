#!/usr/bin/env python3
"""Step 08 - live CTI -> policy -> concurrent MTD while a scenario runs.
Runs mtd/closed_loop.py (root, testbed); all arguments are passed through.  See pipeline/README.md."""
import runpy
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "mtd/closed_loop.py"
sys.argv[0] = str(TARGET)
sys.path.insert(0, str(TARGET.parent))
runpy.run_path(str(TARGET), run_name="__main__")
