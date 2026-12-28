#!/usr/bin/env python3
"""Log analysis of the stage experiment: one row per run, the checks of the implementation, the hypotheses of
tifs/hypotheses.py and the payoff table of the game.

  stage_report.py DIR [--jobs 4] [--check-only]   DIR/report.json and a summary on stdout
  stage_report.py --design                        the table of docs/EXPERIMENT_DESIGN.md

--check-only leaves out hypotheses and game: for the one-hour implementation check, which compares no defences.
DIR holds <arm>/b<block>/{meta.json,wifi.pcap}, written by mtd/stage_run.py or mtd/closed_loop_rate.py.
"""
import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
from stage_metrics import block_bootstrap_diff, run_measures  # noqa: E402
from tifs.config import HEARTBEAT_HZ  # noqa: E402
from tifs.game import exploitability, optimal_commitment  # noqa: E402
from tifs.hypotheses import HYPOTHESES, MIN_SHARE, Hypothesis  # noqa: E402
from tifs.metrics import network as net  # noqa: E402
from tifs.metrics.resilience import performance_curve  # noqa: E402


MOVE_RATE = {"ip_shuffle", "mav_port_hop", "web_port_hop", "fc_stream_div", "web_cred_rot"}      # moves per second
BUDGET = json.loads((ROOT / "docs/s40_phys_budget.json").read_text())["budgets"]
RESOURCES = ("cc_cpu_s", "c2_bytes_s")                                  # what the runner measures of the four


# ---- one run
def arm_name(meta: Dict) -> str:
    level = (meta.get("attacker") or {}).get("level")
    return meta["arm"] if "_L" in meta["arm"] or meta["arm"].endswith("_idle") or level is None else f"{meta['arm']}_L{level}"


def equal_time_resilience(curve, on_time, a: int, T: int) -> Dict:
    """R = Q averaged over T seconds from second a, and the share of that time with a heartbeat on time.  A run whose
    attacker finished early was stopped then: for the rest the link counts as up and the mission keeps its last state.

    c2_on_time is separate from Q_c2 because the delivery part of Q_c2 also falls when no packet is lost: ArduPilot
    sends its telemetry more slowly while it answers a parameter list (130 -> 82 packets/s for 35 s, 2026-12-28), and
    replies addressed to another station leave gaps in the sequence numbers the GCS sees."""
    h, ok = curve.iloc[a:a + T], np.asarray(on_time)[a:a + T]
    rest = T - len(h)
    q_end = float(h.q_int.iloc[-1]) if len(h) else 1.0
    return {"R": round((float(h.Q.sum()) + rest * q_end) / T, 4),
            "c2_on_time": round((float(ok.sum()) + rest) / T, 5)}


def link_measures(run_dir: Path, meta: Dict) -> Dict:
    pk, mav = net.read_capture(run_dir / "wifi.pcap", "wifi")
    c2 = net.fc_c2_stream(mav)
    if c2.empty or not meta.get("t_attack_start"):
        return {"R": None, "c2_on_time": None, "hb_gap_max_s": None}
    ls, t0 = net.seq_loss(c2), meta["t_capture_start"]
    series = net.per_second(pk, c2, net.transit_series(c2), ls, t0, int(meta["t_capture_end"] - t0))
    a, b = int(meta["t_attack_start"] - t0), int(meta["t_attack_end"] - t0)
    T = int(meta["window_s"])
    # nothing after the attack: the defence is taken down there, which is not part of the run
    end = min(b, a + T)
    on_time = (series.hb_age_s <= 1.5 / HEARTBEAT_HZ).to_numpy()[:end]
    r = equal_time_resilience(performance_curve(series, meta).iloc[:end], on_time, a, T)
    hb = c2[(c2.msg == "HEARTBEAT") & (c2.t >= t0 + a) & (c2.t <= t0 + b)].t.to_numpy()
    return r | {"hb_gap_max_s": round(float(np.diff(hb).max()), 2) if len(hb) > 1 else None}


def run_row(meta_file: str) -> Dict:
    f = Path(meta_file)
    meta = json.loads(f.read_text())
    probes = [p for p in meta.get("member_probes", [])
              if (meta.get("t_attack_start") or 0) <= p["t"] <= (meta.get("t_attack_end") or 0)]
    ok = lambda k: round(sum(bool(p.get(k)) for p in probes) / len(probes), 4) if probes else None  # noqa: E731
    row = {"file": str(f), "arm": arm_name(meta), "block": meta.get("block"), "scenario": meta["scenario"],
           "stack": meta.get("stack"), "valid": bool(meta.get("valid_run")),
           "error": meta.get("error") or meta.get("mtd_error"), "ended": (meta.get("attacker") or {}).get("ended"),
           "window_s": meta["window_s"], "member_mav_ok": ok("mav_tcp"), "member_web_ok": ok("web"),
           "n_member_probes": len(probes),
           "mtd_events": dict(Counter(f"{e['mech']}:{e['what']}" for e in meta.get("mtd_actions", [])))}
    if not row["valid"]:
        return row
    rec = meta["attacker"]
    row.update(attack_s=round(rec["t_end"] - rec["t_start"], 1), harness_s=rec.get("harness_s"),
               **(meta.get("resources") or {}),
               moves=dict(Counter(m["mech"] for m in meta.get("moves", []))),
               move_time_s=round(rec["t_end"] - meta["t_capture_start"] - (rec.get("harness_s") or 0.0), 1),
               rates={m: v for m, v in (meta.get("setting") or {}).items() if m in MOVE_RATE},
               rescans=[[x["mode"], round(x["t_end"] - x["t_start"], 1)] for x in rec.get("rescans", [])])
    if meta["steps"]:
        row.update(run_measures(meta))
    return row | link_measures(f.parent, meta)


# ---- the hypotheses
def cells(rows: List[Dict]) -> Dict:
    """(scenario, block) -> arm -> row of the valid runs"""
    out = defaultdict(dict)
    for r in rows:
        if not r["valid"]:
            continue
        if r["block"] is None or r["block"] < 0:
            raise ValueError(f"run without a block: {r.get('file')}")
        c = out[r["scenario"], r["block"]]
        if r["arm"] in c:
            raise ValueError(f"two valid runs of {r['arm']} in block {r['block']}: {r.get('file')}")
        c[r["arm"]] = r
    blocks = [b for _, b in out]
    if len(blocks) != len(set(blocks)):
        raise ValueError("one block number with two scenarios: these runs do not belong to one campaign")
    return out


def pairs(rows: List[Dict], a: str, b: str, measure: str):
    p = [(c[a][measure], c[b][measure]) for c in cells(rows).values()
         if a in c and b in c and c[a].get(measure) is not None and c[b].get(measure) is not None]
    return np.array([x for x, _ in p]), np.array([y for _, y in p])


def extra_cost(rows: List[Dict], arm: str) -> Dict[str, Optional[float]]:
    """mean use of each resource above the same blocks without MTD, over the attack time"""
    none = "none_idle" if arm.endswith("_idle") else "none_L" + arm.rsplit("_L", 1)[1]
    out = {}
    for k in RESOURCES:
        x, y = pairs(rows, arm, none, k)
        out[k] = round(float((x - y).mean()), 4) if len(x) else None
    return out


def decide(h: Hypothesis, rows: List[Dict], blocks: Optional[int] = None) -> Dict:
    """blocks: the number planned for this campaign (default: the registered one)"""
    need, out, broken = math.ceil(MIN_SHARE * (blocks or h.blocks)), [], []
    for a, b in h.contrasts:
        d = block_bootstrap_diff(*pairs(rows, a, b, h.measure), level=h.ci_level)
        out.append({"contrast": f"{a} - {b}", **d})
    arm = h.defended_arm
    for k, low in h.floors:
        v = [r[k] for r in rows if r["valid"] and r["arm"] == arm and r.get(k) is not None]
        if not v or np.mean(v) < low:
            broken.append(f"{k} of {arm} is {np.mean(v) if v else None}, below {low}")
    cost = extra_cost(rows, arm) if h.within_budget else {}
    broken += [f"{k} of {arm} is {v}, limit {BUDGET[k]}" for k, v in cost.items() if v is None or v > BUDGET[k]]
    if any(c["n"] < need for c in out):
        verdict = "not enough blocks"
    elif broken:
        verdict = "void"
    elif all(c["ci"][0] > h.margin for c in out):
        verdict = "confirmed"
    elif any(c["ci"][1] < -abs(h.margin) for c in out):
        verdict = "reversed"
    else:
        verdict = "not confirmed"
    return {"id": h.id, "measure": h.measure, "margin": h.margin, "ci_level": h.ci_level, "verdict": verdict,
            "broken": broken, "extra_cost": cost, "contrasts": out, "by_scenario": by_scenario(h, rows)}


def by_scenario(h: Hypothesis, rows: List[Dict]) -> Dict:
    """mean paired difference per attack goal, and over all goals but SC6: once the password has changed SC6 cannot get
    past the login, so its share of an effect belongs to the password"""
    names = sorted({r["scenario"] for r in rows if r["valid"]})
    sets = {n: [r for r in rows if r["scenario"] == n] for n in names}
    sets["without SC6"] = [r for r in rows if not r["scenario"].startswith("SC6")]
    out = {}
    for n, rs in sets.items():
        d = [np.subtract(*pairs(rs, a, b, h.measure)) for a, b in h.contrasts]
        out[n] = [round(float(x.mean()), 4) if len(x) else None for x in d]
    return out


# ---- the gates of docs/EXPERIMENT_DESIGN.md
def gates(rows: List[Dict]) -> Dict:
    """{gate: {"pass": True | False | None (no such runs), ...}}"""
    ok = [r for r in rows if r["valid"]]
    none = [r for r in ok if r["arm"] == "none_L4"]
    out = {"G1": {"pass": None}, "G2": {"pass": None}, "G3": {"pass": None}}
    if none:
        done = sum(r["ended"] == "path_done" and r["depth"] == 1 for r in none) / len(none)
        out["G1"] = {"pass": done >= .9, "share_of_paths_finished_without_mtd": round(done, 3)}
    seen, expected, counted = Counter(), Counter(), set()
    for r in ok:
        for m, rate in (r.get("rates") or {}).items():
            if (r["block"], m) in counted:            # the arms of a block share the seed of the move clock
                continue
            counted.add((r["block"], m))
            seen[m] += (r.get("moves") or {}).get(m, 0)
            expected[m] += rate * r["move_time_s"]
    if expected:
        # counts of a Poisson clock: within 4 standard deviations of rate x time over all runs
        off = {m: [seen[m], round(e, 1)] for m, e in expected.items() if abs(seen[m] - e) > 4 * math.sqrt(e) + 1}
        out["G2"] = {"pass": not off, "moves_seen_expected": {m: [seen[m], round(e, 1)] for m, e in expected.items()}}
    quiet = [r for r in ok if r["arm"].startswith("none_")]
    if quiet:
        v = {k: round(float(np.mean([r[k] for r in quiet if r.get(k) is not None])), 5)
             for k in ("c2_on_time", "member_mav_ok", "member_web_ok")}
        out["G3"] = {"pass": min(v.values()) >= .998, **v}
    n, bad = Counter(r["arm"] for r in rows), Counter(r["arm"] for r in rows if not r["valid"])
    share = {a: round(bad[a] / n[a], 3) for a in n}
    out["G4"] = {"pass": max(share.values(), default=0) <= .05, "invalid_share": {a: v for a, v in share.items() if v}}
    fixed = [r for r in ok if r["arm"] == "constant_L4"]
    out["G5"] = {"pass": sum(r["deepest_stage"] in (None, "RECON") for r in fixed) < .9 * len(fixed) if fixed else None}
    return out


def independence_gap(rows: List[Dict], none="none_L4", a="ports_L4", b="decoys_L4", both="ports_decoys_L4",
                     n_boot=10000, seed=2026) -> Optional[Dict]:
    """How far the pair is from independent mechanisms.  With pass ratios r_x = P_x / P_none, the noisy-OR of eq. 2 says
    r_both = r_a r_b; gap = r_both - r_a r_b on block means (bootstrap over blocks).  Below 0: together stronger.  The
    pair is more than the two alone: the decoy places change with every hop and the published port becomes a decoy."""
    m = np.array([[c[x]["progress"] for x in (none, a, b, both)] for c in cells(rows).values()
                  if {none, a, b, both} <= set(c)])
    if len(m) < 2 or m[:, 0].mean() == 0:
        return None
    f = lambda q: q[..., 3] / q[..., 0] - q[..., 1] * q[..., 2] / q[..., 0] ** 2  # noqa: E731
    idx = np.random.default_rng(seed).integers(0, len(m), (n_boot, len(m)))
    lo, hi = np.percentile(f(m[idx].mean(axis=1)), (2.5, 97.5))
    return {"n": len(m), "gap": round(float(f(m.mean(axis=0))), 4), "ci": [round(float(lo), 4), round(float(hi), 4)]}


def game_table(rows: List[Dict], n_boot=200, seed=2026) -> Dict:
    """payoffs P[goal][defence][level] on the cells that were measured for every goal, the solved game under the
    measured resource limits, and a bootstrap over blocks within each goal"""
    c = cells([r for r in rows if "_L" in r["arm"] and r.get("progress") is not None])
    K = sorted({k for k, _ in c})
    groups = {k: [v for (k2, _), v in c.items() if k2 == k] for k in K}
    everywhere = [a for a in sorted({a for v in c.values() for a in v}) if all(any(a in v for v in groups[k]) for k in K)]
    levels = defaultdict(set)
    for a in everywhere:
        d, lv = a.rsplit("_L", 1)
        levels[int(lv)].add(d)
    A = sorted(v for v in levels if len(levels[v]) >= 2)
    D = sorted(set.intersection(*(levels[v] for v in A))) if A else []
    if len(A) < 2 or len(D) < 2:
        return {"solved": False, "reason": "needs two defences and two attacker levels measured for every goal"}
    cost = np.array([[np.mean([x for x in (extra_cost(rows, f"{d}_L{v}")[k] for v in A) if x is not None] or [np.nan])
                      for k in RESOURCES] for d in D])
    limits = {} if np.isnan(cost).any() else {"cost": cost, "budget": [BUDGET[k] for k in RESOURCES]}
    prior = np.full(len(K), 1 / len(K))

    def solve(pick):
        P = np.array([[[np.mean([v[f"{d}_L{a}"]["progress"] for v in pick[k] if f"{d}_L{a}" in v] or [np.nan])
                        for a in A] for d in D] for k in K])
        if np.isnan(P).any():
            return None
        g = optimal_commitment(P, prior, **limits)
        return (P, g, [exploitability(P, prior, i, **limits) for i in range(len(D))]) if g["feasible"] else None

    whole = solve(groups)
    if whole is None:
        return {"solved": False, "reason": "no mix of these settings keeps the resource limits"}
    P, g, eps = whole
    rng, boots = np.random.default_rng(seed), []
    for _ in range(n_boot):
        x = solve({k: [groups[k][i] for i in rng.integers(0, len(groups[k]), len(groups[k]))] for k in K})
        if x is not None:
            boots.append([x[1]["value"], *x[2]])
    ci = np.percentile(np.array(boots), (2.5, 97.5), axis=0).round(4).T.tolist()
    return {"solved": True, "types": K, "defences": D, "levels": A, "payoff": P.round(4).tolist(),
            "limits_applied": bool(limits), "extra_cost": cost.round(4).tolist(),
            "mix": dict(zip(D, np.round(g["mix"], 3).tolist())), "value": [round(g["value"], 4), ci[0]],
            "exploitability": {d: [round(e, 4), x] for d, e, x in zip(D, eps, ci[1:])}}


def rescan_times(rows: List[Dict]) -> Dict:
    """how long the attacker needed to look again, per kind of scan: n, median, 90 %, longest"""
    t = defaultdict(list)
    for r in rows:
        for mode, s in r.get("rescans") or []:
            t[mode].append(s)
    return {m: [len(v), *(round(float(np.percentile(v, q)), 1) for q in (50, 90, 100))] for m, v in t.items()}


# ---- text
def summary(rows: List[Dict]) -> str:
    out = [f"runs {len(rows)}, valid {sum(r['valid'] for r in rows)}"]
    out += [f"  INVALID {r['arm']} b{r['block']}: {r['error'] or r['ended']}" for r in rows if not r["valid"]]
    out.append(f"{'arm':18s} n  progress  deepest stage        decoy s  rescans  stale/att  C2 ok   hb gap  member mav/web  CPU    C2 B/s")
    for arm in sorted({r["arm"] for r in rows}):
        rs = [r for r in rows if r["arm"] == arm and r["valid"]]
        if not rs:
            continue
        mean = lambda k: np.mean([r[k] for r in rs if r.get(k) is not None] or [np.nan])  # noqa: E731
        deep = Counter(r.get("deepest_stage") for r in rs)
        out.append(f"{arm:18s} {len(rs)}  {mean('progress'):.3f}     {' '.join(f'{k}:{v}' for k, v in deep.items()):20s} "
                   f"{mean('t_on_decoys_s'):6.1f}  {mean('rediscoveries'):5.1f}   "
                   f"{sum(r.get('stale_attempts') or 0 for r in rs)}/{sum(r.get('attempts') or 0 for r in rs)}      "
                   f"{mean('c2_on_time'):.4f}  {max((r['hb_gap_max_s'] or 0) for r in rs):4.1f}    "
                   f"{mean('member_mav_ok'):.3f}/{mean('member_web_ok'):.3f}  "
                   f"{mean('cc_cpu_s'):.3f}  {mean('c2_bytes_s'):7.0f}")
    return "\n".join(out)


def design_table() -> str:
    """the Markdown between the markers of docs/EXPERIMENT_DESIGN.md"""
    out = []
    for h in HYPOTHESES:
        rule = " and ".join(f"`{a}` - `{b}`" for a, b in h.contrasts)
        out += [f"### {h.id} (rank {h.rank}{'' if h.primary else ', secondary'}). {h.claim}", "",
                "| | |", "|---|---|",
                f"| Why we expect it | {h.why} |", f"| Reviewer comment | {h.reviewer} |",
                f"| Runs | {', '.join(f'`{a}`' for a in h.arms)}; {h.blocks} paired blocks |",
                f"| Measure | `{h.measure}`, from meta.json fields {', '.join(f'`{f}`' for f in h.fields)} |",
                f"| Confirmed when | the {100 * h.ci_level:g} % interval of {rule} is above {h.margin:g}"
                + "".join(f"; mean `{k}` of `{h.defended_arm}` is at least {v:g}" for k, v in h.floors)
                + (f"; `{h.defended_arm}` keeps the limits for {' and '.join(RESOURCES)}" if h.within_budget else "") + " |",
                f"| Data come from | `{h.producer}` |", f"| Decided by | `{h.analysis}` |",
                f"| Guarded by | {', '.join(f'`{g}`' for g in h.guards)} |",
                f"| If not confirmed, the paper says | {h.if_not} |",
                f"| Missing | {'; '.join(h.missing) or 'nothing'} |", ""]
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dir", type=Path, nargs="?")
    ap.add_argument("--design", action="store_true")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--blocks", type=int, help="planned blocks, when the number was raised after the interim look")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    if a.design:
        print(design_table())
        return
    files = sorted(str(f) for f in a.dir.rglob("meta.json"))
    with ProcessPoolExecutor(a.jobs) as ex:
        rows = list(ex.map(run_row, files))
    res = {"rows": rows, "gates": gates(rows), "rescan_times": rescan_times(rows)}
    print(summary(rows))
    print(json.dumps({k: res[k] for k in ("gates", "rescan_times")}, indent=1))
    if not a.check_only:
        res.update(hypotheses=[decide(h, rows, a.blocks) for h in HYPOTHESES], independence_gap=independence_gap(rows),
                   game=game_table(rows))
        print(json.dumps({k: res[k] for k in ("hypotheses", "independence_gap", "game")}, indent=1))
    (a.dir / "report.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
