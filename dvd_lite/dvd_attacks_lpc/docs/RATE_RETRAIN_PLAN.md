# Retraining plan for the rate-control policy (pre-registered)

Written on 2026-12-23. Code: local branch `ppo-hybrid-surface` at a10968aa, on top of PR 3 head b67c83d. It is pushed as a new PR after PR 3 merges; until then use the bundle in this folder (`git fetch ppo-hybrid-surface.bundle ppo-hybrid-surface`).
Start only after **two gates**: (1) the corrected effect matrix from §17 exists, with the 5 waypoint_inject Wi-Fi cells re-measured; (2) the person says yes to retraining.

## 0. Inputs (PC paths are set by the WSL thread)

| var | what |
|---|---|
| `PRED` | CTI posterior trace CSV from the deployed model (same file as the e2e PPO runs) |
| `EFFECT` | **corrected** effect matrix (§17). The old file must not be used |
| `RES` | resource/cost table (e2e, n=6) |
| `TM` | timing model JSON. It must have recon times for every run that has recon_scan; the CLI now refuses a file that lacks them |
| `OD` | observe-delay JSON (member_passive only): a list, {"samples": [...]}, or the raw measurement {"hops": [{"d_wire_s": ...}]} |

## 1. Commands

```bash
source ~/tifs/env.sh; cd ~/tifs/MTD_full_testbed/dvd_lite/dvd_attacks_lpc
COMMON="--pred $PRED --effect $EFFECT --resources $RES --timing-model $TM \
  --stop-rule first_contact --eval-context flight --train-profile A2 \
  --attack-surface outsider_active --action-space rate --reward R \
  --budgets 0.25,0.5 --seeds 10 --val-frac 0.2 --iters 300 --eval-reps 20 --attacker-levels \
  --exclude fc_stream_div"   # no-op in closed loop 2 (572 moves, none acknowledged); its effect cell is invalid

# (a) timing calibration, about 1 minute: confirms the s/iter used in §3
python mtd/multi_mtd_ppo.py $COMMON --seeds 1 --iters 5 --budgets 0.5 --out ~/tifs/runs/rate/calib

# (b) main run (primary analysis)
python mtd/multi_mtd_ppo.py $COMMON --out ~/tifs/runs/rate/main

# (c) secondary checks, reported only in the appendix
python mtd/multi_mtd_ppo.py $COMMON --rate-schedule periodic --out ~/tifs/runs/rate/periodic
python mtd/multi_mtd_ppo.py $COMMON --decision event --confirm 2 --p-conf 0.5 --out ~/tifs/runs/rate/event
python mtd/multi_mtd_ppo.py ${COMMON/outsider_active/member_passive} --observe-delay-samples $OD --out ~/tifs/runs/rate/member
```

These are left at their defaults on purpose:
- `--gamma` is 1.0 for the rate action. The budget is an undiscounted time average, so discounting would under-weight early defence.
- `--rho-max` is 0.05/s, i.e. at most one move per 20 s per mechanism. It is an assumption, tied to the measured reconnect p95 of 3.0 s and the 5 s C2 limit.
- `--hop-overlap` takes HOP_OVERLAP_S from tifs/hop.py. Set that to ≥ 3.1 s, from the measured reconnect max of 3.11 s.
- The A2 base-failure retry is on. `--legacy-a2-base` is only for reproducing the old runs.

## 2. Seeds and selection

- PPO uses training seeds 0–9, at each budget, with a split seed of 0 and 20 % of the training runs held out for validation.
- The policy is chosen per budget **before the test runs are opened**. It is the seed whose greedy policy is budget-feasible on the validation runs and has the median validation R (the lower median when there is a tie). This is the same rule as EVAL_CRITERIA §4, with R in place of breach.
- Evaluation uses the test runs with 20 replays each. Every arm shares the same random draws (common random numbers).

## 3. Baselines (both computed in the same run, on training runs only, tuned on the same objective as PPO: 1 − R)

| name in report | what | source |
|---|---|---|
| `constant_rate_f{b}` | best budget-feasible constant per-mechanism rate vector. It comes from a grid search with coordinate passes; a FlipIt-style periodic or exponential defender (van Dijk et al., J. Cryptology 2013) | rate_policy.best_constant_rate |
| `myopic_rate_f{b}` | closed-form myopic optimum ρ* = clip((1/g)·ln(b·g·(S+δ)/(μc)), 0, ρmax), using the CTI belief b, with μ tuned to the budget | rate_policy.best_myopic |
| `best_feasible_static_f{b}`, `best_feasible_threshold_f{b}`, URS | the existing level baselines, kept so results can be compared with the e2e results | multi_mtd_ppo |

## 4. Expected time

- **Measured here:** about 1,100 env steps/s per core on a synthetic 270-window trace, i.e. 3.9 s per iteration of 16 episodes.
- **Real traces:** with about 300 windows per episode, that gives roughly 20–25 min per seed and budget on one core.
  - 20 trainings (10 seeds × 2 budgets) take about 7–8 core-hours, plus about 1 h for the baselines and the attacker-level evaluation.
  - On 8 parallel processes (one per seed) this is about **1.5–2 h** for the main run (b), and about the same again for each run in (c).
- **Recheck with (a)** before planning: if the calibration gives s/iter × 300 × 20 / cores above 4 h, ask the person whether to run (c) at all.
- **Cleanup:** after the analysis, delete the PPO checkpoints of non-selected seeds and the calibration folder. This is the standing rule to remove data with no further use.

## 5. Decision rule (fixed now, before any result)

- **Primary endpoint:** resilience R on held-out test runs, at budget **0.5**, against attacker A2.
- **Comparisons:**
  - The selected PPO is compared with `constant_rate_f0.5` and with `myopic_rate_f0.5`.
  - Each comparison reports the paired mean difference in R, with the trajectory-cluster bootstrap 95 % CI (`paired()`, 5,000 resamples).
- **"PPO beats both"** is claimed only if all four conditions hold:
  1. Both Holm-adjusted lower CI bounds are **> 0**. With 2 comparisons, each must exclude 0 at α = 0.025.
  2. Both point differences are **≥ 0.01 in R**. This minimum meaningful difference is an assumption, set before the results.
  3. PPO is budget-feasible on the test runs (feasible_all).
  4. The PPO breach rate is non-inferior to each baseline: the upper 95 % CI of (PPO − baseline) breach is **≤ +0.02**.
- **Budget 0.25:** reported with the same rule as a secondary result, with no claim if only one budget passes.
- **Other outcomes:**
  - If PPO beats only one of the two, the paper says exactly that.
  - If PPO beats neither, the honest statement is that the closed-form rate is sufficient. The theory section (convex vs concave gain) then explains why.
- **Simulator results alone are not the paper claim.** A pass here only justifies proposing a new pre-registered closed loop on the real testbed, which needs the person's yes.
- **Deviations:** any change after the start (flags, seeds, a rerun after an error) is logged in docs/OVERNIGHT_LOG.md with its reason. A rerun after an error replaces the run and does not add to it.
