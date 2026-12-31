#!/usr/bin/env python3
"""
EVAL_CRITERIA §30: sim CTI input (PRED) for the outsider + Wi-Fi member mix, all from the path-pooled CTI recipe
(cti_live_pooled, the model the testbed closed loop runs with --cti-dir for §30).

  outsider traces : the existing out-of-fold export of the pooled recipe (flow40_eval_v2/ppo_pred_hier_pooled.csv,
                    cti/export_ppo_pred.py, 5-fold by run).  Not re-predicted with the deployed model: every one of
                    these 148 runs was a training / calibration / early-stopping run of cti_live_pooled
                    (tcn_hier_provenance.json), so its predictions would be in-sample.
  member traces   : Wi-Fi member runs (never in the pooled model's training data: Wi-Fi runs were test only), predicted
                    by the deployed cti_live_pooled exactly as the live call (LiveCTIHier.infer_batch, causal):
                      s30_mb / s30_g1 cells (Wi-Fi member, active fullscan recon + technique, flight)
                      §16 recon_variants (Wi-Fi member recon: full / fingerprint / slow = member_active,
                      passive = member_passive)
Added columns: standing (outsider | member), attacker_type (outsider_active | member_active | member_passive),
trace_source, cti_pred (oof_pooled_recipe | deployed_cti_live_pooled).  The other columns keep export_ppo_pred's
layout (scenario = flow id; 'none' before the first attack step; single-technique member cells: 'none' throughout,
their technique is in path / label).

usage: build_pred_s30.py OUT.csv [--mb DIR ...]
"""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "cti"), str(ROOT / "mtd_internal")]
from build_windows import window_rows  # noqa: E402
from live_cti_hier import LiveCTIHier  # noqa: E402
from tifs.provenance import provenance  # noqa: E402

E2E = Path("/home/user/tifs/e2e/e2e_20261217/results")
BASE = E2E / "flow40_eval_v2" / "ppo_pred_hier_pooled.csv"
MODEL = E2E / "cti_live_pooled"
RV = E2E / "recon_variants"
LEAD = ["run_id", "w", "label", "scenario", "next_tech", "latest_step", "path", "context", "pred_tech",
        "pred_scenario", "p_scenario", "pred_next", "next_top2"]


def derived(df):
    """pred_* columns as export_ppo_pred writes them"""
    pt = [c for c in df if c.startswith("pt_")]
    df["pred_tech"] = [c[3:] for c in df[pt].idxmax(axis=1)]
    ps = [c for c in df if c.startswith("ps_")]
    df["pred_scenario"] = [c[3:] for c in df[ps].idxmax(axis=1)]
    df["p_scenario"] = df[ps].max(axis=1).round(5)
    pn = [c for c in df if c.startswith("pn_")]
    P = df[pn].to_numpy()
    df["pred_next"] = [pn[i][3:] for i in P.argmax(1)]
    df["next_top2"] = [",".join(pn[j][3:] for j in np.argsort(-r)[:2]) for r in P]
    return df


def predict_run(cti, d, run_id, typ, src):
    w = window_rows(d)
    g = pd.DataFrame(w).fillna(0)
    out = g[["w", "label", "next_tech", "latest_step", "path", "context"]].copy()
    out.insert(0, "run_id", run_id)
    out["scenario"] = g["scenario"].where(g["latest_step"].astype(int) >= 0, "none")
    out = pd.concat([out.reset_index(drop=True), cti.infer_batch(w).reset_index(drop=True)], axis=1)
    out["standing"], out["attacker_type"], out["trace_source"] = "member", typ, src
    out["cti_pred"] = "deployed_cti_live_pooled"
    return derived(out)


def rv_dirs(tmp):
    """§16 recon variants: meta from b_cti_detection.json, pcaps decompressed into a scratch dir (originals kept)"""
    rows = json.loads((RV / "b_cti_detection.json").read_text())["rows"]
    for r in rows:
        if not r.get("valid"):
            continue
        src = RV / f"cap_{r['variant']}_r{r['rep']}"
        d = Path(tmp) / src.name
        d.mkdir(parents=True, exist_ok=True)
        for p in src.iterdir():
            if p.name in ("br.pcap", "wifi.pcap"):
                (d / p.name).symlink_to(p)
            elif p.name in ("br.pcap.zst", "wifi.pcap.zst"):
                with open(d / p.name[:-4], "wb") as fo:
                    subprocess.run(["zstd", "-dcq", str(p)], stdout=fo, check=True)
        meta = {"run_id": f"s16_{src.name}", "attack": "recon_scan", "context": "flight", "kind": "single",
                "t_capture_start": r["t0"], "t_capture_end": r["t_recon_end"] + 10,
                "t_attack_start": r["t_recon_start"], "t_attack_end": r["t_recon_end"], "scenario": "none",
                "steps": [{"technique": "recon_scan", "t_start": r["t_recon_start"], "t_end": r["t_recon_end"], "i": 0,
                           "next_technique": "END"}]}
        (d / "meta.json").write_text(json.dumps(meta))
        yield d, meta["run_id"], ("member_passive" if r["variant"] == "passive" else "member_active"), "s16_recon_variants"


def mb_dirs(roots):
    sys.path.insert(0, str(ROOT / "mtd_internal"))
    from measure_levels import row_valid
    for root in roots:
        rows = {}
        for f in sorted(Path(root).glob("rows_*.jsonl")):
            for l in f.read_text().splitlines():
                r = json.loads(l)
                if r.get("standing") == "member" and row_valid(r):
                    rows[r["cell_id"]] = r
        for cid, r in sorted(rows.items()):
            d = Path(r["run_dir"])
            if (d / "meta.json").exists():
                yield d, f"{Path(root).name}_{cid}", "member_active", Path(root).name


def chain_dirs(root):
    """§30b: in-flight Wi-Fi member attack chains, no MTD (closed_loop --attacker-fingerprint --policy none)"""
    for m in sorted(Path(root).glob("*/meta.json")):
        try:
            j = json.loads(m.read_text())
        except Exception:  # noqa: BLE001
            continue
        if (j.get("attacker_fingerprint") and j.get("standing") == "member" and j.get("policy") == "none"
                and j.get("valid_run")):
            yield m.parent, j["run_id"], "member_active", "s30b_chain"


def recon_of(d):
    """[recon start, recon end] in capture time, as fit_timing.recon_table (tm.recon of the trainer)"""
    m = json.loads((Path(d) / "meta.json").read_text())
    st = m.get("steps") or []
    if st and st[0].get("technique") == "recon_scan" and "t_end" in st[0]:
        t0 = m["t_capture_start"]
        return [round(st[0]["t_start"] - t0, 2), round(st[0]["t_end"] - t0, 2)]
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--members", default="chains", choices=["chains", "interim"],
                    help="chains = §30b attack-chain runs (registered §31 run); interim = single-technique member "
                         "cells + §16 recon variants (pipeline check only, trace_source interim_single_technique)")
    ap.add_argument("--chains", default="/home/user/tifs/data/mtd_closed_loop")
    ap.add_argument("--cache", default="/home/user/tifs/results/s30_pred/cache")
    ap.add_argument("--mb", nargs="*", default=["/home/user/tifs/results/s30_mb", "/home/user/tifs/results/s30_g1"])
    x = ap.parse_args()
    base = pd.read_csv(BASE)
    base["standing"], base["attacker_type"] = "outsider", "outsider_active"
    base["trace_source"], base["cti_pred"] = "flow40_eval_v2_oof", "oof_pooled_recipe"
    cti = LiveCTIHier(str(MODEL))
    parts, skipped, n, recon = [base], [], {}, {}
    with tempfile.TemporaryDirectory(dir="/home/user/tifs/results") as tmp:
        if x.members == "chains":
            src_runs = list(chain_dirs(x.chains))
        else:
            src_runs = [(d, rid, typ, "interim_single_technique:" + s) for d, rid, typ, s in
                        list(rv_dirs(tmp)) + list(mb_dirs(x.mb)) if typ != "member_passive"]   # not a mix type
        cache = Path(x.cache)
        cache.mkdir(parents=True, exist_ok=True)
        for d, rid, typ, src in src_runs:
            try:
                cf = cache / f"{rid}.csv"           # per-run prediction cache (deployed model fixed, run data fixed)
                if cf.exists():
                    p = pd.read_csv(cf)
                    p["trace_source"] = src
                else:
                    p = predict_run(cti, d, rid, typ, src)
                    p.to_csv(cf, index=False)
                parts.append(p)
                n[typ] = n.get(typ, 0) + 1
                rc = recon_of(d)
                if rc:
                    recon[rid] = rc
            except Exception as e:  # noqa: BLE001
                skipped.append({"run": rid, "error": repr(e)})
    out = pd.concat(parts, ignore_index=True)
    # checks asked for the mix (PR 4 6ffc2e80): unique run ids across types, same probability columns
    tp = out.groupby("run_id")["attacker_type"].nunique()
    if (tp > 1).any():
        raise SystemExit(f"run ids shared across types: {list(tp[tp > 1].index)[:5]}")
    prob = lambda cols: {c for c in cols if c.startswith(("pt_", "ps_", "pn_"))}  # noqa: E731
    extra_cols = prob(out.columns) - prob(base.columns)
    if extra_cols:
        raise SystemExit(f"member probability columns not in the outsider traces: {sorted(extra_cols)}")
    sc_run = out.groupby("run_id").agg(t=("attacker_type", "first"), s=("scenario", lambda s: next(
        (v for v in s if v != "none"), "none")), c=("context", "first"))
    per_sc = sc_run.groupby(["s", "t"]).size()
    few = {f"{s}|{t}": int(k) for (s, t), k in per_sc.items() if k < 2}
    cols = LEAD + [c for c in base.columns if c not in LEAD] + [c for c in out.columns if c not in base.columns]
    out = out[cols]
    for c in out.columns:
        if c.startswith(("pt_", "ps_", "pn_")):
            out[c] = out[c].fillna(0.0)
    Path(x.out).parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(x.out, index=False)
    Path(x.out).with_suffix(".recon.json").write_text(json.dumps(recon, indent=1))
    info = {"rows": len(out), "runs_by_type": {"outsider_active": int(base.run_id.nunique()), **n}, "skipped": skipped,
            "members": x.members, "member_recon_entries": len(recon),
            "runs_per_scenario_type": {f"{s}|{t}": int(k) for (s, t), k in per_sc.items()},
            "scenario_type_below_2": few,
            "member_context": sc_run[sc_run.t != "outsider_active"].c.value_counts().to_dict(),
            "model": str(MODEL), "base": str(BASE)}
    Path(x.out).with_suffix(".json").write_text(json.dumps(provenance(args=vars(x)) | info, indent=1, default=str))
    print(json.dumps(info))


if __name__ == "__main__":
    main()
