#!/usr/bin/env python3
"""EVAL_CRITERIA §40 retrain jobs: §39c jobs with the physical budget (tools/phys_budget.py, --budgets 1.0), the §40
resource table, the §39d p_learn patch and --breach-rule last_step.  Registered arm (wt_mix) and §35a arm (wt_d35),
mix 0.5 and noCTI, seeds 0-9 + merges = 44 jobs.
usage: s40_jobs.py PATCH_JSON PHYS_JSON -> /home/user/tifs/runs/s40/train/jobs.jsonl"""
import json
import sys
from pathlib import Path

PATCH, PHYS = sys.argv[1], sys.argv[2]
PY = "/home/user/tifs/.venv_gpu/bin/python"
TOOL = str(Path(__file__).resolve().parent / "phys_budget.py")
CODE = {"reg": "/home/user/tifs/wt_mix/dvd_lite/dvd_attacks_lpc", "fix": "/home/user/tifs/wt_d35/dvd_lite/dvd_attacks_lpc"}
FIX = ["--gae-lambda", "1.0", "--eps-per-iter", "64", "--rate-logprob", "clipped", "--rate-init-std", "0.5"]
F1 = Path("/home/user/tifs/runs/s31/fix1")
B = Path("/home/user/tifs/runs/s40/train")
J = {j["name"]: j for j in (json.loads(l) for l in open(F1 / "jobs.jsonl"))}
RES = "/home/user/tifs/runs/s40/inputs/resources_e_s39c.json"


def seta(a):
    a = list(a)
    a[a.index("--budgets") + 1] = "1.0"
    a[a.index("--resources") + 1] = RES
    if "--breach-rule" in a:
        a[a.index("--breach-rule") + 1] = "last_step"
    else:
        a += ["--breach-rule", "last_step"]
    return a


def main():
    seeds, merges = [], []
    for arm in ("fix", "reg"):
        extra = FIX if arm == "fix" else []
        for mix in ("mix0.5", "mix0.5_noCTI"):
            tag = f"{arm}_{mix}"
            dirs = [B / tag / f"seed{s}" for s in range(10)]
            for s in range(10):
                a = seta(J[f"{mix}_s{s}"]["args"])
                a[a.index("--out") + 1] = str(dirs[s])
                seeds.append({"name": f"{tag}_s{s}", "cmd": [PY, TOOL, CODE[arm], PATCH, PHYS, "--"] + a + extra,
                              "cwd": CODE[arm], "log": str(B / "logs" / f"{tag}_s{s}.log"), "deps": []})
            m = seta(J[f"{mix}_merge"]["args"])
            m[m.index("--from-seed-dirs") + 1] = ",".join(map(str, dirs))
            m[m.index("--out") + 1] = str(B / tag / "merged")
            merges.append({"name": f"{tag}_merge", "cmd": [PY, TOOL, CODE[arm], PATCH, PHYS, "--"] + m + extra,
                           "cwd": CODE[arm], "log": str(B / "logs" / f"{tag}_merge.log"),
                           "deps": [f"{tag}_s{s}" for s in range(10)]})
    jobs = seeds + merges
    (B / "logs").mkdir(parents=True, exist_ok=True)
    (B / "jobs.jsonl").write_text("\n".join(json.dumps(j) for j in jobs) + "\n")
    print(len(jobs), "jobs")


if __name__ == "__main__":
    main()
