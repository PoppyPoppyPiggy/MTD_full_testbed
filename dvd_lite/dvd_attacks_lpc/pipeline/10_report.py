#!/usr/bin/env python3
"""Step 10 - execute notebooks/tifs_analysis.ipynb -> static HTML; tools/build_report_html.py.
Runs tools/build_notebook.py (offline); all arguments are passed through.  See pipeline/README.md."""
import runpy
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "tools/build_notebook.py"
sys.argv[0] = str(TARGET)
sys.path.insert(0, str(TARGET.parent))
runpy.run_path(str(TARGET), run_name="__main__")
