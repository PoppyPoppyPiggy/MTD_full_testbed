"""Per-stage attack-evasion measures from closed-loop run records (meta.json of mtd/closed_loop_rate.py).

Why: R_600 (tifs/metrics/resilience.py) is close to binary, because q_integrity drops to 0 at the first vehicle
change.  These measures show where along the kill chain MTD stopped, delayed or misled the attacker.  They are
computed from fields the runner already writes, so old runs can be re-analysed (label such results exploratory:
the measures were chosen after those results were seen).

Per run (attack clock: t=0 at the first step's start):
  steps_total            steps in the scenario path
  chain_progress         leading steps achieved in path order (the attacker goes on after a failed step, so this
                         is the kill-chain depth reached without a gap)
  steps_achieved         steps achieved anywhere in the path
  deepest_stage          highest ATT&CK-style stage (taxonomy.STAGES) among achieved steps, or None
  t_stage[stage]         seconds to the first achieved step of each stage (None if never)
  t_last_progress        seconds to the last achieved step (None if none)
  t_attack_end           seconds to the end of the last step
  attempts               all attempts (A2 retries included; re-discovery scans counted separately)
  wasted_attempts        attempts that did not achieve their effect
  deceived_attempts      attempts whose tool talked to a decoy (st["deceived"], final attempt of each step)
  rediscoveries          re-scans forced by a target that looked moved (a2 decision retry:rediscover_moved_target)
  wasted_time_share      share of attacker tool time spent in attempts that did not achieve their effect
  stale_attempts         attempts whose attacker_endpoints differ from the true endpoints in force at their start
                         (only when meta["endpoint_timeline"] is present: [{"t": epoch, "endpoints": {...}}])
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.config import CC_WIFI_IP  # noqa: E402
from tifs.metrics.progress import attack_progress, knowledge_validity  # noqa: E402
from tifs.taxonomy import STAGES  # noqa: E402

ATTACK_STAGES = [s for s in STAGES if s != "BENIGN"]
STAGE_RANK = {s: i for i, s in enumerate(ATTACK_STAGES)}


def _attempt_records(st: Dict) -> List[Dict]:
    """All attempts of one step, in time order: earlier A2 attempts, then the kept (last) record."""
    before = (st.get("a2") or st.get("seeker") or {}).get("attempts_before_last") or []
    last = {k: st.get(k) for k in ("t_start", "t_end", "status", "achieved", "attacker_endpoints")}
    last["deceived"] = bool(st.get("deceived", False))
    return [{"deceived": None} | dict(a) for a in before] + [last]


def _true_endpoints_at(timeline: List[Dict], t: float) -> Optional[Dict]:
    cur = None
    for e in timeline:
        if e["t"] <= t:
            cur = e["endpoints"]
        else:
            break
    return cur


def _pairs(known: Dict, true: Dict) -> List[tuple]:
    """(used, true) endpoint pairs.  The runner's timeline names services (mavlink, web), the attack tools their
    environment variables (ATT_ROUTER = tcp:host:port, ATT_WEB = http://host:port/login)."""
    if "mavlink" not in true:
        return [(str(known[k]), {str(true[k])}) for k in true if k in known]
    ips = {true.get("ip"), true.get("wifi_ip") or CC_WIFI_IP}
    out = []
    for var, service in (("ATT_ROUTER", "mavlink"), ("ATT_WEB", "web")):
        if known.get(var):
            used = str(known[var]).split("//")[-1].removeprefix("tcp:").split("/")[0]
            out.append((used, {f"{ip}:{true[service]}" for ip in ips}))
    return out


def _stale(known: Optional[Dict], true: Optional[Dict]) -> Optional[bool]:
    if not known or not true:
        return None
    pairs = _pairs(known, true)
    return any(used not in ok for used, ok in pairs) if pairs else None


def run_measures(meta: Dict) -> Dict:
    steps = meta.get("steps") or []
    out: Dict = {"steps_total": len(meta.get("path") or steps)}     # a run that ran out of time has fewer steps
    if not steps:
        return out | {"chain_progress": 0, "steps_achieved": 0, "deepest_stage": None, "t_stage": {},
                      "t_last_progress": None, "t_attack_end": None, "attempts": 0, "wasted_attempts": 0,
                      "deceived_attempts": 0, "rediscoveries": 0, "wasted_time_share": None, "stale_attempts": None}
    t0 = float(steps[0]["t_start"])
    chain = 0
    for st in steps:
        if st.get("achieved"):
            chain += 1
        else:
            break
    achieved = [st for st in steps if st.get("achieved")]
    t_stage: Dict[str, Optional[float]] = {s: None for s in ATTACK_STAGES}
    for st in achieved:
        s = st.get("stage")
        if s in t_stage and t_stage[s] is None:
            t_stage[s] = round(float(st["t_end"]) - t0, 2)
    deepest = max((st["stage"] for st in achieved if st.get("stage") in STAGE_RANK),
                  key=lambda s: STAGE_RANK[s], default=None)
    timeline = sorted(meta.get("endpoint_timeline") or [], key=lambda e: e["t"])
    n_att = n_waste = n_dec = n_redisc = 0
    t_tool = t_waste = 0.0
    n_stale, n_stale_known = 0, 0
    for st in steps:
        decisions = (st.get("a2") or {}).get("decisions") or []
        n_redisc += sum(1 for d in decisions if d.get("reason") == "retry:rediscover_moved_target")
        for a in _attempt_records(st):
            n_att += 1
            dt = max(0.0, float(a.get("t_end") or 0) - float(a.get("t_start") or 0))
            t_tool += dt
            if not a.get("achieved"):
                n_waste += 1
                t_waste += dt
            if a.get("deceived"):
                n_dec += 1
            if timeline and a.get("t_start") is not None:
                s = _stale(a.get("attacker_endpoints"), _true_endpoints_at(timeline, float(a["t_start"])))
                if s is not None:
                    n_stale_known += 1
                    n_stale += int(s)
    out.update({
        "chain_progress": chain,
        "steps_achieved": len(achieved),
        "deepest_stage": deepest,
        "t_stage": t_stage,
        "t_last_progress": round(max(float(st["t_end"]) for st in achieved) - t0, 2) if achieved else None,
        "t_attack_end": round(float(steps[-1]["t_end"]) - t0, 2),
        "attempts": n_att,
        "wasted_attempts": n_waste,
        "deceived_attempts": n_dec,
        "rediscoveries": n_redisc,
        "wasted_time_share": round(t_waste / t_tool, 4) if t_tool > 0 else None,
        "stale_attempts": n_stale if n_stale_known else None,
    })
    rec = meta.get("attacker") or {}
    if rec.get("profile") == "seeker":             # equal attack time for every arm: tifs/metrics/progress.py
        p, k = attack_progress(meta), knowledge_validity(meta).get("mavlink") or {}
        # a step that ends after the window does not count as reached
        out.update(progress=p["progress"], depth=p["depth"], rediscoveries=p["rescans"],
                   chain_progress=p["steps_done"], deepest_stage=p["deepest_stage"],
                   t_stage={s: p["time_to_stage"].get(s) for s in ATTACK_STAGES}, t_last_progress=p["t_last_progress_s"],
                   t_on_decoys_s=p["t_on_decoys_s"], deceived_attempts=p["decoy_attempts"], share_right=k.get("share_right"))
    return out


def block_bootstrap_diff(a: np.ndarray, b: np.ndarray, n_boot: int = 10000, seed: int = 2026,
                         level: float = 0.95) -> Dict:
    """Paired (same block) mean difference a-b with a percentile CI (95% unless level says otherwise)."""
    d = np.asarray(a, float) - np.asarray(b, float)
    d = d[~np.isnan(d)]
    if d.size == 0:
        return {"n": 0, "mean": None, "ci": [None, None]}
    rng = np.random.default_rng(seed)
    boots = d[rng.integers(0, d.size, (n_boot, d.size))].mean(axis=1)
    return {"n": int(d.size), "mean": round(float(d.mean()), 4),
            "ci": [round(float(np.quantile(boots, q)), 4) for q in ((1 - level) / 2, (1 + level) / 2)]}


def survival(times: Iterable[Optional[float]], horizon: float, grid: Iterable[float]) -> Dict:
    """Share of runs that have NOT reached the stage by t (None = never within the horizon), and RMST."""
    t = np.array([horizon if x is None else min(float(x), horizon) for x in times], float)
    reached = np.array([x is not None and float(x) <= horizon for x in times])
    g = list(grid)
    s = [round(float(1.0 - np.mean(reached & (t <= gi))), 4) for gi in g]
    return {"grid": g, "survival": s, "rmst": round(float(np.mean(t)), 2)}


def load_runs(root: Path) -> List[Dict]:
    """Every meta.json under root; arm and block are read from the record (meta['arm'], meta['block'])
    or from the path .../<arm>/b<block>/meta.json."""
    runs = []
    for f in sorted(root.rglob("meta.json")):
        m = json.loads(f.read_text())
        arm = m.get("arm") or f.parent.parent.name
        blk = m.get("block")
        if blk is None:
            name = f.parent.name
            blk = int(name[1:]) if name[:1] == "b" and name[1:].isdigit() else name
        runs.append({"path": str(f), "arm": arm, "block": blk, "valid": m.get("valid_run", True),
                     "attacker": m.get("attacker_type"), "m": run_measures(m)})
    return runs


SCALARS = ("progress", "depth", "t_on_decoys_s", "share_right", "chain_progress", "steps_achieved", "attempts",
           "wasted_attempts", "deceived_attempts", "rediscoveries", "wasted_time_share")


def summarise(runs: List[Dict], horizon: float = 600.0, ref_arm: Optional[str] = None) -> Dict:
    runs = [r for r in runs if r["valid"]]
    arms = sorted({r["arm"] for r in runs})
    grid = [30, 60, 120, 180, 300, 450, 600]
    out: Dict = {"n_runs": len(runs), "arms": {}}
    for arm in arms:
        rs = [r for r in runs if r["arm"] == arm]
        a = {"n": len(rs)}
        for k in SCALARS:
            v = [r["m"].get(k) for r in rs if r["m"].get(k) is not None]
            a[k] = round(float(np.mean(v)), 4) if v else None
        a["deepest_stage"] = {s: sum(1 for r in rs if r["m"].get("deepest_stage") == s) for s in ATTACK_STAGES}
        a["deepest_stage"]["none"] = sum(1 for r in rs if r["m"].get("deepest_stage") is None)
        a["time_to_stage"] = {s: survival([r["m"]["t_stage"].get(s) if r["m"].get("t_stage") else None
                                           for r in rs], horizon, grid) for s in ATTACK_STAGES}
        lp = [r["m"]["t_last_progress"] for r in rs if r["m"].get("t_last_progress") is not None]
        ae = [r["m"]["t_attack_end"] for r in rs if r["m"].get("t_attack_end") is not None]
        a["t_last_progress_q"] = [round(float(np.percentile(lp, q)), 1) for q in (50, 90, 100)] if lp else None
        a["t_attack_end_q"] = [round(float(np.percentile(ae, q)), 1) for q in (50, 90, 100)] if ae else None
        out["arms"][arm] = a
    if ref_arm and ref_arm in arms:
        out["paired_vs_" + ref_arm] = {}
        ref = {r["block"]: r for r in runs if r["arm"] == ref_arm}
        for arm in arms:
            if arm == ref_arm:
                continue
            pair = [(r, ref[r["block"]]) for r in runs if r["arm"] == arm and r["block"] in ref]
            out["paired_vs_" + ref_arm][arm] = {
                k: block_bootstrap_diff(np.array([p[0]["m"].get(k, np.nan) if p[0]["m"].get(k) is not None
                                                  else np.nan for p in pair]),
                                        np.array([p[1]["m"].get(k, np.nan) if p[1]["m"].get(k) is not None
                                                  else np.nan for p in pair]))
                for k in SCALARS}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("root", type=Path, help="directory holding <arm>/b<block>/meta.json run records")
    ap.add_argument("--ref-arm", default=None, help="arm for paired block differences (e.g. constant)")
    ap.add_argument("--horizon", type=float, default=600.0)
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    runs = load_runs(a.root)
    res = {"per_run": [{k: r[k] for k in ("path", "arm", "block", "valid", "attacker")} | r["m"] for r in runs],
           "summary": summarise(runs, a.horizon, a.ref_arm)}
    txt = json.dumps(res, indent=1)
    if a.out:
        a.out.write_text(txt)
    else:
        print(json.dumps(res["summary"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
