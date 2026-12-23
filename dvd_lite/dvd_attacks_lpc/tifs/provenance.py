"""Reproducibility record written into every result JSON: code commit (and whether the tree had uncommitted
changes), a hash of the experiment definition files, the harness version, the TIFS_* switches, the seed and the
arguments."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Optional

from .config import HARNESS_VERSION

CODE = Path(__file__).resolve().parents[1]
DEFINITION_FILES = ["tifs/config.py", "tifs/scenarios.py", "tifs/flow_graph.py", "tifs/taxonomy.py",
                    "tifs/attacks/success.py"]


def _git(*args) -> Optional[str]:
    try:
        r = subprocess.run(["git", "-c", "safe.directory=*", "-C", str(CODE), *args], capture_output=True, text=True,
                           timeout=10)       # safe.directory: the collectors run as root on the user's checkout
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:  # noqa: BLE001
        return None


def config_hash() -> str:
    h = hashlib.sha256()
    for f in DEFINITION_FILES:
        p = CODE / f
        h.update(f.encode())
        h.update(p.read_bytes() if p.exists() else b"-")
    return h.hexdigest()[:16]


def provenance(seed=None, args: Optional[Dict] = None) -> Dict:
    dirty = _git("status", "--porcelain", "--", ".")
    return {"commit": _git("rev-parse", "HEAD"), "dirty": bool(dirty) if dirty is not None else None,
            "config_hash": config_hash(), "harness_version": HARNESS_VERSION,
            "env": {k: v for k, v in sorted(os.environ.items()) if k.startswith("TIFS_") and "KEY" not in k},
            "seed": seed, "args": {k: str(v) for k, v in (args or {}).items()},
            "argv": sys.argv, "python": sys.version.split()[0], "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
