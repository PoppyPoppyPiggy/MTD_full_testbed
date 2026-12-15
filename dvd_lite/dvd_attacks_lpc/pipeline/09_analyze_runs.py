#!/usr/bin/env python3
"""Step 09 - C2 network metrics (jitter, PDV p95/p99, loss) and resilience.
Runs tools/analyze_runs.py (offline); all arguments are passed through.  See pipeline/README.md."""
import runpy
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "tools/analyze_runs.py"
sys.argv[0] = str(TARGET)
sys.path.insert(0, str(TARGET.parent))
runpy.run_path(str(TARGET), run_name="__main__")
