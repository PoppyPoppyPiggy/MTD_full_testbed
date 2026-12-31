#!/usr/bin/env python3
"""EVAL_CRITERIA §42 jobs: simulator condition analysis around the §40 base (one factor at a time).

Every job is a §40 job of the §35a arm (wt_d35 + FIX arguments; runs/s40/train/jobs.jsonl) with only the factor
changed, so the resource table, p_learn patch, --breach-rule last_step and all other arguments stay the §40 ones.

Trained factors (CTI and noCTI, seeds 0-2, --seeds 3):    7 x 2 x 3 = 42 seed jobs + 14 merges
  member share 0 / 0.25 / 0.75   --attack-surface-mix outsider_active:1-s,member_active:s; share 0 is
                                 outsider_active:1.0 with the member traces dropped after the §40 splits
                                 (tools/s42_hooks.py --drop-types: the code refuses weight 0 and refuses a typed pred
                                 whose member rows are not in the mix)
  budget all x0.5 / x2           docs/s42_budgets/all_x0.5.json / all_x2.json (factor)
  C2 budget only x0.5 / x2       docs/s42_budgets/c2_x0.5.json / c2_x2.json (11,400 / 45,600 B/s)
Evaluation-only factor (the §40 10-seed networks re-evaluated, CTI and noCTI):  2 x 10 re-evaluations + 2 merges
  retries 5                      --retries 5; each seed network is re-evaluated in the changed environment
                                 (tools/s42_hooks.py --reeval-from) because a --from-seed-dirs merge reuses the
                                 evaluation saved at training time
Not run (reasons in runs/s42/train/conditions.json): recon type member_passive, re-scan time distribution, sim
endpoint rule.
Multi-start constant (§39e starts, PHYS_BUDGET of the condition): runs/s42/train/ms_jobs.jsonl, 16 arms x 7 starts
+ 16 merges (MS_MERGE: an explicit list of the arm's own files).

usage: s42_jobs.py   (writes docs/s42_budgets/*.json, runs/s42/train/{jobs,ms_jobs}.jsonl, conditions.json)
"""
import copy
import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PY = "/home/user/tifs/.venv_gpu/bin/python"
HOOKS = str(REPO / "tools" / "s42_hooks.py")
CONST = str(REPO / "tools" / "const_multistart.py")
S40 = Path("/home/user/tifs/runs/s40/train")
R42 = Path("/home/user/tifs/runs/s42")
B, E, C = R42 / "train", R42 / "eval", R42 / "const"
BASE_PHYS = REPO / "docs" / "s40_phys_budget.json"
BUD = REPO / "docs" / "s42_budgets"
FIX = ["--gae-lambda", "1.0", "--eps-per-iter", "64", "--rate-logprob", "clipped", "--rate-init-std", "0.5"]
SEEDS = (0, 1, 2)
STARTS = ("registered", "ip_max_only", "ip_075_only", "all_off", "ip_shuffle_max", "mav_port_hop_max",
          "web_port_hop_max")
MIX = "outsider_active:{o},member_active:{m}"
BASE_MIX = "outsider_active:0.5,member_active:0.5"

# variant -> (factor, c2_bytes_s or None): factor scales every budget (phys_budget.vector), the C2 variants set the
# C2 budget only (factor stays 1.0)
VARIANTS = {"all_x0.5": (0.5, None), "all_x2": (2.0, None), "c2_x0.5": (1.0, 11400.0), "c2_x2": (1.0, 45600.0)}
# condition -> (attack-surface mix, physical budget file, dropped types)
COND = {
    "mix0.00": ("outsider_active:1.0", BASE_PHYS, "member_active"),
    "mix0.25": (MIX.format(o=0.75, m=0.25), BASE_PHYS, None),
    "mix0.75": (MIX.format(o=0.25, m=0.75), BASE_PHYS, None),
    "mix0.5_ball0.5": (BASE_MIX, BUD / "all_x0.5.json", None),
    "mix0.5_ball2": (BASE_MIX, BUD / "all_x2.json", None),
    "mix0.5_bc2x0.5": (BASE_MIX, BUD / "c2_x0.5.json", None),
    "mix0.5_bc2x2": (BASE_MIX, BUD / "c2_x2.json", None),
}
NOT_RUN = {
    "recon_member_passive": (
        "not run: the code refuses --attack-surface-mix outsider_active:0.5,member_passive:0.5 with the existing "
        "inputs.  (1) multi_mtd_ppo.py 1564-1566: the mixed profiles must share one recon capability; "
        "attack_surface.capability() is 'passive' for member_passive and 'fullscan' for outsider_active "
        "(attack_surface.py 178-183), and --effect-capability fullscan selects full-scan effect rows only.  "
        "(2) multi_mtd_ppo.py 1112-1115: pred_s31.csv is typed (attacker_type: outsider_active 23,920 rows, "
        "member_active 4,818 rows) and a type in the pred that is not in the mix is refused; there are no "
        "member_passive traces.  (3) multi_mtd_ppo.py 1065-1066: a passive profile needs "
        "--observe-delay-samples (no measured file in the §40 inputs).  Relabelling member_active traces as passive "
        "would assume the CTI sees a passive member's windows as it sees an active scan, which the profile itself "
        "contradicts (cti_during_recon invisible)."),
    "rescan_time_distribution": (
        "not run (no wrapper needed): in the §40 configuration h is None.  runs/s40/train/fix_mix0.5/merged/"
        "multi_mtd_ppo_report.json: rediscover_s = None, attacker_model.source = 'none'; the fixed-h term "
        "(multi_mtd_ppo.py 587-588, p *= 1 - exp(-h / period)) is never applied.  The re-scan time of the §40 "
        "attacker is already drawn per episode from the measured distributions: TraceEnv.reset 683-699 picks "
        "recon_extra_retry_samples (outsider: recon_extra_fullscan_s, n = 27, 0-26.9 s) or "
        "recon_direct_samples (member: recon_s_wifi_member, n = 36, 36.2-38.3 s) on its own common random "
        "number (U_RX_RETRY / U_RDIRECT_RETRY), and the relearn times per mechanism likewise (679-682).  So the "
        "R1-2 contrast 'fixed h vs per-episode h' does not exist in §40; the only fixed re-scan constant is the "
        "myopic baseline's own belief rp.RESCAN_S = 36.8 s (policy side, not the attacker)."),
    "endpoint_rule_sim": (
        "not run: no rule-specific P_dec hook.  tools/plearn_patch.py 103-141 (decoy_hop) hard-codes the lowest-port "
        "rule (the decoy 5770 is the lowest port when mav_port_hop is on) with one measured p_dec / s_dec "
        "(runs/s39d/plearn_patch_s39d.json decoy_hop: p_dec 0.960, s_dec 1.0, types member_active); there is no "
        "per-rule (lowest / random / highest) p_dec in the patch or in the code.  The testbed §37c is the result "
        "for the endpoint rule."),
}


def setv(a, flag, val):
    a = list(a)
    if flag in a:
        a[a.index(flag) + 1] = val
    else:
        a += [flag, val]
    return a


def split_cmd(cmd):
    """§40 cmd = [PY, phys_budget.py, CODE, PATCH, PHYS, '--', args...] -> (tool, code, patch, phys, args)"""
    i = cmd.index("--")
    assert cmd[0] == PY and Path(cmd[1]).name == "phys_budget.py" and i == 5, cmd[:6]
    return cmd[1], cmd[2], cmd[3], cmd[4], cmd[i + 1:]


def budgets():
    base = json.loads(BASE_PHYS.read_text(encoding="utf-8"))
    BUD.mkdir(parents=True, exist_ok=True)
    for name, (f, c2) in VARIANTS.items():
        d = copy.deepcopy(base)
        d["section"] = "EVAL_CRITERIA §42 budget variant"
        d["base"] = str(BASE_PHYS)
        d["factor"] = f
        if c2 is not None:
            d["budgets"]["c2_bytes_s"] = c2
        d["variant"] = (f"all budgets x{f:g} (phys_budget.vector multiplies every budget by factor)" if c2 is None
                        else f"C2 budget only: {c2:g} B/s = x{c2 / base['budgets']['c2_bytes_s']:g} of the §40 "
                             f"22,800 B/s; the other budgets and factor 1.0 as §40")
        (BUD / f"{name}.json").write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def main():
    budgets()
    S = {j["name"]: j for j in (json.loads(l) for l in open(S40 / "jobs.jsonl"))}
    train, merges, ev, ms = [], [], [], []
    arms = {}                     # tag -> (code, patch, phys, drop, seed-process args, merged report)
    for cond, (mix, phys, drop) in COND.items():
        hook = [HOOKS, "--drop-types", drop] if drop else []
        for cti in ("", "_noCTI"):
            tag = f"fix_{cond}{cti}"
            dirs = [B / tag / f"seed{s}" for s in SEEDS]
            for s in SEEDS:
                tool, code, patch, _, a = split_cmd(S[f"fix_mix0.5{cti}_s{s}"]["cmd"])
                a = setv(setv(setv(a, "--attack-surface-mix", mix), "--seeds", str(len(SEEDS))), "--out", str(dirs[s]))
                train.append({"name": f"{tag}_s{s}", "cmd": [PY] + hook + [tool, code, patch, str(phys), "--"] + a,
                              "cwd": code, "log": str(B / "logs" / f"{tag}_s{s}.log"), "deps": []})
                if s == 0:
                    arms[tag] = (code, patch, str(phys), drop, a, B / tag / "merged" / "multi_mtd_ppo_report.json")
            tool, code, patch, _, m = split_cmd(S[f"fix_mix0.5{cti}_merge"]["cmd"])
            m = setv(setv(m, "--attack-surface-mix", mix), "--seeds", str(len(SEEDS)))
            m = setv(setv(m, "--from-seed-dirs", ",".join(map(str, dirs))), "--out", str(B / tag / "merged"))
            merges.append({"name": f"{tag}_merge", "cmd": [PY] + hook + [tool, code, patch, str(phys), "--"] + m,
                           "cwd": code, "log": str(B / "logs" / f"{tag}_merge.log"),
                           "deps": [f"{tag}_s{s}" for s in SEEDS]})
    # evaluation only: --retries 5 on the §40 networks (10 seeds), each re-evaluated, then the registered merge
    for cti in ("", "_noCTI"):
        tag = f"eval_retries5_fix_mix0.5{cti}"
        dirs = [E / tag / f"seed{s}" for s in range(10)]
        for s in range(10):
            tool, code, patch, phys, a = split_cmd(S[f"fix_mix0.5{cti}_s{s}"]["cmd"])
            a = setv(setv(a, "--retries", "5"), "--out", str(dirs[s]))
            src = S40 / f"fix_mix0.5{cti}" / f"seed{s}"
            ev.append({"name": f"{tag}_s{s}", "cmd": [PY, HOOKS, "--reeval-from", str(src), tool, code, patch, phys,
                                                      "--"] + a,
                       "cwd": code, "log": str(E / "logs" / f"{tag}_s{s}.log"), "deps": []})
            if s == 0:
                arms[tag] = (code, patch, phys, None, a, E / tag / "merged" / "multi_mtd_ppo_report.json")
        tool, code, patch, phys, m = split_cmd(S[f"fix_mix0.5{cti}_merge"]["cmd"])
        m = setv(setv(m, "--retries", "5"), "--from-seed-dirs", ",".join(map(str, dirs)))
        m = setv(m, "--out", str(E / tag / "merged"))
        ev.append({"name": f"{tag}_merge", "cmd": [PY, tool, code, patch, phys, "--"] + m, "cwd": code,
                   "log": str(E / "logs" / f"{tag}_merge.log"), "deps": [f"{tag}_s{s}" for s in range(10)]})
    # multi-start constant per arm (runs/s40 queue/ms40.sh, as orch jobs): MS_ONLY per start, then MS_MERGE over an
    # explicit list of this arm's own start files (never a glob: fix_mix0.25 is a prefix of fix_mix0.25_noCTI)
    for tag, (code, patch, phys, drop, a, report) in arms.items():
        hook = [HOOKS, "--drop-types", drop] if drop else []
        files = [str(C / f"ms_{tag}_{st}.json") for st in STARTS]
        for st, f in zip(STARTS, files):
            aa = setv(a, "--out", str(C / f"_seedproc_{tag}_{st}"))
            ms.append({"name": f"ms_{tag}_{st}",
                       "cmd": ["env", "-u", "MS_MERGE", f"MS_ONLY={st}", f"PHYS_BUDGET={phys}", PY] + hook
                              + [CONST, code, patch, str(report), f, "--"] + aa,
                       "cwd": code, "log": str(C / "logs" / f"{tag}_{st}.log"),
                       "deps": [f"{tag}_merge"]})
        ms.append({"name": f"ms_{tag}_MERGE",
                   "cmd": ["env", "-u", "MS_ONLY", f"MS_MERGE={','.join(files)}", f"PHYS_BUDGET={phys}", PY] + hook
                          + [CONST, code, patch, str(report), str(C / f"multistart_{tag}.json"), "--"]
                          + setv(a, "--out", str(C / f"_seedproc_{tag}_MERGE")),
                   "cwd": code, "log": str(C / "logs" / f"{tag}_MERGE.log"),
                   "deps": [f"ms_{tag}_{st}" for st in STARTS]})
    for d in (B / "logs", E / "logs", C / "logs"):
        d.mkdir(parents=True, exist_ok=True)
    jobs = train + merges + ev
    (B / "jobs.jsonl").write_text("\n".join(json.dumps(j) for j in jobs) + "\n")
    (B / "ms_jobs.jsonl").write_text("\n".join(json.dumps(j) for j in ms) + "\n")
    (B / "conditions.json").write_text(json.dumps({
        "section": "EVAL_CRITERIA §42", "base": "§40 fix arm (wt_d35 + FIX), runs/s40/train/jobs.jsonl",
        "trained": {c: {"mix": mx, "phys_budget": str(p), "drop_types": d, "seeds": list(SEEDS),
                        "arms": [f"fix_{c}", f"fix_{c}_noCTI"]} for c, (mx, p, d) in COND.items()},
        "eval_only": {"retries5": {"change": "--retries 5", "networks": "runs/s40/train/fix_mix0.5[_noCTI]/seed0-9",
                                   "arms": ["eval_retries5_fix_mix0.5", "eval_retries5_fix_mix0.5_noCTI"],
                                   "reeval": "tools/s42_hooks.py --reeval-from (a --from-seed-dirs merge alone "
                                             "would reuse the PPO evaluation saved in the retries-2 environment)"}},
        "not_run": NOT_RUN, "multistart_starts": list(STARTS),
        "counts": {"train_seed": len(train), "train_merge": len(merges), "eval": len(ev), "multistart": len(ms)},
    }, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(len(train), "seed jobs,", len(merges), "merges,", len(ev), "eval-only jobs,", len(ms), "multi-start jobs")


if __name__ == "__main__":
    main()
