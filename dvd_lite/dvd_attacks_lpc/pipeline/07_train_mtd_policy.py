#!/usr/bin/env python3
"""Step 07 - resource-constrained multi-mechanism policy (PPO-Lagrangian).
Runs mtd/multi_mtd_ppo.py (offline, /usr/bin/python3 (torch)); all arguments are passed through.  See pipeline/README.md."""
import runpy
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "mtd/multi_mtd_ppo.py"
sys.argv[0] = str(TARGET)
sys.path.insert(0, str(TARGET.parent))
runpy.run_path(str(TARGET), run_name="__main__")
