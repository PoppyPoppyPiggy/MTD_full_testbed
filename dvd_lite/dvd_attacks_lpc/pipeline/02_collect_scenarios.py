#!/usr/bin/env python3
"""Step 02 - fixed attack scenarios SC1-SC7, attacker log + FC ground truth.
Runs cti/collect_campaigns.py (root, testbed); all arguments are passed through.  See pipeline/README.md."""
import runpy
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "cti/collect_campaigns.py"
sys.argv[0] = str(TARGET)
sys.path.insert(0, str(TARGET.parent))
runpy.run_path(str(TARGET), run_name="__main__")
