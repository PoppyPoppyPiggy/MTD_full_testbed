#!/usr/bin/env python3
"""
EVAL_CRITERIA §41 closed loop (§40 policies; arms none, constant, ppo, ppo_nocti): analysis.

1. The registered analysis is tools/s33_analysis.py itself (§41: "§37b와 같은 s33_analysis"), unedited: its module
   globals are set for the four arms (ARMS, PAIRS with the two primary contrasts first, SIM_KEY) and its main() runs
   on BASE.  R_600 / breach_600 per run, block pairing, block-bootstrap 95 % CIs (10000, seed 2026, s33's one rng
   in s33's order), executor checks, simulator agreement.  Its output goes to <out stem>_s33.json / .csv.
   Simulator agreement: s33 reads sim["ppo"]["0.5"]["selected_median"]["heldout_eval"]["by_type"] and
   sim["baselines"][key]["by_type"] (s33_analysis.py:123-130).  §41's policies are budget "1.0" reports, so a shim
   JSON (<out stem>_sim_shim.json) carries the held-out by_type of: ppo = runs/s40/train/fix_mix0.5/merged
   selected_median (put under the "0.5" key s33 hard-codes), ppo_nocti = fix_mix0.5_noCTI/merged selected_median,
   constant = the §40 multi-start winner's held-out (runs/s40/const/multistart_fix_mix0.5.json), none = the
   fix_mix0.5 report's no_mtd.  A missing input leaves that arm out of the agreement (s33 skips it).
2. Primary contrasts (§41): member R_600, PPO-CTI - constant and PPO-CTI - PPO-noCTI.  Registered decision: the s33
   95 % block-bootstrap CI lower bound > 0 ("confirmed"; contrast 2: "CTI contributes", else "CTI contribution not
   confirmed on the testbed").  Holm(2), reported alongside: per contrast a block bootstrap of the paired member
   differences (10000, numpy default_rng(2026) per contrast, vectorised; separate draws from s33's, so its CI can
   differ from s33's in the last digit), two-sided bootstrap p = min(1, 2 min(P*(mean <= 0), P*(mean >= 0))) -- the
   rule of PR 4 multi_mtd_ppo.paired_R (mtd/multi_mtd_ppo.py:1337) -- and the one-sided P*(mean <= 0); Holm
   step-down over the two-sided p's (the same procedure as multi_mtd_ppo.holm, :1342); Holm rejection: p_holm < 0.05;
   the 97.5 % interval (first Holm step) is given too.  A missing arm skips its contrast (Holm then over what is left,
   flagged).
3. Latency (§41 "지연 기록"), every decision window of the analysed runs (the same runs s33 pairs: done blocks, last
   valid run per (block, arm), s33_analysis.py:62-70), from RUN/meta.json mtd_log and RUN/tcn_ms.json:
     close_to_infer_start_ms  1000 (t_decision - infer_ms/1000 - (t_capture_start + t_rel))
     tcn_ms                   TCN inference alone (tcn_ms.json, one value per cti.infer call)
     infer_plus_policy_ms     infer_ms (TCN + policy)
     mtd_step_ms              MTD rule application (synchronous part)
     close_to_in_force_ms     1000 (t_in_force - window close)
   median / p95 / max per arm and overall (as the pre-registration reference, scratch lat.py).  Runs without
   tcn_ms.json (all pre-§41 runs) give no TCN values and are counted; a tcn_ms length != mtd_log length is counted.
4. Realised resources (§41 secondary: "실현 자원(CC CPU, wifi.pcap 바이트/s)을 §40 물리 예산과 비교"), same runs:
     CC CPU cores   BASE/runs/cc_cpu.jsonl cc_cpu_cores, joined by run_id ONLY (its arm field says "ppo" for
                    ppo_nocti runs: closed_loop_fp logs it before closed_loop_s41 relabels meta.json)
     C2 bytes/s     RUN/wifi.pcap, all captured frames (wirelen), bytes / pcap span (first..last frame) -- the
                    computation that made runs/s40/inputs/s37b_wifi_load.json (Bps_span, the basis of the 22,800 B/s
                    budget); bytes / cc_cpu window_s (Bps_window) is given too
     C2 split       the same pcap without the Wi-Fi attacker's own frames (meta wifi_attacker.ip; its MAC learned
                    from the pcap, see pcap_stats): attacker-only, non-attacker (the MTD-cost measure: the
                    attacker's retries grow when MTD blocks it, which is attacker reaction, not MTD cost) and
                    "other" (non-attacker non-IP frames); the total column is kept as the budget baseline's basis
   MTD extra = run - the same block's none run.  Per arm: n, median and p90 of the absolute load and of the extra;
   p90 = sorted[int(0.9 n)], the rule of the §40 budget derivation; compared with docs/s40_phys_budget.json
   (cc_cpu_s 0.333 core, c2_bytes_s 22,800 B/s, x factor).
5. Label-consistency gate (before s33 runs; exit 2 on any failure; --no-gate only for older run sets such as the
   s37c smoke): for every analysed run, block-log arm == meta arm; tcn_ms.json present; ppo_nocti: meta obs_mask
   == "cti" and tcn_ms obs_mask == "cti"; every other arm: neither; constant: tcn_ms const_json is the §40
   multi-start file (--sim-const); ppo / ppo_nocti: meta policy_stem == <registered merged dir>/rate_policy_f1.0_s<k>
   with k = BASE/start.json seed_pol / seed_pol_nocti (the dirs are those of --sim-cti / --sim-nocti), and k equal
   to that report's selected_median seed.

usage: s41_analysis.py BASE --out PATH [--sim-cti R] [--sim-nocti R] [--sim-const MS] [--phys J] [--jobs 8]
                       [--cache DIR] [--no-gate]
  --cache DIR: series not already in BASE/series_cache are computed into DIR instead (BASE stays read-only, e.g.
               for a smoke check on an older run set)
"""
import argparse
import contextlib
import io
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import s33_analysis as s33  # noqa: E402

S40 = Path("/home/user/tifs/runs/s40")
ARMS = ["none", "constant", "ppo", "ppo_nocti"]
PRIMARY = [("ppo", "constant"), ("ppo", "ppo_nocti")]
PAIRS = PRIMARY + [("ppo", "none"), ("ppo_nocti", "constant"), ("ppo_nocti", "none"), ("constant", "none")]
SIM_KEY = {"ppo": "ppo_selected", "ppo_nocti": "s41_ppo_nocti", "constant": "s41_constant", "none": "no_mtd"}
N_BOOT, SEED, ALPHA = 10000, 2026, 0.05
LAT_KEYS = ("close_to_infer_start_ms", "tcn_ms", "infer_plus_policy_ms", "mtd_step_ms", "close_to_in_force_ms")


# ------------------------------------------------------------------------------------------------ s33 shim
def sim_shim(sim_cti, sim_nocti, sim_const):
    """the simulator file s33 reads, rebuilt from the §40 budget-1.0 results (see the module docstring)"""
    def load(p):
        return json.loads(Path(p).read_text()) if p and Path(p).exists() else None

    def sel_by_type(rep):
        sm = ((rep or {}).get("ppo", {}).get("1.0") or {}).get("selected_median") or {}
        return (sm.get("heldout_eval") or {}).get("by_type")
    cti, nocti, ms = load(sim_cti), load(sim_nocti), load(sim_const)
    bt = sel_by_type(cti)
    shim = {"ppo": {"0.5": {"selected_median": {"heldout_eval": {"by_type": bt}} if bt else {}}}, "baselines": {},
            "sources": {"ppo": sim_cti if bt else None}}
    if sel_by_type(nocti):
        shim["baselines"]["s41_ppo_nocti"] = {"by_type": sel_by_type(nocti)}
        shim["sources"]["ppo_nocti"] = sim_nocti
    if ms and (ms.get("winner") or {}).get("heldout", {}).get("by_type"):
        shim["baselines"]["s41_constant"] = {"by_type": ms["winner"]["heldout"]["by_type"]}
        shim["sources"]["constant"] = sim_const
    if cti and (cti.get("baselines", {}).get("no_mtd") or {}).get("by_type"):
        shim["baselines"]["no_mtd"] = {"by_type": cti["baselines"]["no_mtd"]["by_type"]}
        shim["sources"]["none"] = sim_cti
    return shim


def _series_of(args):
    """s33's series_of with a read-only BASE cache: a series already cached there is used, any other is computed
    into S41_ALT_CACHE (module level so that the process pool can pickle it)"""
    run_dir, cache = Path(args[0]), Path(args[1])
    if (cache / f"{run_dir.name}.csv").exists():
        return str(cache / f"{run_dir.name}.csv")
    return s33.__dict__["_orig_series_of"]((str(run_dir), os.environ["S41_ALT_CACHE"]))


def run_s33(base, shim_path, s33_out, jobs, alt_cache=None):
    s33.ARMS, s33.PAIRS, s33.SIM_KEY = list(ARMS), list(PAIRS), dict(SIM_KEY)
    if alt_cache:
        Path(alt_cache).mkdir(parents=True, exist_ok=True)
        os.environ["S41_ALT_CACHE"] = str(alt_cache)
        s33.__dict__.setdefault("_orig_series_of", s33.series_of)
        s33.series_of = _series_of
    argv = sys.argv
    sys.argv = ["s33_analysis.py", str(base), "--sim", str(shim_path), "--jobs", str(jobs), "--out", str(s33_out)]
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            s33.main()
    finally:
        sys.argv = argv
    return json.loads(Path(s33_out).read_text())


# ------------------------------------------------------------------------------------------------ contrasts
def holm(ps):
    """Holm step-down adjusted p-values (dict name -> p); the procedure of PR 4 multi_mtd_ppo.holm"""
    order = sorted(ps, key=ps.get)
    adj, run = {}, 0.0
    for i, k in enumerate(order):
        run = max(run, min(1.0, (len(order) - i) * ps[k]))
        adj[k] = run
    return adj


def boot_p(d, n=N_BOOT, seed=SEED):
    """block bootstrap of the paired differences.  Each contrast gets a fresh default_rng(2026), i.e. seed 2026 is
    reused for both primary contrasts: with the same number of blocks the two contrasts are resampled with the
    same block indices (common resampling); the Holm step-down does not assume independence."""
    d = np.asarray(d, dtype=float)
    rng = np.random.default_rng(seed)
    bs = d[rng.integers(0, len(d), (n, len(d)))].mean(1)
    return {"p_two_sided": float(min(1.0, 2 * min((bs <= 0).mean(), (bs >= 0).mean()))),
            "p_one_sided_le0": float((bs <= 0).mean()),
            "ci95": [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))],
            "ci975": [float(np.percentile(bs, 1.25)), float(np.percentile(bs, 98.75))]}


def primary_contrasts(df, s33_res):
    x = (df[df.type == "member"].pivot_table(index="block", columns="arm", values="R_600", aggfunc="first")
         .astype(float)) if len(df) else pd.DataFrame()
    out, ps = {}, {}
    for p, q in PRIMARY:
        name = f"member|R_600|{p}-{q}"
        if p not in x or q not in x:
            out[name] = {"status": "skipped: arm missing", "arms_present": sorted(map(str, x.columns))}
            continue
        d = (x[p] - x[q]).dropna().to_numpy()
        if not len(d):
            out[name] = {"status": "skipped: no paired member block"}
            continue
        reg = (s33_res.get("paired") or {}).get(name) or {}
        b = boot_p(d)
        ci = reg.get("ci95")
        ok = bool(ci is not None and ci[0] > 0)
        if (p, q) == ("ppo", "ppo_nocti"):
            text = "CTI contributes" if ok else "CTI contribution not confirmed on the testbed"
        else:
            text = "confirmed (PPO-CTI > constant)" if ok else "not confirmed"
        out[name] = {"status": "computed", "blocks": int(len(d)), "mean_diff": float(d.mean()),
                     "ci95_s33": ci, "registered_decision": ok, "statement": text, "bootstrap_for_holm": b}
        ps[name] = b["p_two_sided"]
    adj = holm(ps)
    for name, pa in adj.items():
        out[name]["p_holm"] = pa
        out[name]["holm_reject"] = bool(pa < ALPHA)
    meta = {"family": sorted(ps), "complete_family": len(ps) == len(PRIMARY),
            "p": "two-sided block-bootstrap p (multi_mtd_ppo.paired_R rule), Holm step-down, alpha 0.05"}
    return out, meta


# ------------------------------------------------------------------------------------------------ latency
def selected_runs(base):
    """the runs s33_analysis pairs (s33_analysis.py:62-70): done blocks, last valid run per (block, arm)"""
    B = Path(base)
    recs = [json.loads(l) for f in sorted(B.glob("runs_s*.jsonl")) for l in open(f) if l.strip()]
    done = {int(p.name[6:]) for p in B.glob("done_b*")}
    sel = []
    if not recs:
        return sel
    for (b, arm), g in pd.DataFrame(recs).groupby(["block", "arm"]):
        if b not in done:
            continue
        ok = [r for r in g.to_dict("records") if r["result"] and r["result"].get("valid")]
        if ok:
            sel.append({"block": int(b), "arm": arm, "dir": B / "runs" / ok[-1]["result"]["run"]})
    return sel


def q(x):
    x = np.asarray([v for v in x if v is not None], dtype=float)
    if not len(x):
        return {"n": 0, "median": None, "p95": None, "max": None}
    return {"n": int(len(x)), "median": round(float(np.median(x)), 2), "p95": round(float(np.percentile(x, 95)), 2),
            "max": round(float(x.max()), 2)}


def run_latency(run_dir):
    """per-window latencies of one run (None when the run has no rate-controller log)"""
    d = Path(run_dir)
    f = d / "meta.json"
    if not f.exists():
        return None
    m = json.loads(f.read_text())
    L = m.get("mtd_log") or []
    if m.get("kind") != "closed_loop_rate" or not L:
        return None
    t0 = m["t_capture_start"]
    v = {k: [] for k in LAT_KEYS}
    skipped = []
    for e in L:
        close = t0 + e["t_rel"]
        if e.get("t_decision") is not None and e.get("infer_ms") is not None:
            v["close_to_infer_start_ms"].append(1000 * (e["t_decision"] - e["infer_ms"] / 1000 - close))
        v["infer_plus_policy_ms"].append(e.get("infer_ms"))
        v["mtd_step_ms"].append(e.get("mtd_step_ms"))
        if e.get("t_in_force") is not None:
            v["close_to_in_force_ms"].append(1000 * (e["t_in_force"] - close))
        skipped.append(int(e.get("skipped_windows") or 0))
    tf = d / "tcn_ms.json"
    tcn = json.loads(tf.read_text()).get("tcn_ms") if tf.exists() else None
    v["tcn_ms"] = list(tcn or [])
    return {"arm": m.get("arm"), "values": v, "windows": len(L), "skipped": skipped, "has_tcn": tcn is not None,
            "tcn_len_mismatch": tcn is not None and len(tcn) != len(L)}


def latency(sel):
    per = [(s["arm"], run_latency(s["dir"])) for s in sel]
    per = [(a, r) for a, r in per if r is not None]

    def agg(rows):
        return {"runs": len(rows), "windows": int(sum(r["windows"] for r in rows)),
                "runs_without_tcn_ms": int(sum(not r["has_tcn"] for r in rows)),
                "runs_tcn_len_mismatch": int(sum(r["tcn_len_mismatch"] for r in rows)),
                "windows_skipped_frac": (round(float(np.mean([s > 0 for r in rows for s in r["skipped"]])), 4)
                                         if rows else None),
                **{k: q([x for r in rows for x in r["values"][k]]) for k in LAT_KEYS}}
    arms = sorted({a for a, _ in per}, key=lambda a: (ARMS.index(a) if a in ARMS else 99, str(a)))
    return {"by_arm": {a: agg([r for b, r in per if b == a]) for a in arms}, "overall": agg([r for _, r in per]),
            "definitions": {"close": "t_capture_start + t_rel", "infer_start": "t_decision - infer_ms / 1000"}}


# ------------------------------------------------------------------------------------------------ label gate
def _same_path(a, b):
    return a is not None and b is not None and os.path.realpath(str(a)) == os.path.realpath(str(b))


def label_gate(base, sel, sim_cti, sim_nocti, sim_const):
    """problems (list of strings) of the arm labelling of the analysed runs; empty = pass"""
    B = Path(base)
    probs = []
    st = json.loads((B / "start.json").read_text()) if (B / "start.json").exists() else {}
    stems = {}
    for arm, key, rep in (("ppo", "seed_pol", sim_cti), ("ppo_nocti", "seed_pol_nocti", sim_nocti)):
        if st.get(key) is None:
            probs.append(f"start.json has no {key}")
            continue
        stems[arm] = f"{Path(rep).parent}/rate_policy_f1.0_s{int(st[key])}"
        if Path(rep).exists():
            sm = json.loads(Path(rep).read_text())["ppo"]["1.0"].get("selected_median") or {}
            if sm.get("seed") is None or int(sm["seed"]) != int(st[key]):
                probs.append(f"start.json {key}={st[key]} != selected_median seed {sm.get('seed')} of {rep}")
        else:
            probs.append(f"registered report missing: {rep}")
    for s in sel:
        d, arm = Path(s["dir"]), s["arm"]
        name = d.name
        if not (d / "meta.json").exists():
            probs.append(f"{name}: no meta.json")
            continue
        m = json.loads((d / "meta.json").read_text())
        if m.get("arm") != arm:
            probs.append(f"{name}: block-log arm {arm} != meta arm {m.get('arm')}")
        tf = d / "tcn_ms.json"
        t = json.loads(tf.read_text()) if tf.exists() else None
        if t is None:
            probs.append(f"{name}: no tcn_ms.json")
        masked = (m.get("obs_mask") == "cti", (t or {}).get("obs_mask") == "cti")
        if arm == "ppo_nocti" and masked != (True, True):
            probs.append(f"{name}: ppo_nocti without the CTI mask (meta, tcn_ms) = {masked}")
        if arm != "ppo_nocti" and any(masked):
            probs.append(f"{name}: {arm} run carries the CTI mask (meta, tcn_ms) = {masked}")
        if arm == "constant" and t is not None and not _same_path(t.get("const_json"), sim_const):
            probs.append(f"{name}: constant const_json {t.get('const_json')} is not {sim_const}")
        if arm in ("ppo", "ppo_nocti") and arm in stems and m.get("policy_stem") != stems[arm]:
            probs.append(f"{name}: {arm} policy_stem {m.get('policy_stem')} != {stems[arm]}")
    return probs


# ------------------------------------------------------------------------------------------------ resources
def pcap_stats(path, attacker_ip=None):
    """C2-link load of a pcap, total and split by the Wi-Fi attacker.
    total: every captured frame, bytes = sum of wirelen, span first..last frame -- the loop of the script that made
      runs/s40/inputs/s37b_wifi_load.json (basis of the 22,800 B/s budget's no-MTD baseline), unchanged.
    attacker: frames whose IPv4 src or dst is attacker_ip, ARP frames whose sender or target IP is attacker_ip, and
      frames with the attacker's MAC as Ethernet src/dst (linktype 1, the CC wlan1 capture) or as 802.11
      addr1/addr2/addr3 (linktypes 105 / 127).  The attacker MAC is learned from this pcap: the transmitter (Ethernet
      src, 802.11 addr2) of frames with IPv4 src == attacker_ip; if there is none, attacker_macs is empty and
      mac_learned False (only IP/ARP matching then).  Multicast / broadcast MACs are never attacker MACs.
    non_attacker = total - attacker; other = the non-attacker frames that are not IP (ARP, management, control,
      ...), a subset of non_attacker."""
    import socket
    from scapy.utils import RawPcapReader
    aip = socket.inet_aton(attacker_ip) if attacker_ip else None
    rd = RawPcapReader(str(path))
    lt = rd.linktype
    n, b, t0, t1 = 0, 0, None, None
    agg = {}                                    # (macs, kind) -> bytes; kind: ip_att, arp_att, ip, nonip
    att_macs = set()
    for data, meta in rd:
        ts = meta.sec + meta.usec / 1e6 if hasattr(meta, "sec") else meta.tshigh
        t0 = ts if t0 is None else t0
        t1 = ts
        wl = meta.wirelen
        b += wl
        n += 1
        if lt == 1:
            macs, tx, kind, src_att = _eth(data, aip)
        elif lt in (105, 127):
            macs, tx, kind, src_att = _dot11(data, aip, lt)
        else:
            macs, tx, kind, src_att = (), None, "nonip", False
        if src_att and tx and not (tx[0] & 1):
            att_macs.add(tx)
        agg[(macs, kind)] = agg.get((macs, kind), 0) + wl
    rd.close()
    att = oth = 0
    for (macs, kind), v in agg.items():
        if kind in ("ip_att", "arp_att") or any(m in att_macs for m in macs):
            att += v
        elif kind == "nonip":
            oth += v
    return {"bytes": b, "frames": n, "span_s": (t1 - t0) if t0 is not None else 0.0, "linktype": lt,
            "attacker_ip": attacker_ip, "attacker_bytes": att, "non_attacker_bytes": b - att, "other_bytes": oth,
            "attacker_macs": sorted(":".join(f"{x:02x}" for x in m) for m in att_macs),
            "mac_learned": bool(att_macs)}


def _eth(d, aip):
    if len(d) < 14:
        return (), None, "nonip", False
    dst, src = bytes(d[0:6]), bytes(d[6:12])
    et, off = int.from_bytes(d[12:14], "big"), 14
    if et == 0x8100 and len(d) >= 18:
        et, off = int.from_bytes(d[16:18], "big"), 18
    kind, src_att = "nonip", False
    if et == 0x0800 and len(d) >= off + 20:
        s, t = bytes(d[off + 12:off + 16]), bytes(d[off + 16:off + 20])
        src_att = aip is not None and s == aip
        kind = "ip_att" if aip is not None and aip in (s, t) else "ip"
    elif et == 0x86DD:
        kind = "ip"
    elif et == 0x0806 and len(d) >= off + 28:
        kind = "arp_att" if aip is not None and aip in (bytes(d[off + 14:off + 18]), bytes(d[off + 24:off + 28])) \
            else "nonip"
    return (dst, src), src, kind, src_att


def _dot11(d, aip, lt):
    from scapy.layers.dot11 import Dot11, RadioTap
    from scapy.layers.inet import IP
    from scapy.layers.inet6 import IPv6
    from scapy.layers.l2 import ARP
    p = RadioTap(bytes(d)) if lt == 127 else Dot11(bytes(d))
    if not p.haslayer(Dot11):
        return (), None, "nonip", False
    w = p[Dot11]
    mac = lambda a: bytes.fromhex(a.replace(":", "")) if a else None  # noqa: E731
    macs = tuple(m for m in (mac(w.addr1), mac(w.addr2), mac(w.addr3)) if m)
    tx = mac(w.addr2)
    a = socket_ntoa(aip)
    if p.haslayer(IP):
        return macs, tx, ("ip_att" if a in (p[IP].src, p[IP].dst) else "ip"), a is not None and p[IP].src == a
    if p.haslayer(IPv6):
        return macs, tx, "ip", False
    if p.haslayer(ARP):
        return macs, tx, ("arp_att" if a in (p[ARP].psrc, p[ARP].pdst) else "nonip"), False
    return macs, tx, "nonip", False


def socket_ntoa(aip):
    import socket
    return socket.inet_ntoa(aip) if aip else None


def _wifi(run_dir):
    p = Path(run_dir) / "wifi.pcap"
    if not p.exists():
        return None
    mp = Path(run_dir) / "meta.json"
    ip = ((json.loads(mp.read_text()).get("wifi_attacker") or {}).get("ip")) if mp.exists() else None
    try:
        return pcap_stats(p, ip)
    except Exception as e:  # noqa: BLE001
        return f"error:{e}"


C2_COLS = (("c2_Bps_span", "bytes"), ("c2_attacker_Bps_span", "attacker_bytes"),
           ("c2_nonattacker_Bps_span", "non_attacker_bytes"), ("c2_other_Bps_span", "other_bytes"))


def p90(v):
    v = sorted(v)
    return float(v[int(0.9 * len(v))]) if v else None


def resources(base, sel, phys, jobs=1):
    B = Path(base)
    cc = {}
    f = B / "runs" / "cc_cpu.jsonl"
    if f.exists():
        for line in f.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                cc[r["run_id"]] = r                      # by run_id only (its arm field is not the §41 label)
    dirs = [str(s["dir"]) for s in sel]
    if jobs > 1 and len(dirs) > 1:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor(jobs) as ex:
            wl = list(ex.map(_wifi, dirs))
    else:
        wl = [_wifi(d) for d in dirs]
    rows, errors = [], []
    for s, w in zip(sel, wl):
        rid = Path(s["dir"]).name
        c = cc.get(rid) or {}
        row = {"block": s["block"], "arm": s["arm"], "run_id": rid, "cc_cpu_cores": c.get("cc_cpu_cores"),
               **{k: None for k, _ in C2_COLS}, "c2_Bps_window": None, "c2_nonattacker_Bps_window": None,
               "attacker_ip": None, "attacker_macs": None, "attacker_mac_learned": None}
        if isinstance(w, str):
            errors.append(f"{rid}: {w}")
        elif w is not None:
            span, win = w["span_s"], c.get("window_s")
            for col, k in C2_COLS:
                row[col] = w[k] / span if span > 0 else None
            row["c2_Bps_window"] = w["bytes"] / win if win else None
            row["c2_nonattacker_Bps_window"] = w["non_attacker_bytes"] / win if win else None
            row.update(attacker_ip=w["attacker_ip"], attacker_macs=w["attacker_macs"],
                       attacker_mac_learned=w["mac_learned"] if w["attacker_ip"] else None)
        rows.append(row)
    none = {r["block"]: r for r in rows if r["arm"] == "none"}
    budget = {k: float(phys["budgets"][k]) * float(phys.get("factor", 1.0)) for k in ("cc_cpu_s", "c2_bytes_s")}
    metrics = (("cc_cpu_cores", "cc_cpu_s"), *((col, "c2_bytes_s") for col, _ in C2_COLS),
               ("c2_Bps_window", "c2_bytes_s"), ("c2_nonattacker_Bps_window", "c2_bytes_s"))

    def stat(v):
        v = [x for x in v if x is not None]
        return {"n": len(v), "median": float(np.median(v)) if v else None, "p90": p90(v)}
    by_arm = {}
    for arm in sorted({r["arm"] for r in rows}, key=lambda a: (ARMS.index(a) if a in ARMS else 99, str(a))):
        g = [r for r in rows if r["arm"] == arm]
        by_arm[arm] = {}
        for col, bk in metrics:
            e = {"absolute": stat([r[col] for r in g])}
            if arm != "none":
                ex = stat([r[col] - none[r["block"]][col] for r in g if r[col] is not None
                           and r["block"] in none and none[r["block"]][col] is not None])
                ex["budget"] = budget[bk]
                ex["median_within_budget"] = None if ex["median"] is None else bool(ex["median"] <= budget[bk])
                ex["p90_within_budget"] = None if ex["p90"] is None else bool(ex["p90"] <= budget[bk])
                e["mtd_extra_vs_block_none"] = ex
            by_arm[arm][col] = e
    return {"by_arm": by_arm, "budget_physical": budget, "runs_missing_cc_cpu": sum(r["cc_cpu_cores"] is None for r in rows),
            "runs_missing_wifi": sum(r["c2_Bps_span"] is None for r in rows), "pcap_errors": errors,
            "runs_attacker_mac_not_learned": [r["run_id"] for r in rows if r["attacker_mac_learned"] is False],
            "runs_without_attacker_ip": sum(r["attacker_ip"] is None and r["c2_Bps_span"] is not None for r in rows),
            "c2_columns": {"c2_Bps_span": "all frames (budget-baseline basis)",
                           "c2_attacker_Bps_span": "frames with the attacker's IP (IPv4/ARP) or MAC",
                           "c2_nonattacker_Bps_span": "all frames minus attacker frames (MTD-cost measure)",
                           "c2_other_Bps_span": "non-attacker non-IP frames (subset of non-attacker)"},
            "p90_rule": "sorted[int(0.9 n)] (as the §40 budget derivation)", "rows": rows}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("base")
    ap.add_argument("--out", required=True)
    ap.add_argument("--sim-cti", default=str(S40 / "train/fix_mix0.5/merged/multi_mtd_ppo_report.json"))
    ap.add_argument("--sim-nocti", default=str(S40 / "train/fix_mix0.5_noCTI/merged/multi_mtd_ppo_report.json"))
    ap.add_argument("--sim-const", default=str(S40 / "const/multistart_fix_mix0.5.json"))
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--cache", default="")
    ap.add_argument("--phys", default=str(Path(__file__).resolve().parents[1] / "docs" / "s40_phys_budget.json"))
    ap.add_argument("--no-gate", action="store_true", help="skip the label-consistency gate (older run sets only)")
    a = ap.parse_args()
    sel = selected_runs(a.base)
    if a.no_gate:
        gate = "skipped (--no-gate)"
    else:
        probs = label_gate(a.base, sel, a.sim_cti, a.sim_nocti, a.sim_const)
        if probs:
            print(f"s41_analysis: label-consistency gate FAILED ({len(probs)} problems); nothing analysed:",
                  file=sys.stderr)
            for p in probs[:50]:
                print("  " + p, file=sys.stderr)
            raise SystemExit(2)
        gate = f"passed ({len(sel)} runs)"
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    stem = out.with_suffix("")
    shim_p = Path(f"{stem}_sim_shim.json")
    shim_p.write_text(json.dumps(sim_shim(a.sim_cti, a.sim_nocti, a.sim_const), indent=1))
    s33_out = Path(f"{stem}_s33.json")
    s33_res = run_s33(a.base, shim_p, s33_out, a.jobs, a.cache or None)
    csv = s33_out.with_suffix(".csv")
    try:
        df = pd.read_csv(csv)
    except (FileNotFoundError, pd.errors.EmptyDataError):
        df = pd.DataFrame()
    prim, holm_meta = primary_contrasts(df, s33_res)
    res = {"section": "EVAL_CRITERIA §41", "base": str(a.base), "arms": ARMS,
           "arms_present": sorted(df.arm.unique().tolist()) if len(df) else [],
           "s33_output": str(s33_out), "sim_shim": str(shim_p),
           "label_gate": gate, "primary": prim, "holm": holm_meta, "latency": latency(sel),
           "resources": resources(a.base, sel, json.loads(Path(a.phys).read_text()), a.jobs),
           "s33": s33_res}
    out.write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps({k: res[k] for k in ("arms_present", "primary", "holm")}, indent=1, default=float))
    print(json.dumps(res["latency"]["overall"], indent=1))
    print(json.dumps({"label_gate": gate, "resources": {k: v for k, v in res["resources"].items() if k != "rows"}},
                     indent=1))


if __name__ == "__main__":
    main()
