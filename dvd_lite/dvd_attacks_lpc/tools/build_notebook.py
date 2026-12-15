#!/usr/bin/env python3
"""
Pipeline step 10 - execute notebooks/tifs_analysis.ipynb in a local kernel and export a single static HTML file
(figures embedded; open from disk, no server, no port).  Also refreshes tools/build_report_html.py's report and,
first, results/weight_validity.json (tools/weight_validity.py, section 11).

Outputs: ~/tifs/results/tifs_analysis.html, ~/tifs/results/tifs_analysis.ipynb (executed copy)
usage: build_notebook.py [--no-report]
"""
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

import nbformat
from jupyter_client import KernelManager
from nbclient import NotebookClient
from nbconvert import HTMLExporter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tifs.config import RESULTS  # noqa: E402

SRC = ROOT / "notebooks" / "tifs_analysis.ipynb"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-report", action="store_true")
    ap.add_argument("--no-validity", action="store_true", help="skip tools/weight_validity.py")
    a = ap.parse_args()
    subprocess.run([sys.executable, str(ROOT / "tools" / "make_notebook.py")], check=True)
    if not a.no_validity:          # weights / constants sensitivity (offline, reads recorded runs) for section 11
        subprocess.run(["nice", "-n", "19", sys.executable, str(ROOT / "tools" / "weight_validity.py")],
                       check=False, stdout=subprocess.DEVNULL)
    nb = nbformat.read(SRC, as_version=4)
    with tempfile.TemporaryDirectory() as tmp:
        # kernel channels over unix-domain sockets (IPC), so the build opens no network port at all
        km = KernelManager(kernel_name="python3", transport="ipc", ip=str(Path(tmp) / "kernel"))
        NotebookClient(nb, km=km, timeout=900, allow_errors=True,
                       resources={"metadata": {"path": str(SRC.parent)}}).execute()
    errors = [o for c in nb.cells if c.cell_type == "code" for o in c.get("outputs", []) if o.output_type == "error"]
    RESULTS.mkdir(parents=True, exist_ok=True)
    nbformat.write(nb, RESULTS / "tifs_analysis.ipynb")
    html, _ = HTMLExporter(template_name="lab").from_notebook_node(nb)
    (RESULTS / "tifs_analysis.html").write_text(html, encoding="utf-8")
    print(f"{RESULTS / 'tifs_analysis.html'}  cells={len(nb.cells)}  errors={len(errors)}")
    for e in errors:
        print("  ", e.get("ename"), str(e.get("evalue"))[:200])
    if not a.no_report:
        subprocess.run([sys.executable, str(ROOT / "tools" / "build_report_html.py")], check=False)


if __name__ == "__main__":
    main()
