#!/usr/bin/env python3
"""
EVAL_CRITERIA §42 verdict (registered 2026-12-27 21:0x KST, before the §42 results): the §40 rule per condition.

Per arm (condition x {CTI, noCTI}) exactly the §40 computation, by calling tools/s40_verdict.py (nothing of the
statistics is re-implemented here):
  s40_verdict.verdict_arm -> the selected PPO seed vs (a) the condition's multi-start constant winner
  (runs/s42/const/multistart_<arm>.json) and (b) myopic; paired mean dR on the held-out episodes, trajectory-cluster
  bootstrap (mm.paired_R, 5000, seed 0), Holm over the two (mm.holm), rate_decision.judge checks (p_holm < 0.05 and
  97.5 % cluster lower bound > 0, dR >= 0.01, both policies feasible, breach-difference 95 % cluster upper
  bound <= +0.02); member breach difference with the flow bootstrap (s40_verdict.member_breach_diff).
  The physical budget passed to verdict_arm is the condition's own file (conditions.json phys_budget; for the
  evaluation-only arms the PHYS_JSON of their seed job).

Label per arm (§42 "이김 / 확인 못함 / 짐(상한 < 0)"):
  이김 (win)            both comparisons pass the §40 rule (verdict_arm claim True)
  짐 (loses)            the 97.5 % trajectory-cluster upper bound of dR (PPO - comparator) is < 0 for AT LEAST ONE
                        of the two comparisons (the 97.5 % interval is the Bonferroni interval of the two-comparison
                        family, so the family-wise error of a "loses" label is <= 0.05; which comparison(s) is
                        reported).  A win needs both lower bounds > 0, so the two labels exclude each other.
  확인 못함 (not confirmed)   otherwise.  Text: "No difference was confirmed; this held-out set cannot detect one"
                        with the informative-run count, the intervals and the maximum attainable gain (R1-6, never
                        "equivalent").
Secondary (report only, no claim): CTI - noCTI within a condition (the two selected PPO seeds, paired on the same
  held-out episodes: mm.paired_R / mm.paired with run clusters, s40_verdict.member_breach_diff with flow clusters).
Power: informative held-out runs = runs on which ANY evaluated policy (PPO, multi-start constant, myopic, no-MTD)
  has an episode with R < 1 (the definition of the §40 audit, runs/s40/verdict/_audit/audit40b.py: outside these runs
  every policy has R = 1, so no comparison can differ there).  Maximum attainable gain = 1 - R(no-MTD) (the §40
  "0.058"); the largest attainable dR against a comparator is 1 - R(comparator), reported too.  The trained
  conditions have 3 seeds, fewer than the 10 of §40: lower power.

Differences from s40_verdict.py (input plumbing only):
  - jobs: runs/s42/train/jobs.jsonl; the seed jobs may go through tools/s42_hooks.py.  The worker rebuilds the env
    exactly as the seed job: --drop-types is installed with s42_hooks.install_drop before the plearn / phys installs
    (the order of s42_hooks.main -> phys_budget.main); --reeval-from (evaluation-only arms) needs no install because
    the worker replaces rp.train_rate itself, as in §40 (the hook only replaces train_rate).  The PPO checks of
    s40_verdict.collect (R / breach to 1e-12, run order, R_ep, breach_ep exactly against the seed .pt) stay on.
  - evaluation-only arms (eval_retries5_fix_mix0.5[_noCTI]) have their merged report and seed .pt under runs/s42/eval;
    their seed job (_s0, --retries 5 --reeval-from ...) is in the same jobs.jsonl.

usage:
  s42_verdict.py --out PATH [--arms a,b]           verdict from the reports + episode files (fast)
  s42_verdict.py --out PATH --reeval [--jobs 8]    first the missing per-arm re-evaluations (nice 10, <= 8 at once)
  s42_verdict.py --dry-check [--arms a,b]          check the inputs of the re-evaluation, print the plan
Exit status: 0 only if every requested arm is complete; 1 if any arm is missing / incomplete or a worker failed.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
S42 = Path("/home/user/tifs/runs/s42")
sys.path.insert(0, str(TOOLS))
import rate_decision  # noqa: E402
import s40_verdict as v40  # noqa: E402
import s42_hooks  # noqa: E402

MAX_JOBS = 8
FRAC = v40.FRAC
LABEL_WIN, LABEL_LOSE, LABEL_NC = "이김 (win)", "짐 (loses)", "확인 못함 (not confirmed)"
NOT_CONFIRMED_TEXT = "No difference was confirmed; this held-out set cannot detect one"
POWER_NOTE = ("Trained conditions have 3 seeds (the selected seed is the median of 3), fewer than the 10 seeds of "
              "§40: lower power.  The evaluation-only arms re-evaluate the 10 §40 networks.")
LOSE_RULE = ("짐 (loses): the 97.5 % trajectory-cluster upper bound of dR (PPO - comparator) < 0 for at least one "
             "of the two comparisons (Bonferroni interval of the 2-comparison family); 'loses_vs' names which.")
INFO_DEF = ("held-out runs on which any evaluated policy (PPO, multi-start constant, myopic, no-MTD) has an episode "
            "with R < 1 - 1e-12 (§40 audit definition, runs/s40/verdict/_audit/audit40b.py); on every other run all "
            "policies have R = 1")


# ----------------------------------------------------------------------------------------------- inputs
def job_parts(job):
    """seed-job cmd [PY, (s42_hooks.py opts..)?, phys_budget.py, CODE, PATCH, PHYS, --, args] ->
    (hook options, the plain §40-form job)"""
    cmd = list(job["cmd"])
    opts = {}
    if Path(cmd[1]).name == "s42_hooks.py":
        opts, script, rest = s42_hooks.parse(cmd[2:])
        cmd = [cmd[0], script] + rest
    if Path(cmd[1]).name != "phys_budget.py" or cmd[5] != "--":
        raise SystemExit(f"{job['name']}: not a phys_budget.py seed job: {cmd[:6]}")
    return opts, dict(job, cmd=cmd)


def worker_argv(job, scratch):
    """s40_verdict.worker_argv on the job without its hook prefix; also the hook options"""
    opts, plain = job_parts(job)
    code, patch, phys, argv = v40.worker_argv(plain, scratch)
    return code, patch, phys, argv, opts


def arm_table(conditions, train_dir, eval_dir, jobs_file, phys_override=None, arms=None):
    """arm -> condition, CTI flag, kind, report dir, physical budget file, seeds (from conditions.json).
    With phys_override (e.g. §40 inputs) an arm not in conditions.json is its own condition with that budget."""
    tab = {}
    if conditions:
        c = json.loads(Path(conditions).read_text())
        for cond, d in c["trained"].items():
            for a in d["arms"]:
                tab[a] = {"condition": cond, "kind": "trained", "dir": str(train_dir), "phys": d["phys_budget"],
                          "drop_types": d.get("drop_types"), "seeds": len(d["seeds"])}
        for cond, d in c.get("eval_only", {}).items():
            for a in d["arms"]:
                tab[a] = {"condition": cond, "kind": "eval_only", "dir": str(eval_dir), "phys": None,
                          "drop_types": None, "seeds": 10}
    for a in arms or []:
        if a not in tab:
            if phys_override is None:
                raise SystemExit(f"arm {a} is not in {conditions} (pass --phys to run an arm outside §42)")
            tab[a] = {"condition": a[:-len("_noCTI")] if a.endswith("_noCTI") else a, "kind": "trained",
                      "dir": str(train_dir), "phys": None, "drop_types": None, "seeds": None}
    for a, t in tab.items():
        t["cti"] = not a.endswith("_noCTI")
        if phys_override is not None:
            t["phys"] = str(phys_override)
    if jobs_file:
        for a in (arms or tab):
            t = tab[a]
            job = v40.seed_job(jobs_file, a)
            opts, plain = job_parts(job)
            jp = plain["cmd"][4]
            if t["phys"] is None:
                t["phys"] = jp
            elif phys_override is None and str(Path(jp)) != str(Path(t["phys"])):
                raise SystemExit(f"{a}: seed job PHYS_JSON {jp} differs from conditions.json {t['phys']}")
            if phys_override is None and (opts.get("drop-types") or None) != (t["drop_types"] or None):
                raise SystemExit(f"{a}: seed job --drop-types {opts.get('drop-types')} differs from conditions.json")
            t["hooks"] = opts
    return tab


def load_phys(p):
    p = Path(p)
    if not p.exists():
        raise SystemExit(f"physical budget file missing: {p}")
    return json.loads(p.read_text())


# ----------------------------------------------------------------------------------------------- re-evaluation
def run_worker(arm, ep_out, report_dir, jobs_file, const_dir):
    """s40_verdict.run_worker with the s42 job form: same collect() and checks, hooks installed as the job does"""
    job = v40.seed_job(jobs_file, arm)
    scratch = Path(ep_out).parent / f"_proc_{arm}"
    scratch.mkdir(parents=True, exist_ok=True)
    code, patch_p, phys_p, argv, opts = worker_argv(job, scratch)
    if "reeval-from" in opts and not Path(opts["reeval-from"]).is_dir():
        raise SystemExit(f"{arm}: --reeval-from source {opts['reeval-from']} missing")
    rep = json.loads(v40.report_path(report_dir, arm).read_text())
    seed = rep["ppo"][FRAC]["selected_median"]["seed"]
    pt = Path(report_dir) / arm / f"seed{seed}" / f"seed_f{FRAC}_s{seed}.pt"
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
    drop = [t for t in (opts.get("drop-types") or "").split(",") if t]
    if drop:                       # s42_hooks.main installs this before running phys_budget.py
        s42_hooks.install_drop(mm, drop)
    plearn_patch.install(rp, mm, json.loads(patch_p.read_text()))
    phys_budget.check_budgets_arg(argv)
    phys_budget.install(mm, json.loads(phys_p.read_text()))

    def probe(env, B, **kw):
        B = np.atleast_1d(np.asarray(B, dtype=float))
        res = v40.collect(mm, rp, env, B, rep, ms, pt, lambda p: torch.load(p, weights_only=False))
        res.update(arm=arm, code=str(code), plearn_patch=str(patch_p), phys_budget=str(phys_p), hooks=opts,
                   multistart=str(msf) if ms is not None else None, ppo_pt=str(pt), argv=argv)
        tmp = Path(str(ep_out) + ".tmp")
        tmp.write_text(json.dumps(res, default=float))
        tmp.replace(ep_out)
        raise SystemExit(0)

    rp.train_rate = probe          # also stands in for s42_hooks.install_reeval (which only replaces train_rate)
    sys.argv = ["multi_mtd_ppo.py"] + argv
    try:
        mm.main()
    except SystemExit as e:
        if e.code not in (0, None):
            raise
    if not Path(ep_out).exists():
        raise SystemExit("rate_policy.train_rate was never called: no episode file")


def ms_job_phys(ms_jobs, arm):
    """PHYS_BUDGET and hook of the arm's multi-start merge job (None if the file / job is not there)"""
    if not ms_jobs or not Path(ms_jobs).exists():
        return None
    for line in Path(ms_jobs).read_text().splitlines():
        if line.strip():
            j = json.loads(line)
            if j["name"] == f"ms_{arm}_MERGE":
                env = [x for x in j["cmd"] if x.startswith("PHYS_BUDGET=")]
                drop = j["cmd"][j["cmd"].index("--drop-types") + 1] if "--drop-types" in j["cmd"] else None
                return {"phys": env[0].split("=", 1)[1] if env else None, "drop_types": drop}
    return None


def dry_check(tab, arms, jobs_file, const_dir, ep_dir, ms_jobs=None):
    plan, ok = {}, True
    for arm in arms:
        t = tab[arm]
        job = v40.seed_job(jobs_file, arm)
        code, patch_p, phys_p, argv, opts = worker_argv(job, Path(ep_dir) / f"_proc_{arm}")
        rp_ = v40.report_path(t["dir"], arm)
        rep = json.loads(rp_.read_text()) if rp_.exists() else None
        sel = (rep or {}).get("ppo", {}).get(FRAC, {}).get("selected_median") if rep else None
        seed = sel["seed"] if sel else None
        pt = Path(t["dir"]) / arm / f"seed{seed}" / f"seed_f{FRAC}_s{seed}.pt"
        msf = Path(const_dir) / f"multistart_{arm}.json"
        msj = ms_job_phys(ms_jobs, arm)
        p = {"condition": t["condition"], "kind": t["kind"], "report_dir": t["dir"], "phys_condition": t["phys"],
             "hooks": opts, "code": str(code), "code_ok": (code / "mtd" / "multi_mtd_ppo.py").exists(),
             "plearn_patch_ok": patch_p.exists(), "phys_ok": phys_p.exists(),
             "phys_job_equals_condition": str(phys_p) == str(Path(t["phys"])),
             "reeval_from_ok": ("reeval-from" not in opts) or Path(opts["reeval-from"]).is_dir(),
             "report_ok": rep is not None, "selected_seed": seed, "ppo_pt_ok": seed is not None and pt.exists(),
             "multistart_ok": msf.exists(),
             "multistart_has_winner": msf.exists() and "winner" in json.loads(msf.read_text()),
             "ms_job_phys_equals_condition": None if msj is None else str(Path(msj["phys"])) == str(Path(t["phys"])),
             "ms_job_drop_equals_seed_job": None if msj is None else msj["drop_types"] == opts.get("drop-types"),
             "budgets_arg_ok": "--budgets" in argv and argv[argv.index("--budgets") + 1] == "1.0",
             "episodes_exist": (Path(ep_dir) / f"{arm}.json").exists(), "argv": " ".join(argv)}
        need = ("code_ok", "plearn_patch_ok", "phys_ok", "phys_job_equals_condition", "reeval_from_ok", "report_ok",
                "ppo_pt_ok", "multistart_has_winner", "budgets_arg_ok")
        p["ready_for_reeval"] = all(p[k] for k in need) and p["ms_job_phys_equals_condition"] is not False \
            and p["ms_job_drop_equals_seed_job"] is not False
        p["not_ready"] = [k for k in need if not p[k]]
        ok &= p["ready_for_reeval"]
        plan[arm] = p
    return plan, ok


def reeval(tab, arms, jobs_file, const_dir, ep_dir, jobs, force=False):
    """s40_verdict.reeval for this script's worker: one nice-10 process per arm, at most `jobs` at once"""
    if not 1 <= jobs <= MAX_JOBS:
        raise SystemExit(f"--jobs must be 1..{MAX_JOBS}")
    Path(ep_dir).mkdir(parents=True, exist_ok=True)
    todo, rc = [], {}
    for a in arms:
        msf = Path(const_dir) / f"multistart_{a}.json"
        if not v40.report_path(tab[a]["dir"], a).exists():
            print(f"--reeval: skipping {a}: no merged report", flush=True)
            rc[a] = "skipped: no merged report"
        elif not msf.exists() or "winner" not in json.loads(msf.read_text()):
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
               "--worker-report-dir", tab[arm]["dir"], "--jobs-file", str(jobs_file), "--const-dir", str(const_dir),
               "--episodes-dir", str(ep_dir)]
        print(f"--reeval: start {arm}", flush=True)
        procs.append((arm, subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)))
    for arm, p in procs:
        rc[arm] = p.wait()
        print(f"--reeval: {arm} rc {rc[arm]}", flush=True)
    return rc


# ----------------------------------------------------------------------------------------------- §42 additions
def arm_episodes(arm, report_dir, const_dir, ep_dir):
    """per-episode vectors of every evaluated policy (the same sources verdict_arm uses) and the episode flows"""
    rp_ = v40.report_path(report_dir, arm)
    if not rp_.exists():
        return None
    rep = json.loads(rp_.read_text())
    sel = rep["ppo"][FRAC].get("selected_median")
    if not sel:
        return None
    he = sel["heldout_eval"]
    epf = Path(ep_dir) / f"{arm}.json"
    ep = json.loads(epf.read_text()) if epf.exists() else None
    bl = rep["baselines"]
    pols = {"ppo": (ep or {}).get("ppo") or he, "no_mtd": bl["no_mtd"]}
    my = (bl.get(f"myopic_rate_f{FRAC}") or {}).get("myopic_rate")
    if my is not None:
        pols["myopic"] = my
    if ep is not None and "constant_ms" in ep:
        pols["constant_multistart"] = ep["constant_ms"]
    tab = (ep or {}).get("scenario_of_run") or {}
    flows = [tab.get(r) or v40.flow_of_run(r) for r in he["run_ep"]]
    return {"policies": pols, "run_ep": list(he["run_ep"]), "type_ep": list(he.get("type_ep") or []),
            "flows": flows, "has_episode_file": ep is not None}


def informative_runs(pols, run_ep, type_ep):
    """runs with R < 1 under any of the given policies (§40 audit definition) and the runs where they differ"""
    run = np.asarray(run_ep)
    typ = {r: t for r, t in zip(run_ep, type_ep)} if type_ep else {}
    bad, diff = set(), set()
    R = {}
    for nm, e in pols.items():
        if list(e["run_ep"]) != list(run_ep):
            raise SystemExit(f"{nm}: held-out episode order differs: not paired")
        R[nm] = np.asarray(e["R_ep"], float)
        bad |= set(run[R[nm] < 1 - 1e-12].tolist())
    names = sorted(R)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            diff |= set(run[np.abs(R[a] - R[b]) > 1e-12].tolist())
    by = {}
    for r in sorted(bad):
        by[typ.get(r, "?")] = by.get(typ.get(r, "?"), 0) + 1
    return {"n_heldout_runs": int(len(set(run_ep))), "n_heldout_episodes": int(len(run_ep)),
            "n_informative": len(bad), "informative_by_type": by, "informative_runs": sorted(bad),
            "n_runs_where_policies_differ": len(diff), "policies": names, "definition": INFO_DEF}


def label_of(v):
    """§42 label from a complete verdict_arm result"""
    comps = v["comparisons"]
    loses = [nm for nm in v40.COMPARATORS if comps[nm]["R_ci975_cluster"][1] < 0]
    if v["claim"]:
        assert not loses
        return LABEL_WIN, loses
    return (LABEL_LOSE if loses else LABEL_NC), loses


def s42_extra(arm, v, t, const_dir, ep_dir):
    """status, label, informative runs and maximum gain of one arm (v = s40_verdict.verdict_arm's result)"""
    x = {"condition": t["condition"], "cti": t["cti"], "kind": t["kind"],
         "seeds": t.get("seeds") or (v.get("selection") or {}).get("n_candidates"),
         "phys_budget": t["phys"], "hooks": t.get("hooks"), "report_dir": t["dir"]}
    st = v.get("status")
    miss = " ".join(v.get("missing") or [])
    if st == "missing report" or "multi-start winner" in miss or "per-episode re-evaluation" in miss:
        x["status"] = "missing"
    else:
        x["status"] = "complete" if st == "complete" else "incomplete"
    e = arm_episodes(arm, t["dir"], const_dir, ep_dir)
    if e is not None:
        x["informative"] = informative_runs(e["policies"], e["run_ep"], e["type_ep"])
        x["informative"]["complete"] = set(e["policies"]) == {"ppo", "no_mtd", "myopic", "constant_multistart"}
        rn = float(np.mean(e["policies"]["no_mtd"]["R_ep"]))
        x["max_gain_over_no_mtd"] = 1.0 - rn
        x["max_attainable_dR"] = {nm: 1.0 - float(np.mean(e["policies"][p]["R_ep"]))
                                  for nm, p in (("constant_rate", "constant_multistart"), ("myopic_rate", "myopic"))
                                  if p in e["policies"]}
    if x["status"] != "complete":
        x["label"] = None
        x["text"] = f"{x['status']}: {v.get('verdict') or v.get('status')}"
        return x
    x["label"], x["loses_vs"] = label_of(v)
    inf = x["informative"]
    cnt = (f"{inf['n_informative']} of {inf['n_heldout_runs']} held-out runs can change outcome under any evaluated "
           f"policy ({', '.join(f'{k} {n}' for k, n in inf['informative_by_type'].items()) or 'none'}); maximum "
           f"attainable gain over no-MTD {x['max_gain_over_no_mtd']:.4f}")
    ci = "; ".join(f"dR vs {v['comparisons'][nm]['label']} {v['comparisons'][nm]['R_diff']:+.4f} 97.5 % cluster "
                   f"[{v['comparisons'][nm]['R_ci975_cluster'][0]:+.4f}, {v['comparisons'][nm]['R_ci975_cluster'][1]:+.4f}]"
                   for nm in v40.COMPARATORS)
    if x["label"] == LABEL_WIN:
        x["text"] = f"PPO beats both comparators on held-out R (§40 rule). {ci}. {cnt}."
    elif x["label"] == LABEL_LOSE:
        x["text"] = (f"PPO is lower than {', '.join(v['comparisons'][n]['label'] for n in x['loses_vs'])} "
                     f"(97.5 % cluster upper bound < 0). {ci}. {cnt}.")
    else:
        x["text"] = f"{NOT_CONFIRMED_TEXT}. {ci}. {cnt}."
    return x


def cti_minus_nocti(mm, cti, nocti):
    """secondary: CTI - noCTI selected PPO of one condition, paired on the same held-out episodes"""
    a, b = cti["policies"]["ppo"], nocti["policies"]["ppo"]
    if cti["run_ep"] != nocti["run_ep"]:
        return {"status": "not paired: held-out episode order differs between the CTI and noCTI arms"}
    if "breach_ep" not in a or "breach_ep" not in b:
        return {"status": "missing per-episode breach (episode file of an arm)"}
    c = mm.paired_R(a["R_ep"], b["R_ep"], clusters=cti["run_ep"])
    bd = mm.paired(a["breach_ep"], b["breach_ep"], clusters=cti["run_ep"])
    return {"status": "complete", "R_diff": c["mean_diff"], "R_ci95_cluster": c["ci95_cluster"],
            "R_ci975_cluster": c["ci975_cluster"], "p_cluster": c["p_cluster"],
            "cti_R": float(np.mean(a["R_ep"])), "nocti_R": float(np.mean(b["R_ep"])),
            "breach_diff": bd["mean_diff"], "breach_ci95_cluster": bd["ci95_cluster"],
            "member_breach_diff": v40.member_breach_diff(mm, a, b, cti["flows"]),
            "feasible_all": {"cti": a.get("feasible_all"), "nocti": b.get("feasible_all")},
            "note": "report only (no claim, no Holm); same trajectory-cluster bootstrap (5000, seed 0) as §40"}


def condition_map(mm, tab, arms, res_arms, const_dir, ep_dir):
    conds = {}
    for a in arms:
        conds.setdefault(tab[a]["condition"], {})["CTI" if tab[a]["cti"] else "noCTI"] = a
    out = {}
    for cond, d in conds.items():
        row = {"kind": tab[next(iter(d.values()))]["kind"]}
        eps = {}
        for k in ("CTI", "noCTI"):
            a = d.get(k)
            if a is None:
                row[k] = {"status": "not requested"}
                continue
            v, x = res_arms[a], res_arms[a]["s42"]
            c = v.get("comparisons") or {}
            row[k] = {"arm": a, "status": x["status"], "label": x.get("label"), "loses_vs": x.get("loses_vs"),
                      "seeds": x.get("seeds"), "selected_seed": v.get("seed"),
                      **{f"vs_{nm}": ({"dR": c[nm]["R_diff"], "ci975_cluster": c[nm]["R_ci975_cluster"],
                                       "p_holm": c[nm]["p_holm"], "breach_diff": c[nm]["breach_diff"],
                                       "breach_ci95_cluster": c[nm]["breach_ci95_cluster"], "checks": c[nm]["checks"]}
                                      if nm in c else None) for nm in v40.COMPARATORS},
                      "ppo_breach": ((v.get("policies") or {}).get("ppo") or {}).get("breach"),
                      "informative_runs": (x.get("informative") or {}).get("n_informative"),
                      "heldout_runs": (x.get("informative") or {}).get("n_heldout_runs"),
                      "max_gain_over_no_mtd": x.get("max_gain_over_no_mtd"), "text": x.get("text")}
            eps[k] = arm_episodes(a, tab[a]["dir"], const_dir, ep_dir)
        if all(eps.get(k) for k in ("CTI", "noCTI")):
            pols = {f"{k}_{p}": e for k in ("CTI", "noCTI") for p, e in eps[k]["policies"].items()}
            if eps["CTI"]["run_ep"] == eps["noCTI"]["run_ep"]:
                row["informative_condition"] = informative_runs(pols, eps["CTI"]["run_ep"], eps["CTI"]["type_ep"])
            ok = all(res_arms[d[k]]["s42"]["status"] == "complete" for k in ("CTI", "noCTI"))
            row["cti_minus_nocti"] = (cti_minus_nocti(mm, eps["CTI"], eps["noCTI"]) if ok else
                                      {"status": "not computed: an arm is not complete"})
        out[cond] = row
    return out


def fmt_ci(c, key="ci975_cluster"):
    if not c:
        return "-"
    return f"{c['dR']:+.4f} [{c[key][0]:+.4f}, {c[key][1]:+.4f}]"


def markdown(res):
    L = ["# EVAL_CRITERIA §42 verdict (§40 rule per condition)", "",
         f"Rule: {res['rule']['primary']}", "", f"- {res['rule']['labels']['loses']}",
         f"- Not confirmed is written as: \"{NOT_CONFIRMED_TEXT}\" (never \"equivalent\"), with the counts below.",
         f"- {POWER_NOTE}", f"- Informative runs: {INFO_DEF}.", "- Max gain = 1 - R(no-MTD).", "",
         "| condition | arm | seeds | label | dR vs multi-start constant [97.5 % cl.] | p_holm | dR vs myopic "
         "[97.5 % cl.] | p_holm | breach diff const / myopic (95 % ub) | PPO breach | informative runs | max gain |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for cond, row in res["condition_map"].items():
        for k in ("CTI", "noCTI"):
            r = row.get(k) or {}
            if r.get("status") == "not requested":
                continue
            c, m = r.get("vs_constant_rate"), r.get("vs_myopic_rate")
            bd = (f"{c['breach_diff']:+.4f} ({c['breach_ci95_cluster'][1]:+.4f}) / {m['breach_diff']:+.4f} "
                  f"({m['breach_ci95_cluster'][1]:+.4f})" if c and m else "-")
            lab = r.get("label") or r.get("status")
            if r.get("loses_vs"):
                lab += " vs " + ",".join(r["loses_vs"])
            L.append(f"| {cond} | {k} ({r.get('arm')}) | {r.get('seeds')} | {lab} | {fmt_ci(c)} | "
                     f"{rate_decision.fmt_p(c['p_holm']) if c else '-'} | {fmt_ci(m)} | "
                     f"{rate_decision.fmt_p(m['p_holm']) if m else '-'} | {bd} | "
                     f"{'-' if r.get('ppo_breach') is None else format(r['ppo_breach'], '.4f')} | "
                     f"{r.get('informative_runs', '-')} of {r.get('heldout_runs', '-')} | "
                     f"{'-' if r.get('max_gain_over_no_mtd') is None else format(r['max_gain_over_no_mtd'], '.4f')} |")
    L += ["", "## CTI - noCTI (same condition, paired held-out episodes; report only)", "",
          "| condition | dR CTI - noCTI [95 % cl.] | breach diff [95 % cl.] | member breach diff [95 % flow] | "
          "informative runs (both arms) |", "|---|---|---|---|---|"]
    for cond, row in res["condition_map"].items():
        d = row.get("cti_minus_nocti")
        if not d:
            continue
        if d.get("status") != "complete":
            L.append(f"| {cond} | {d.get('status')} | | | |")
            continue
        mb = d.get("member_breach_diff")
        ic = row.get("informative_condition") or {}
        L.append(f"| {cond} | {d['R_diff']:+.4f} [{d['R_ci95_cluster'][0]:+.4f}, {d['R_ci95_cluster'][1]:+.4f}] | "
                 f"{d['breach_diff']:+.4f} [{d['breach_ci95_cluster'][0]:+.4f}, {d['breach_ci95_cluster'][1]:+.4f}] | "
                 + (f"{mb['mean_diff']:+.4f} [{mb['ci95_flow'][0]:+.4f}, {mb['ci95_flow'][1]:+.4f}]" if mb else "-")
                 + f" | {ic.get('n_informative', '-')} of {ic.get('n_heldout_runs', '-')} |")
    L += ["", "Per-arm text:", ""]
    for cond, row in res["condition_map"].items():
        for k in ("CTI", "noCTI"):
            r = row.get(k) or {}
            if r.get("text"):
                L.append(f"- {cond} {k}: {r['text']}")
    return "\n".join(L) + "\n"


# ----------------------------------------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="")
    ap.add_argument("--arms", default="", help="default: every arm of conditions.json")
    ap.add_argument("--train-dir", default=str(S42 / "train"))
    ap.add_argument("--eval-dir", default=str(S42 / "eval"), help="merged reports of the evaluation-only arms")
    ap.add_argument("--const-dir", default=str(S42 / "const"))
    ap.add_argument("--episodes-dir", default=str(S42 / "verdict" / "episodes"))
    ap.add_argument("--conditions", default=str(S42 / "train" / "conditions.json"), help="'none': no §42 table")
    ap.add_argument("--jobs-file", default="", help="default: TRAIN_DIR/jobs.jsonl")
    ap.add_argument("--ms-jobs", default="", help="default: TRAIN_DIR/ms_jobs.jsonl (dry-check consistency only)")
    ap.add_argument("--phys", default="", help="one physical budget for every arm (only for inputs outside §42, "
                                               "e.g. the §40 reproduction check)")
    ap.add_argument("--stats-code", default=str(v40.STATS_CODE))
    ap.add_argument("--reeval", action="store_true")
    ap.add_argument("--force", action="store_true", help="with --reeval: redo existing episode files")
    ap.add_argument("--jobs", type=int, default=MAX_JOBS)
    ap.add_argument("--dry-check", action="store_true")
    ap.add_argument("--worker", default="", help=argparse.SUPPRESS)
    ap.add_argument("--worker-report-dir", default="", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    jobs_file = Path(a.jobs_file or Path(a.train_dir) / "jobs.jsonl")
    if a.worker:
        run_worker(a.worker, Path(a.episodes_dir) / f"{a.worker}.json", a.worker_report_dir, jobs_file, a.const_dir)
        return 0
    conditions = None if a.conditions == "none" else Path(a.conditions)
    for p in [jobs_file] + ([conditions] if conditions else []) + ([Path(a.phys)] if a.phys else []):
        if not p.exists():
            raise SystemExit(f"input missing: {p}")
    arms = [x for x in a.arms.split(",") if x]
    tab = arm_table(conditions, a.train_dir, a.eval_dir, None, a.phys or None, arms)
    arms = arms or list(tab)
    tab = arm_table(conditions, a.train_dir, a.eval_dir, jobs_file, a.phys or None, arms)
    ms_jobs = Path(a.ms_jobs or Path(a.train_dir) / "ms_jobs.jsonl")
    if a.dry_check:
        plan, ok = dry_check(tab, arms, jobs_file, a.const_dir, a.episodes_dir, ms_jobs)
        print(json.dumps(plan, indent=1))
        print("dry-check:", "all arms ready" if ok else
              "NOT ready: " + ", ".join(f"{k} {v['not_ready']}" for k, v in plan.items() if not v["ready_for_reeval"]))
        return 0 if ok else 1
    if not a.out:
        ap.error("--out is required")
    res = {"section": "EVAL_CRITERIA §42 verdict (the §40 rule per condition; tools/s40_verdict.py)", "rule": {
        "primary": "per arm: selected PPO seed vs (a) the condition's multi-start constant winner, (b) myopic; paired "
                   "mean dR on held-out episodes, trajectory-cluster bootstrap 5000 seed 0, Holm over the 2; win iff "
                   "p_holm < 0.05 and 97.5 % cluster lower bound > 0, dR >= 0.01, both feasible, breach-diff 95 % "
                   "cluster upper bound <= +0.02, for both comparisons",
        "labels": {"win": f"{LABEL_WIN}: both comparisons pass", "loses": LOSE_RULE,
                   "not_confirmed": f"{LABEL_NC}: otherwise; '{NOT_CONFIRMED_TEXT}'"},
        "secondary": "member breach difference (flow bootstrap 5000, seed 2026); CTI - noCTI of the same condition, "
                     "paired on the same held-out episodes (report only)",
        "informative_runs": INFO_DEF, "max_gain": "1 - R(no-MTD) on the held-out episodes; 1 - R(comparator) as "
                                                  "the largest attainable dR",
        "power_note": POWER_NOTE, "min_diff": rate_decision.MIN_DIFF, "ni_margin": rate_decision.NI_MARGIN},
        "inputs": {"train_dir": a.train_dir, "eval_dir": a.eval_dir, "const_dir": a.const_dir,
                   "episodes_dir": a.episodes_dir, "conditions": str(conditions), "jobs_file": str(jobs_file),
                   "phys_override": a.phys or None}}
    rc = {}
    if a.reeval:
        rc = res["reeval_rc"] = reeval(tab, arms, jobs_file, a.const_dir, a.episodes_dir, a.jobs, a.force)
    mm = v40.stats_module(Path(a.stats_code))
    res["arms"] = {}
    for arm in arms:
        t = tab[arm]
        v = v40.verdict_arm(mm, arm, t["dir"], a.const_dir, a.episodes_dir, load_phys(t["phys"]), rc.get(arm))
        v["s42"] = s42_extra(arm, v, t, a.const_dir, a.episodes_dir)
        res["arms"][arm] = v
    res["condition_map"] = condition_map(mm, tab, arms, res["arms"], a.const_dir, a.episodes_dir)
    bad = {k: v["s42"]["status"] for k, v in res["arms"].items() if v["s42"]["status"] != "complete"}
    bad.update({k: f"worker rc {r}" for k, r in rc.items() if r not in (0, None)})
    res["status"] = "complete" if not bad else {"not_complete": bad}
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1, default=float, ensure_ascii=False))
    out.with_suffix(".md").write_text(markdown(res), encoding="utf-8")
    for arm, r in res["arms"].items():
        print(f"{arm:32s} {r['s42']['status']:10s} {r['s42'].get('label') or ''}")
    if bad:
        print("NOT complete:", bad, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
