#!/usr/bin/env python3
"""
Data retention for this project's data (docs/DATA_RETENTION.md).  Dry run by default; --apply acts and logs every
removed path with its size (and sha256 for files) to ~/tifs/results/retention/retention_<time>.tsv.

Acts only below ~/tifs, never in the main checkout (~/tifs/MTD_full_testbed) or the virtual environments, and never
inside a _superseded* folder (evidence of exclusions).

  1 pcap        X.pcap whose X.pcap.zst decompresses to the sha256 recorded for X.pcap in originals.sha256
                (first: tools/pcap_zstd.sh compresses finished runs' pcaps of the given run roots)
  2 smoke       data/ and results/ of an e2e smoke run once a full e2e run with a report exists
                (the smoke run's report.html, logs, steps, console and status files are kept)
  3 scratch     ~/tifs/scratch_* directories
  -- kept, listed only: identical copies of files over 1 MB in different runs' records; checkpoints of non-selected seeds (tools/attacker_compare.py and the seed-level replays
     reload every seed; PPO training has not been checked to reproduce a policy bit for bit, so they are not
     treated as regenerable)

A candidate for 1-3 is skipped if its path (absolute, or relative to ~/tifs or to its run root) appears in a
report/evidence file outside the candidate itself (docs, results *.json/*.md/*.html/*.csv/*.tsv/*.txt, run meta.json,
the Desktop tifs_view pages).  The pcap manifests are not counted: they record the compressed copies.

usage: data_retention.py [--apply] [--compress RUN_ROOT ...]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

T = Path("/home/user/tifs")
L = Path(__file__).resolve().parents[1]
NEVER = [T / "MTD_full_testbed", T / ".venv", T / ".venv_gpu"]
CORPUS_DIRS = [L / "docs", T / "results", T / "e2e", T / "data", Path("/mnt/c/Users/user/Desktop/tifs_view")]
CORPUS_EXT = {".json", ".md", ".html", ".csv", ".tsv", ".txt", ".jsonl"}
CORPUS_MAX = 50 << 20
# listings, not reports: the pcap manifests, the disk listing (tools/disk_report.py), this tool's own logs
MANIFESTS = {"originals.sha256", "compressed.sha256", "sizes.txt", "disk_report.html", "disk_report.json"}
NOT_CORPUS = [T / "results/retention"]


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def protected(p: Path) -> bool:
    return any(p == n or n in p.parents for n in NEVER) or any(x.startswith("_superseded") for x in p.parts)


def size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file() and not f.is_symlink())


def corpus_files():
    for d in CORPUS_DIRS:
        if not d.exists():
            continue
        for f in d.rglob("*"):
            if f.suffix in CORPUS_EXT and f.is_file() and f.stat().st_size <= CORPUS_MAX and f.name not in MANIFESTS \
                    and not any(n in f.parents for n in NOT_CORPUS):
                yield f


def referenced(cands):
    """{candidate: [files that mention it]} using grep -F over the corpus (patterns = path strings)"""
    pats = defaultdict(set)
    for c in cands:
        pats[str(c)].add(c)
        try:
            pats[str(c.relative_to(T))].add(c)
        except ValueError:
            pass
        for anc in c.parents:                 # relative to its run root (an e2e run dir)
            if anc.parent == T / "e2e":
                pats[str(c.relative_to(anc))].add(c)
    pats = {k: v for k, v in pats.items() if len(k) > 12}
    pf = Path("/tmp/retention_patterns.txt")
    pf.write_text("\n".join(pats))
    hits = defaultdict(list)
    files = [str(f) for f in corpus_files()]
    for i in range(0, len(files), 500):
        r = subprocess.run(["grep", "-oF", "-f", str(pf), "--", *files[i:i + 500]], capture_output=True, text=True)
        for ln in r.stdout.splitlines():
            src, _, m = ln.partition(":")
            for c in pats.get(m, ()):
                if not (Path(src) == c or c in Path(src).parents):
                    hits[c].append(src)
    return hits


def pcap_candidates():
    out = []
    for man in T.rglob("originals.sha256"):
        if protected(man):
            continue
        for ln in man.read_text().splitlines():
            h, _, p = ln.partition("  ")
            p = Path(p)
            z = p.with_name(p.name + ".zst")
            if p.exists() and z.exists() and not protected(p):
                hz = hashlib.sha256(subprocess.run(["zstd", "-dcq", str(z)], capture_output=True).stdout).hexdigest()
                if hz == h:
                    out.append((p, "uncompressed pcap with a verified .zst"))
    return out


def smoke_candidates():
    runs = [d for d in (T / "e2e").iterdir() if d.is_dir()] if (T / "e2e").exists() else []
    full = [d for d in runs if "smoke" not in d.name and (d / "report.html").exists()]
    out = []
    if full:
        for d in runs:
            if "smoke" in d.name:
                for sub in ("data", "results"):
                    if (d / sub).exists():
                        out.append((d / sub, f"smoke run output ({d.name}); full run {full[0].name} has a report"))
    return out


def scratch_candidates():
    return [(d, "scratch directory") for d in T.glob("scratch_*") if d.is_dir()]


def remove(p: Path, reason, log, apply):
    files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file()]
    keep = [f for f in files if protected(f)]
    gone = 0
    for f in files:
        if f in keep or f.is_symlink():
            continue
        b = f.stat().st_size
        log.write(f"{f}\t{b}\t{sha256(f) if b < (2 << 30) else ''}\t{reason}\n")
        gone += b
        if apply:
            f.unlink()
    if apply and p.is_dir():
        for d in sorted((x for x in p.rglob("*") if x.is_dir()), key=lambda x: -len(x.parts)):
            if not any(d.iterdir()):
                d.rmdir()
        if not any(p.iterdir()):
            p.rmdir()
    return gone, len(keep)


def duplicates():
    """identical files over 1 MB (listed only: a hard link would let a later in-place rewrite of one copy change the
    other, and each copy belongs to a different run's record)"""
    by = defaultdict(list)
    for root in (T / "results", T / "e2e", T / "data", T / "runs"):
        for f in root.rglob("*") if root.exists() else []:
            try:
                if f.is_file() and not f.is_symlink() and not protected(f) and f.stat().st_size > (1 << 20):
                    by[f.stat().st_size].append(f)
            except OSError:
                pass
    n, b = 0, 0
    for s, fs in by.items():
        if len(fs) > 1:
            hs = defaultdict(int)
            for f in fs:
                hs[sha256(f)] += 1
            for c in hs.values():
                n += c - 1
                b += (c - 1) * s
    return n, b


def seed_checkpoints():
    total, n = 0, 0
    for rep in T.rglob("multi_mtd_ppo_report.json"):
        if protected(rep):
            continue
        try:
            r = json.loads(rep.read_text())
        except Exception:  # noqa: BLE001
            continue
        sel = {(b, v[k]["seed"]) for b, v in (r.get("ppo") or {}).items() if isinstance(v, dict)
               for k in ("selected_median", "selected_best") if isinstance(v.get(k), dict)}
        for p in rep.parent.glob("policy_f*_s*.json"):
            b, s = p.stem[len("policy_f"):].rsplit("_s", 1)
            if (b, int(s)) not in sel:
                total += p.stat().st_size
                n += 1
    return n, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--compress", nargs="*", default=[], help="run roots whose finished pcaps are compressed first")
    a = ap.parse_args()
    if a.compress:
        subprocess.run(["bash", str(L / "tools/pcap_zstd.sh"), *a.compress], check=False)
    od = T / "results/retention"
    od.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%S")
    logp = od / f"retention_{stamp}{'' if a.apply else '_dryrun'}.tsv"
    free0 = os.statvfs("/").f_bavail * os.statvfs("/").f_frsize
    cands = pcap_candidates() + smoke_candidates() + scratch_candidates()
    hits = referenced([c for c, _ in cands])
    summary = {"apply": a.apply, "classes": defaultdict(lambda: {"bytes": 0, "paths": 0}), "skipped_referenced": {}}
    with open(logp, "w") as log:
        log.write("path\tbytes\tsha256\treason\n")
        for c, why in cands:
            if why.startswith("smoke"):      # the smoke run's own report and its Desktop copy do not hold it
                run = c.parent.name
                hits[c] = [h for h in hits.get(c, []) if run not in h]
                if not hits[c]:
                    hits.pop(c)
            if c in hits:
                summary["skipped_referenced"][str(c)] = sorted(set(hits[c]))[:5]
                continue
            b, kept = remove(c, why, log, a.apply)
            k = why.split(" (")[0]
            summary["classes"][k]["bytes"] += b
            summary["classes"][k]["paths"] += 1
    n, b = duplicates()
    summary["kept_identical_duplicate_copies"] = {"files": n, "bytes": b}
    n, tb = seed_checkpoints()
    summary["kept_non_selected_seed_checkpoints"] = {"files": n, "bytes": tb}
    summary["free_bytes_before"] = free0
    summary["free_bytes_after"] = os.statvfs("/").f_bavail * os.statvfs("/").f_frsize
    summary["log"] = str(logp)
    summary["classes"] = dict(summary["classes"])
    (od / f"retention_{stamp}{'' if a.apply else '_dryrun'}.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
