#!/usr/bin/env python3
"""Disk report (static HTML, read-only): free space on the WSL root, size per project folder and the 20 largest files.
Added 20 Dec 2026 after the WSL disk filled to 0 B (OVERNIGHT_LOG). Linked from live.html.

  disk_report.py [--root /home/user] [--out ~/tifs/results/live/disk_report.html] [--copy-to DIR]

Run as root to include the Docker/containerd storage (container logs and writable layers, e.g. a SITL flight log
growing inside a container); as user it covers what that user can read. It only lists - it deletes nothing.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

LIVE = Path.home() / "tifs" / "results" / "live"
DOCKER = ["/var/lib/docker", "/var/lib/containerd"]


def du(paths):
    """bytes per path (du -sxb), largest first; unreadable parts are skipped"""
    out = []
    for p in paths:
        r = subprocess.run(["du", "-sxb", str(p)], capture_output=True, text=True)
        if r.stdout.strip():
            out.append((int(r.stdout.split()[0]), str(p)))
    return sorted(out, reverse=True)


def top_files(roots, n=20, min_mb=100):
    rows = []
    for root in roots:
        if not Path(root).exists():
            continue
        r = subprocess.run(["find", root, "-xdev", "-type", "f", "-size", f"+{min_mb}M", "-printf", "%s\t%T@\t%p\n"],
                           capture_output=True, text=True)
        for ln in r.stdout.splitlines():
            s, t, p = ln.split("\t", 2)
            rows.append((int(s), float(t), p))
    return sorted(rows, reverse=True)[:n]


def gb(b):
    return f"{b / 1e9:,.2f}"


def page(st):
    e = html.escape
    d = st["disk"]
    rows = "".join(f"<tr><td class='n'>{gb(b)}</td><td class='n'>{100 * b / d['used']:.1f}</td><td><code>{e(p)}</code></td></tr>"
                   for b, p in st["folders"])
    files = "".join(f"<tr><td class='n'>{gb(b)}</td><td>{time.strftime('%Y-%m-%d %H:%M', time.localtime(t))}</td>"
                    f"<td><code>{e(p)}</code></td></tr>" for b, t, p in st["files"])
    warn = (f"<p class='warn'>Free space is below {st['min_free_gb']} GB: the closed-loop runner will not start a run "
            f"(infra_stacks/run_guard.sh).</p>" if d["free"] / 1e9 < st["min_free_gb"] else "")
    return f"""<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>
<title>TIFS testbed - disk</title><style>
body{{font:14px/1.5 system-ui,sans-serif;margin:0;color:#1d1d1f;background:#fafaf8}}main{{max-width:1100px;margin:0 auto;padding:24px}}
h1{{font-size:22px;margin:0 0 4px}}table{{border-collapse:collapse;width:100%;margin:8px 0 24px}}td,th{{padding:4px 8px;border-bottom:1px solid #e5e5e0;text-align:left}}
th{{font-weight:600;color:#55554f}}.n{{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}}code{{font-size:12.5px;word-break:break-all}}
.tiles{{display:flex;gap:24px;margin:16px 0}}.tile b{{display:block;font-size:26px}}.warn{{color:#a4161a;font-weight:600}}.meta{{color:#6b6b66}}
</style></head><body><main><p><a href='live.html'>← live</a></p><h1>Disk use on the WSL root</h1>
<div class='meta'>Read-only listing, built {e(st['t'])} by tools/disk_report.py (as {e(st['user'])}). It deletes nothing.</div>
<div class='tiles'><div class='tile'><b>{gb(d['free'])} GB</b>free</div><div class='tile'><b>{gb(d['used'])} GB</b>used</div>
<div class='tile'><b>{gb(d['total'])} GB</b>total</div></div>{warn}
<h2>Size per folder</h2><table><tr><th class='n'>GB</th><th class='n'>% of used</th><th>folder</th></tr>{rows}</table>
<h2>Largest files (top 20, over 100 MB)</h2><table><tr><th class='n'>GB</th><th>last written</th><th>file</th></tr>{files}</table>
</main></body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/home/user")
    ap.add_argument("--out", default=str(LIVE / "disk_report.html"))
    ap.add_argument("--copy-to", default="/mnt/c/Users/user/Desktop/tifs_view")
    ap.add_argument("--min-free-gb", type=int, default=int(os.environ.get("RUN_MIN_FREE_GB", 50)))
    a = ap.parse_args()
    root = Path(a.root)
    folders = [p for p in root.iterdir() if p.is_dir() and not p.is_symlink()]
    tifs = [p for p in (root / "tifs").iterdir() if p.is_dir()] if (root / "tifs").exists() else []
    extra = [p for p in DOCKER + ["/var/log", "/tmp", "/root"] if os.access(p, os.R_OK)]
    u = shutil.disk_usage("/")
    st = {"t": time.strftime("%Y-%m-%d %H:%M:%S KST"), "user": os.environ.get("USER") or str(os.getuid()),
          "disk": {"total": u.total, "used": u.used, "free": u.free}, "min_free_gb": a.min_free_gb,
          "folders": du(folders + [Path(p) for p in extra]),
          "tifs": du(tifs), "files": top_files([str(root)] + [p for p in DOCKER if os.access(p, os.R_OK)])}
    st["folders"] += [(b, p + "  (inside tifs)") for b, p in st["tifs"]]
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page(st), encoding="utf-8")
    out.with_suffix(".json").write_text(json.dumps(st, indent=1))
    if a.copy_to and Path(a.copy_to).exists():
        shutil.copyfile(out, Path(a.copy_to) / out.name)
    print(f"free {gb(u.free)} GB; {out}")


if __name__ == "__main__":
    main()
