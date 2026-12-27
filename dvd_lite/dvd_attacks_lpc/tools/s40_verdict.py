#!/usr/bin/env python3
"""
EVAL_CRITERIA §40 verdict (registered 2026-12-26 17:1x KST, before the §40 results): the §20 rule on held-out R.

Primary, per arm (fix_mix0.5 = the paper arm; fix_mix0.5_noCTI, reg_mix0.5, reg_mix0.5_noCTI reported alongside):
  the selected PPO seed (report["ppo"]["1.0"]["selected_median"]) against
    (a) the §40 multi-start constant winner (runs/s40/const/multistart_<arm>.json, tools/const_multistart.py) and
    (b) myopic (report["baselines"]["myopic_rate_f1.0"]["myopic_rate"]).
  Paired mean dR on the held-out episodes (common random numbers, same (run, rep) order), trajectory-cluster
  bootstrap, Holm over the two comparisons -- exactly the §20 computation of the merged report:
    mm.paired_R (PR 4 mtd/multi_mtd_ppo.py:1323, 5000 resamples, seed 0, clusters = run_ep; two-sided cluster p and
    97.5 % cluster interval), mm.paired for the breach difference (:1292, its 95 % cluster interval), mm.holm (:1342);
    the per-comparison checks are tools/rate_decision.py judge() (:28): p_holm < 0.05 and 97.5 % cluster lower bound
    > 0, dR >= 0.01, breach-difference 95 % cluster upper bound <= +0.02; feasibility here needs BOTH policies
    feasible on the held-out runs (§40: "두 정책 모두 예산 안"), where judge() had the PPO only.
  Claim "PPO raises R under the physical budget" iff both comparisons pass; else "not confirmed".
Secondary: held-out member breach difference (episodes of type member_active), flow-level bootstrap 95 % CI:
  mm.cluster_boot (:1311) with the episode's flow (mm.run_scenario of its run) as the cluster, 5000, seed 2026.
Also: per policy overall / member / outsider breach and R; realised resource use in physical units (normalised use
  x the physical budget vector: phys_budget.py replaces env.scale by that vector, so evaluate()'s use is use_k /
  B_k, phys_budget.py:24-46); feasibility against the registered budgets (evaluate()'s flags, tolerance 2 % of each
  budget) and, as sensitivity, the SiK C2 budget 1,315 B/s and the legit 99 % budget 0.01 (§40 limits (3), (4));
  held-out run counts per type; the ASSUMPTION_REGISTER 7 auxiliary (member breach and R on the flows a no-MTD
  member reaches, no_mtd held-out member breach > 0 per flow).

Why a re-evaluation is needed, and the minimal one.  The paired test needs per-episode R AND breach of both policies
on the same episodes.  The re-evaluation is needed for the multi-start winner: const_multistart.py keeps aggregates
only (:91).  The PPO's per-episode vectors are stored (the merged report's heldout_eval has R_ep / run_ep / type_ep
but drops breach_ep, multi_mtd_ppo.py:2045; the seed's .pt keeps the full greedy evaluation incl. breach_ep), and
myopic and no_mtd keep everything.  The worker re-evaluates the PPO too, only as a reproduction check of the rebuilt
env (R, breach, run order and R_ep against the report; breach_ep exactly against the .pt's ev["greedy"]).
So, per arm, one process (--reeval) rebuilds the simulator env exactly as the
arm's seed process (the job's own CODE_DIR / plearn patch / physical-budget JSON and its multi_mtd_ppo arguments
from runs/s40/train/jobs.jsonl, --out redirected to a scratch dir), the same way const_multistart.py does (hook on
rate_policy.train_rate, which receives the built env), and evaluates with mm.evaluate (held-out runs, CRN,
budgets=B): the selected PPO seed (saved net seed<k>/seed_f1.0_s<k>.pt, rate_policy.rate_policy(net, greedy)) and
the winner (rate_policy.constant_rate_policy(rho, static)).  Both evaluations are checked against the stored
values (R to 1e-12, breach exactly, run order) before anything is written; a mismatch stops the worker.  Nothing
is trained and no baseline is re-searched.

usage:
  s40_verdict.py --out PATH [--arms a,b,..]           verdict from the reports + episode files (fast)
  s40_verdict.py --out PATH --reeval [--jobs 4]       first run the missing per-arm re-evaluations (one simulator
                                                      process per arm, nice 10, ~10 min each), then the verdict
  s40_verdict.py --dry-check [--arms ..]              check the inputs of the re-evaluation, print the plan
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
S40 = Path("/home/user/tifs/runs/s40")
STATS_CODE = Path("/home/user/tifs/wt_d35/dvd_lite/dvd_attacks_lpc")   # PR 4 code of the paper arm (stats functions)
ARMS = ["fix_mix0.5", "fix_mix0.5_noCTI", "reg_mix0.5", "reg_mix0.5_noCTI"]
PAPER_ARM = "fix_mix0.5"
FRAC = "1.0"
SIK_C2_BPS = 1315.0            # §40 limit (4); docs/s40_phys_budget.json sensitivity.c2_sik_250kbps
FEAS_TOL = 0.02                # evaluate()'s tolerance (normalised use <= budget + 0.02, i.e. 2 % of each budget)
MEMBER, OUTSIDER = "member_active", "outsider_active"
FLOW_BOOT_SEED, FLOW_BOOT_N = 2026, 5000
COMPARATORS = ("constant_rate", "myopic_rate")   # names as in rate_decision.PRIMARY: (a) multi-start winner, (b) myopic

sys.path.insert(0, str(TOOLS))
import rate_decision  # noqa: E402


def stats_module(code=STATS_CODE):
    """PR 4 multi_mtd_ppo (paired_R, paired, cluster_boot, holm), imported read-only"""
    for p in (str(code), str(code / "mtd")):
        if p not in sys.path:
            sys.path.insert(0, p)
    import multi_mtd_ppo as mm
    return mm


# ----------------------------------------------------------------------------------------------- inputs
def report_path(train_dir, arm):
    return Path(train_dir) / arm / "merged" / "multi_mtd_ppo_report.json"


def seed_job(jobs_file, arm):
    """the arm's seed-0 training job (same env arguments as every seed and as the multi-start search)"""
    for line in Path(jobs_file).read_text().splitlines():
        if line.strip():
            j = json.loads(line)
            if j["name"] == f"{arm}_s0":
                return j
    raise SystemExit(f"no job {arm}_s0 in {jobs_file}")


def worker_argv(job, scratch):
    """multi_mtd_ppo arguments of the seed job with --out moved to a scratch dir (nothing is written to the run)"""
    cmd = job["cmd"]
    argv = list(cmd[cmd.index("--") + 1:])
    argv[argv.index("--out") + 1] = str(scratch)
    return Path(cmd[2]), Path(cmd[3]), Path(cmd[4]), argv


def flow_of_run(run_id):
    """flow (scenario) id from a run id, e.g. 20261216T051843_F01_flight_r0 -> F01 (fallback when the episode file
    has no run -> scenario table)"""
    m = re.search(r"_(SC\d+|F\d+)_", str(run_id))
    return m.group(1) if m else str(run_id)


def phys_vector(resources, phys):
    """the vector phys_budget.install puts into env.scale (phys_budget.vector, budgets x factor, floor 1e-9)"""
    import phys_budget
    return phys_budget.vector(resources, phys)


# ----------------------------------------------------------------------------------------------- re-evaluation
def ep_fields(ev):
    keep = ("R", "breach", "resource_use", "feasible", "feasible_all", "by_type", "mean_intensity",
            "R_ep", "breach_ep", "run_ep", "type_ep")
    return {k: ev.get(k) for k in keep}


def collect(mm, rp, env, B, rep, ms, pt_path, torch_load):
    """inside the hooked process: evaluate the selected PPO seed and the multi-start winner on the held-out runs
    and check both against the stored results"""
    sel = rep["ppo"][FRAC]["selected_median"]
    he = sel["heldout_eval"]
    sv = torch_load(pt_path)
    assert int(sv.get("seed", sel["seed"])) == int(sel["seed"]), (sv.get("seed"), sel["seed"])
    ev_p = mm.evaluate(env, rp.rate_policy(sv["net"], True), budgets=B)
    checks = {"ppo_R_matches_report": abs(ev_p["R"] - he["R"]) < 1e-12,
              "ppo_breach_matches_report": abs(ev_p["breach"] - he["breach"]) < 1e-12,
              "ppo_run_order_matches_report": list(ev_p["run_ep"]) == list(he["run_ep"]),
              "ppo_R_ep_matches_report": bool(np.allclose(ev_p["R_ep"], he["R_ep"], rtol=0, atol=1e-12)),
              # exact per-episode breach against the seed's own stored greedy evaluation
              "ppo_breach_ep_matches_pt": ("breach_ep" in ((sv.get("ev") or {}).get("greedy") or {})
                                           and list(map(int, ev_p["breach_ep"]))
                                           == list(map(int, sv["ev"]["greedy"]["breach_ep"])))}
    out = {"seed": int(sel["seed"]), "ppo": ep_fields(ev_p), "checks": checks,
           "scenario_of_run": {str(g["run_id"].iloc[0]): str(mm.run_scenario(g)) for g in env.test_runs},
           "env_cont": bool(getattr(env, "cont", None))}
    if ms is not None:
        w = ms["winner"]
        mov = [mm.MECHS[i] for i in env.mov]
        rho = [float(w["rho"].get(m, 0.0)) for m in mov]
        lv = np.array([float(w["static"].get(m, 0.0)) for m in mm.MECHS], dtype=float)
        if not env.cont:            # levels mode: const_multistart stores the level indices as floats
            lv = np.rint(lv).astype(int)
        ev_c = mm.evaluate(env, rp.constant_rate_policy(rho, lv), budgets=B)
        wh = w["heldout"]
        checks.update({"winner_R_matches_multistart": abs(ev_c["R"] - wh["R"]) < 1e-12,
                       "winner_breach_matches_multistart": abs(ev_c["breach"] - wh["breach"]) < 1e-12,
                       "winner_run_order_matches_ppo": list(ev_c["run_ep"]) == list(ev_p["run_ep"])})
        out["constant_ms"] = ep_fields(ev_c)
        out["constant_ms"]["start"], out["constant_ms"]["rho"], out["constant_ms"]["static"] = \
            w.get("start"), w.get("rho"), w.get("static")
    bad = [k for k, v in checks.items() if not v]
    if bad:
        raise SystemExit(f"re-evaluation does not reproduce the stored results: {bad}")
    return out


def run_worker(arm, ep_out, train_dir, const_dir):
    job = seed_job(Path(train_dir) / "jobs.jsonl", arm)
    scratch = Path(ep_out).parent / f"_proc_{arm}"
    scratch.mkdir(parents=True, exist_ok=True)
    code, patch_p, phys_p, argv = worker_argv(job, scratch)
    rep = json.loads(report_path(train_dir, arm).read_text())
    seed = rep["ppo"][FRAC]["selected_median"]["seed"]
    pt = Path(train_dir) / arm / f"seed{seed}" / f"seed_f{FRAC}_s{seed}.pt"
    msf = Path(const_dir) / f"multistart_{arm}.json"
    ms = json.loads(msf.read_text()) if msf.exists() else None
    if ms is not None and "winner" not in ms:
        raise SystemExit(f"{msf}: no winner (partial MS_ONLY file?)")
    os.chdir(job.get("cwd") or code)
    sys.path[:0] = [str(code / "mtd"), str(code), str(TOOLS)]
    import torch
    import multi_mtd_ppo as mm
    import phys_budget
    import plearn_patch
    import rate_policy as rp
    plearn_patch.install(rp, mm, json.loads(patch_p.read_text()))
    phys_budget.check_budgets_arg(argv)
    phys_budget.install(mm, json.loads(phys_p.read_text()))

    def probe(env, B, **kw):
        B = np.atleast_1d(np.asarray(B, dtype=float))
        res = collect(mm, rp, env, B, rep, ms, pt, lambda p: torch.load(p, weights_only=False))
        res.update(arm=arm, code=str(code), plearn_patch=str(patch_p), phys_budget=str(phys_p),
                   multistart=str(msf) if ms is not None else None, ppo_pt=str(pt), argv=argv)
        tmp = Path(str(ep_out) + ".tmp")
        tmp.write_text(json.dumps(res, default=float))
        tmp.replace(ep_out)
        raise SystemExit(0)

    rp.train_rate = probe
    sys.argv = ["multi_mtd_ppo.py"] + argv
    try:
        mm.main()
    except SystemExit as e:
        if e.code not in (0, None):
            raise
    if not Path(ep_out).exists():
        raise SystemExit("rate_policy.train_rate was never called: no episode file")


def dry_check(arms, train_dir, const_dir, ep_dir):
    plan = {}
    for arm in arms:
        job = seed_job(Path(train_dir) / "jobs.jsonl", arm)
        code, patch_p, phys_p, argv = worker_argv(job, Path(ep_dir) / f"_proc_{arm}")
        rp_ = report_path(train_dir, arm)
        rep = json.loads(rp_.read_text()) if rp_.exists() else None
        seed = rep["ppo"][FRAC]["selected_median"]["seed"] if rep else None
        pt = Path(train_dir) / arm / f"seed{seed}" / f"seed_f{FRAC}_s{seed}.pt"
        msf = Path(const_dir) / f"multistart_{arm}.json"
        plan[arm] = {"code": str(code), "code_ok": (code / "mtd" / "multi_mtd_ppo.py").exists(),
                     "plearn_patch_ok": patch_p.exists(), "phys_ok": phys_p.exists(), "report_ok": rep is not None,
                     "seed": seed, "ppo_pt_ok": pt.exists(), "multistart_ok": msf.exists(),
                     "multistart_has_winner": msf.exists() and "winner" in json.loads(msf.read_text()),
                     "budgets_arg_ok": "--budgets" in argv and argv[argv.index("--budgets") + 1] == "1.0",
                     "episodes_exist": (Path(ep_dir) / f"{arm}.json").exists(), "argv": " ".join(argv)}
    return plan


def reeval(arms, train_dir, const_dir, ep_dir, jobs, force=False):
    Path(ep_dir).mkdir(parents=True, exist_ok=True)
    todo, rc = [], {}
    for a in arms:
        msf = Path(const_dir) / f"multistart_{a}.json"
        if not msf.exists() or "winner" not in json.loads(msf.read_text()):
            print(f"--reeval: skipping {a}: no multi-start winner ({msf})", flush=True)
            rc[a] = "skipped: no multi-start winner"
        elif force or not (Path(ep_dir) / f"{a}.json").exists():
            todo.append(a)
    procs = []
    for arm in todo:
        while len([p for p in procs if p[1].poll() is None]) >= jobs:
            next(p for p in procs if p[1].poll() is None)[1].wait()
        log = open(Path(ep_dir) / f"{arm}.log", "w")
        cmd = ["nice", "-n", "10", sys.executable, str(Path(__file__).resolve()), "--worker", arm,
               "--train-dir", str(train_dir), "--const-dir", str(const_dir), "--episodes-dir", str(ep_dir)]
        procs.append((arm, subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)))
    for arm, p in procs:
        rc[arm] = p.wait()
    return rc


# ----------------------------------------------------------------------------------------------- verdict
def judge_comparison(c, ppo_feasible, base_feasible):
    """rate_decision.judge's row (the §20 checks) for one comparison, feasibility = both policies feasible"""
    rows, _ = rate_decision.judge({"constant_rate": c}, bool(ppo_feasible and base_feasible))
    row = rows["constant_rate"]
    row["checks"]["ppo_feasible"], row["checks"]["baseline_feasible"] = bool(ppo_feasible), bool(base_feasible)
    return row


def compare(mm, ppo, refs):
    """§20 paired R for the given comparators (dict name -> evaluation with R_ep, breach_ep, run_ep, feasible_all);
    Holm over exactly these comparisons (multi_mtd_ppo.py:2069-2078)"""
    pr = {}
    for nm, ref in refs.items():
        if list(ref["run_ep"]) != list(ppo["run_ep"]):
            raise SystemExit(f"{nm}: held-out episode order differs from the PPO's: not paired")
        c = mm.paired_R(ppo["R_ep"], ref["R_ep"], clusters=ref["run_ep"])
        c["breach_diff"] = mm.paired(ppo["breach_ep"], ref["breach_ep"], clusters=ref["run_ep"])
        c["ppo_R"], c["baseline_R"] = float(np.mean(ppo["R_ep"])), float(np.mean(ref["R_ep"]))
        pr[nm] = c
    for nm, pa in mm.holm({nm: pr[nm]["p_cluster"] for nm in pr}).items():
        pr[nm]["p_holm"] = pa
    rows = {nm: judge_comparison(pr[nm], ppo["feasible_all"], refs[nm]["feasible_all"]) for nm in pr}
    return pr, rows


def member_breach_diff(mm, ppo, ref, flows):
    """secondary: member breach difference PPO - comparator, flow-level bootstrap (flows = clusters)"""
    t = np.asarray(ppo["type_ep"])
    m = t == MEMBER
    if not m.any():
        return None
    d = np.asarray(ppo["breach_ep"], float)[m] - np.asarray(ref["breach_ep"], float)[m]
    fl = [flows[i] for i in np.flatnonzero(m)]
    cb = mm.cluster_boot(d, fl, n_boot=FLOW_BOOT_N, seed=FLOW_BOOT_SEED)
    return {"n_episodes": int(m.sum()), "n_flows": cb["n_clusters"], "mean_diff": float(d.mean()),
            "ci95_flow": cb["ci95_cluster"], "ppo_member_breach": float(np.asarray(ppo["breach_ep"], float)[m].mean()),
            "baseline_member_breach": float(np.asarray(ref["breach_ep"], float)[m].mean()),
            "bootstrap": f"flow clusters, {FLOW_BOOT_N}, seed {FLOW_BOOT_SEED}"}


def summary(ev, vec, resources, phys, flows=None, reach=None):
    """breach and R overall / per type, physical use and feasibility of one held-out evaluation"""
    use = ev.get("resource_use") or {}
    up = {k: float(use[k]) * float(v) for k, v in zip(resources, vec) if k in use}
    b = {k: float(phys["budgets"][k]) * float(phys.get("factor", 1.0)) for k in resources}
    legit99 = float((phys.get("sensitivity") or {}).get("legit_99pct", 0.01))
    out = {"R": ev.get("R"), "breach": ev.get("breach"),
           "by_type": ev.get("by_type"), "mean_intensity": ev.get("mean_intensity"),
           "resource_use_normalised": use, "resource_use_physical": up, "budget_physical": b,
           "feasible_registered": ev.get("feasible"), "feasible_all_registered": ev.get("feasible_all"),
           "sensitivity": {
               "sik_c2_1315_Bps": {"use": up.get("c2_bytes_s"), "limit": SIK_C2_BPS,
                                   "feasible_strict": None if "c2_bytes_s" not in up else up["c2_bytes_s"] <= SIK_C2_BPS,
                                   "feasible_tol2pct": None if "c2_bytes_s" not in up
                                   else up["c2_bytes_s"] <= SIK_C2_BPS * (1 + FEAS_TOL)},
               "legit_99pct_0.01": {"use": up.get("legit_unavail"), "limit": legit99,
                                    "feasible_strict": None if "legit_unavail" not in up else up["legit_unavail"] <= legit99,
                                    "feasible_tol2pct": None if "legit_unavail" not in up
                                    else up["legit_unavail"] <= legit99 * (1 + FEAS_TOL)}}}
    if reach is not None and ev.get("breach_ep") is not None and ev.get("type_ep") is not None:
        t = np.asarray(ev["type_ep"])
        m = np.array([t[i] == MEMBER and flows[i] in reach for i in range(len(t))])
        out["member_reachable_flows"] = ({"n_episodes": int(m.sum()),
                                          "breach": float(np.asarray(ev["breach_ep"], float)[m].mean()),
                                          "R": float(np.asarray(ev["R_ep"], float)[m].mean())} if m.any() else None)
    return out


def reachable_flows(no_mtd, flows):
    """ASSUMPTION_REGISTER 7: flows a member reaches without MTD (no_mtd held-out member breach > 0)"""
    t = np.asarray(no_mtd["type_ep"])
    br = np.asarray(no_mtd["breach_ep"], float)
    per = {}
    for i in np.flatnonzero(t == MEMBER):
        per.setdefault(flows[i], []).append(br[i])
    return {f for f, v in per.items() if np.mean(v) > 0}, {f: float(np.mean(v)) for f, v in per.items()}


def runs_by_type(ev):
    if not ev.get("type_ep"):
        return None
    out = {}
    for r, t in zip(ev["run_ep"], ev["type_ep"]):
        out.setdefault(t, set()).add(r)
    return {t: len(v) for t, v in sorted(out.items())}


def winner_mismatch(cm, w):
    """the episode file's winner must be the multi-start file's: held-out R and breach (1e-12), rho and static"""
    bad = []
    wh = w.get("heldout") or {}
    for k in ("R", "breach"):
        if cm.get(k) is None or wh.get(k) is None or abs(float(cm[k]) - float(wh[k])) >= 1e-12:
            bad.append(k)
    for k in ("rho", "static"):
        a, b = cm.get(k) or {}, w.get(k) or {}
        if set(a) != set(b) or any(abs(float(a[m]) - float(b[m])) >= 1e-12 for m in a):
            bad.append(k)
    return bad


def verdict_arm(mm, arm, train_dir, const_dir, ep_dir, phys, worker_rc=None):
    rp_ = report_path(train_dir, arm)
    if not rp_.exists():
        return {"status": "missing report", "report": str(rp_)}
    rep = json.loads(rp_.read_text())
    resources = rep["resources"]
    vec = phys_vector(resources, phys)
    P = rep["ppo"][FRAC]
    sel = P.get("selected_median")
    if not sel:
        return {"status": "no feasible seed", "selection": P.get("selection")}
    bl = rep["baselines"]
    my = (bl.get(f"myopic_rate_f{FRAC}") or {}).get("myopic_rate")     # None when best_myopic found no feasible mu
    nomtd = bl["no_mtd"]
    he = sel["heldout_eval"]
    for nm, ev in (("myopic", my), ("no_mtd", nomtd)):
        if ev is not None and list(ev["run_ep"]) != list(he["run_ep"]):
            raise SystemExit(f"{arm}: {nm} held-out episode order differs from the selected PPO's")
    msf = Path(const_dir) / f"multistart_{arm}.json"
    ms = json.loads(msf.read_text()) if msf.exists() else None
    if ms is not None and "winner" not in ms:
        ms = None
    epf = Path(ep_dir) / f"{arm}.json"
    ep = json.loads(epf.read_text()) if epf.exists() else None
    out = {"role": "paper arm" if arm == PAPER_ARM else "reported alongside", "seed": sel["seed"],
           "selection": P.get("selection"), "report": str(rp_), "multistart": str(msf) if ms else None,
           "episodes": str(epf) if ep else None, "missing": []}
    if ms is None:
        out["missing"].append(f"multi-start winner ({msf})")
    if ep is None:
        out["missing"].append(f"per-episode re-evaluation ({epf}; run with --reeval)")
    elif ms is not None and "constant_ms" not in ep:
        out["missing"].append("episode file has no multi-start winner (re-run --reeval --force for this arm)")
    elif ms is not None:
        bad = winner_mismatch(ep["constant_ms"], ms["winner"])
        if bad:
            out["missing"].append(f"episode file's winner differs from {msf.name}: {bad} (re-run --reeval --force)")
    if my is None:
        out["missing"].append(f"myopic baseline (report baselines myopic_rate_f{FRAC} is None)")
    if worker_rc not in (None, 0) and not isinstance(worker_rc, str):
        out["missing"].append(f"re-evaluation worker failed (rc {worker_rc}; see {Path(ep_dir) / (arm + '.log')})")
    # PPO per-episode: R_ep / run_ep from the report; breach_ep only from the re-evaluation
    ppo = dict(he)
    if ep is not None:
        if list(ep["ppo"]["run_ep"]) != list(he["run_ep"]) or not np.allclose(ep["ppo"]["R_ep"], he["R_ep"], atol=1e-12):
            raise SystemExit(f"{arm}: episode file does not match the report's selected PPO")
        ppo = ep["ppo"]
    flows_tab = (ep or {}).get("scenario_of_run") or {}
    flows = [flows_tab.get(r) or flow_of_run(r) for r in he["run_ep"]]
    reach, reach_rate = reachable_flows(nomtd, flows)
    out["heldout_runs_by_type"] = runs_by_type(he)
    out["heldout_episodes"] = len(he["run_ep"])
    out["reachable_member_flows"] = {"flows": sorted(reach), "no_mtd_member_breach_by_flow": reach_rate}
    pols = {"ppo": ppo, "no_mtd": nomtd, **({"myopic": my} if my is not None else {})}
    if ep is not None and "constant_ms" in ep:
        pols["constant_multistart"] = ep["constant_ms"]
    elif ms is not None:
        pols["constant_multistart"] = ms["winner"]["heldout"]
    out["policies"] = {k: summary(v, vec, resources, phys, flows, reach) for k, v in pols.items()}
    if ms is not None:
        out["policies"]["constant_multistart"].update(start=ms["winner"].get("start"), rho=ms["winner"].get("rho"),
                                                       static=ms["winner"].get("static"))
    if out["missing"]:
        out["status"] = "incomplete"
        out["verdict"] = "not computed: " + "; ".join(out["missing"])
        return out
    refs = {"constant_rate": ep["constant_ms"], "myopic_rate": my}
    pr, rows = compare(mm, ppo, refs)
    # consistency with the merged report's own §20 block (same function, same seed; Holm family differs)
    rv = (sel.get("paired_R_vs") or {}).get("myopic_rate")
    if rv:
        out["check_myopic_matches_report"] = {
            "mean_diff": bool(abs(rv["mean_diff"] - pr["myopic_rate"]["mean_diff"]) < 1e-12),
            "p_cluster": bool(abs(rv["p_cluster"] - pr["myopic_rate"]["p_cluster"]) < 1e-12),
            "breach_ci95_cluster": bool(np.allclose(rv["breach_diff"]["ci95_cluster"],
                                                    pr["myopic_rate"]["breach_diff"]["ci95_cluster"], rtol=0,
                                                    atol=1e-12))}
    names = {"constant_rate": "(a) multi-start constant", "myopic_rate": "(b) myopic"}
    comps = {}
    for nm in COMPARATORS:
        row = rows[nm]
        row["label"] = names[nm]
        row["member_breach_diff"] = member_breach_diff(mm, ppo, refs[nm], flows)
        comps[nm] = row
    failed = [k for k, v in (out.get("check_myopic_matches_report") or {}).items() if not v]
    if failed:
        # the recomputation does not reproduce the report's own §20 myopic block: no verdict
        out["comparisons_unchecked"] = comps
        out["status"] = "incomplete"
        out["verdict"] = f"not computed: PPO-myopic recomputation differs from the report's paired_R_vs ({failed})"
        return out
    out["comparisons"] = comps
    ok = [out["comparisons"][nm]["ppo_better"] for nm in COMPARATORS]
    out["status"] = "complete"
    out["claim"] = bool(all(ok))
    out["verdict"] = ("PPO raises R under the physical budget (both comparisons pass)" if all(ok) else
                      "not confirmed" + (" (passes only " + ", ".join(names[n] for n, o in zip(COMPARATORS, ok) if o)
                                         + ")" if any(ok) else ""))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="")
    ap.add_argument("--arms", default=",".join(ARMS))
    ap.add_argument("--train-dir", default=str(S40 / "train"))
    ap.add_argument("--const-dir", default=str(S40 / "const"))
    ap.add_argument("--episodes-dir", default=str(S40 / "verdict" / "episodes"))
    ap.add_argument("--phys", default=str(REPO / "docs" / "s40_phys_budget.json"))
    ap.add_argument("--stats-code", default=str(STATS_CODE))
    ap.add_argument("--reeval", action="store_true")
    ap.add_argument("--force", action="store_true", help="with --reeval: redo existing episode files")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--dry-check", action="store_true")
    ap.add_argument("--worker", default="", help=argparse.SUPPRESS)
    a = ap.parse_args()
    arms = [x for x in a.arms.split(",") if x]
    if a.worker:
        run_worker(a.worker, Path(a.episodes_dir) / f"{a.worker}.json", a.train_dir, a.const_dir)
        return
    if a.dry_check:
        print(json.dumps(dry_check(arms, a.train_dir, a.const_dir, a.episodes_dir), indent=1))
        return
    if not a.out:
        ap.error("--out is required")
    res = {"section": "EVAL_CRITERIA §40 verdict (§20 rule)", "rule": {
        "primary": "PPO (selected_median seed) vs (a) multi-start constant winner, (b) myopic; paired mean dR on "
                   "held-out episodes, trajectory-cluster bootstrap 5000 seed 0, Holm over the 2; claim iff "
                   "p_holm < 0.05 and 97.5 % cluster lower bound > 0, dR >= 0.01, both feasible, breach-diff 95 % "
                   "cluster upper bound <= +0.02, for both comparisons",
        "secondary": f"member breach difference, flow-level bootstrap 95 % CI ({FLOW_BOOT_N}, seed {FLOW_BOOT_SEED})",
        "min_diff": rate_decision.MIN_DIFF, "ni_margin": rate_decision.NI_MARGIN}, "paper_arm": PAPER_ARM}
    if a.reeval:
        res["reeval_rc"] = reeval(arms, a.train_dir, a.const_dir, a.episodes_dir, a.jobs, a.force)
    phys = json.loads(Path(a.phys).read_text())
    res["phys_budget"] = {"file": a.phys, "budgets": phys["budgets"], "factor": phys.get("factor", 1.0)}
    mm = stats_module(Path(a.stats_code))
    rc = res.get("reeval_rc") or {}
    res["arms"] = {arm: verdict_arm(mm, arm, a.train_dir, a.const_dir, a.episodes_dir, phys, rc.get(arm))
                   for arm in arms}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=1, default=float))
    for arm, r in res["arms"].items():
        print(f"{arm:18s} {r.get('status')}: {r.get('verdict', '')}")
        for nm, c in (r.get("comparisons") or {}).items():
            print(f"   {c['label']:26s} dR {c['R_diff']:+.4f} ci975c [{c['R_ci975_cluster'][0]:+.4f},"
                  f"{c['R_ci975_cluster'][1]:+.4f}] p_holm {rate_decision.fmt_p(c['p_holm'])} breach "
                  f"{c['breach_diff']:+.4f} ub {c['breach_ci95_cluster'][1]:+.4f} checks {c['checks']}")


if __name__ == "__main__":
    main()
