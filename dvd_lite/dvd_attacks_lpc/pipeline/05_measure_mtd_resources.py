#!/usr/bin/env python3
"""Step 05 - resource cost per mechanism x intensity.
Runs mtd_internal/measure_mtd_resources.py (root, testbed); all arguments are passed through.  See pipeline/README.md."""
import runpy
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "mtd_internal/measure_mtd_resources.py"
sys.argv[0] = str(TARGET)
sys.path.insert(0, str(TARGET.parent))
runpy.run_path(str(TARGET), run_name="__main__")
