#!/usr/bin/env python3
"""Step 03 - 1 s window features from the captures (tifs/features.py).
Runs cti/build_windows.py (offline); all arguments are passed through.  See pipeline/README.md."""
import runpy
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "cti/build_windows.py"
sys.argv[0] = str(TARGET)
sys.path.insert(0, str(TARGET.parent))
runpy.run_path(str(TARGET), run_name="__main__")
