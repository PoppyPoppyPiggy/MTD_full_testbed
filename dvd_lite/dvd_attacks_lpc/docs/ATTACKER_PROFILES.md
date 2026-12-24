# Attacker profiles A1 / A2 / A3 (offline, trace replay)

Code: `tifs/attacker/profiles.py` (attacker state machine), `mtd/attacker_env.py` (TraceEnv + profile),
`tools/attacker_compare.py` (evaluation), `tests/test_attacker.py`.  Result: `results/attacker_compare/`
(`attacker_compare.json`, `stop_causes.csv`, `attacker_decision_log.csv`); sensitivity `attacker_compare_h30`,
`attacker_compare_h120`; figure `fig_attacker_profiles`.

| Profile | Behaviour |
|---|---|
| A1 scripted | one attempt per kill-chain step while the recorded step runs; a stop ends the attack (= TraceEnv) |
| A2 branch switching | a stopped step is retried up to k = 2 times; after a moving mechanism it first re-discovers the target (h s) and uses it at once (a move must fall inside the attempt itself); then it switches to another branch at the deepest of the 20 branch points of the 40-flow graph with an untried technique (backtracking if needed). Rule: highest no-MTD success of the next technique, then the shortest completion, random only among exact ties. Every decision is logged with a reason code (`retry:rediscover_moved_target`, `retry:stopped`, `switch:retries_exhausted`, `switch:backtrack_no_branch_left`, `give_up:no_untried_branch`). Time budget 600 s from attack start. |
| A3 best response | A2 + the scenario and start delay (0, 15, 30, 60, 90 s) that maximise breach against the fixed policy, searched on the training runs and reported on held-out runs of that scenario |

Re-discovery time h: median of the measured `recon_scan` step durations (until 2026-12-23 `mavlink_fingerprint` was pooled in, which made h too small) of the 39 x 3
collection (`rediscover_from_runs`); until that exists h = 60 s, reported as "assumed, not yet measured".

Resilience index per episode: R = mean over the attack horizon of (1 - legitimate requests unavailable) x
[objective not yet reached] (normalised area under Q(t)).

## Results (h = 60 s assumed, budget 0.25, held-out runs x 20, CRN)

| Policy | A1 breach | A2 breach | A3 breach | R (A2) |
|---|---|---|---|---|
| no MTD | 1.00 | 1.00 | 1.00 | 0.13 |
| best static searched vs A1 (ip_shuffle 1.0) | 0.00 | 0.66 [0.58, 0.73] | 0.70 | 0.77 |
| best static searched vs A2 (mav_decoy 0.5) | 0.00 | 0.00 | 0.00 | 1.00 |
| PPO seed 0 / 1 / 2 (trained vs A1) | 0 / 0 / 0 | 0.39 / 0 / 0 | 0.55 / 0 / 0 | 0.82 / 0.99 / 0.88 |

* Against the reactive attacker A2, ip_shuffle alone no longer suffices (breach 0.66; 0.89 with h = 30 s,
  0.25 with h = 120 s).  The result therefore depends on h, which the 39 x 3 collection will measure.
* But a different single mechanism, mav_decoy at 0.5, still stops every branch (A2 runs through all 7 branches
  and gives up).  PPO never beats the best static policy in breach; it costs R (p < 10^-17, Wilcoxon on CRN).

## Why single mechanisms dominate

1. **Effect matrix is binary.**  `mtd_effect_matrix.json` has one repetition per (mechanism, technique)
   (`--reps 1`), so every stop probability S is 0 or 1.  mav_decoy, ip_shuffle and src_quarantine have S = 1 for
   most techniques: once the right mechanism is on, the model has no residual success.
2. **Moving mechanisms vs. h.**  P(move between discovery and use) = 1 - exp(-h / T(l)), T = 220 - 200 l.
   At l = 1 (T = 20 s) and h = 60 s this is 0.95 per step; a 3-step chain survives with 0.003.  A1 never
   re-discovers (h = inf), so any level stops it.  Table: `decomposition.ip_shuffle` in the JSON.
3. **Static mechanisms have no counter-move in the model.**  The scripted tool connects to the decoy and is
   blocked by quarantine; a real attacker would fingerprint the decoy or change source address.  A2 only
   re-routes through the graph, and every branch needs MAVLink access, which the decoy blocks.

Stop causes (`stop_causes.csv`): vs ip_shuffle the failures spread over mavlink_fingerprint, mode_inject,
param_extract; vs mav_decoy they are all MAVLink-dependent techniques (param/mission/mode/link_flood).

## What would make the comparison informative (needs the testbed)

* Repeat the effect matrix with >= 5 repetitions per cell to get stop probabilities, not 0/1.
* Measure counter-moves for static mechanisms: decoy detection after fingerprinting, quarantine evasion by a new
  source address, and include them in A2.
* Train PPO against A2 (train() of multi_mtd_ppo.py runs on ProfileEnv unchanged) once 1-2 are in.

## Follow-up measurements (approved 2026-12-16, `infra_wsl/followup_pipeline.sh`)

Runs automatically after the 39 x 3 collection, in this order:

| step | script | output |
|---|---|---|
| CTI re-calibration (GPU, background): validation share 0.3; temperature, top-label isotonic, both; the calibrator applied is chosen on a 2-fold cross-fit over validation runs, never on test runs | `cti/flow39_eval.py --val-frac 0.3` | `results/flow40_eval_real_cal` |
| effect matrix, 5 repetitions per cell, cell order shuffled per repetition (seed 2026); environment failures (tool not started, vehicle not ready, no-MTD reference failed) measured once more, old row kept as `superseded` | `mtd_internal/measure_mtd_effect.py --reps 5 --shuffle-seed 2026 --remeasure-env-errors` | `results/mtd_effect_matrix_r5.json`, `_ci.json/.csv` (Wilson 95 %) |
| counter-moves, 20 trials each with the mechanism on, shuffled with controls: decoy identification (rule fixed in advance: param_count < 300 or no ATTITUDE) and bypass (full TCP sweep of the CC, real endpoint = param_count >= 300); quarantine evasion from a fresh non-allow-listed address | `mtd_internal/measure_countermoves.py --n 20` | `results/mtd_countermoves.json` |
| PPO-Lagrangian trained against A2 (h = measured median recon time, measured counter-moves, 600 s budget), budgets 0.1 / 0.25 / 0.5 x 10 seeds | `mtd/multi_mtd_ppo.py --attacker A2` | `results/multi_mtd_A2` |
| closed loop repetitions 1-4 of none / static_all / threshold / ppo (seed 5 + rep; rep 0 = pipeline 5) | `mtd/closed_loop.py` | `data/mtd_closed_loop` |
| tests: Cochran Q + exact McNemar (objective reached), Friedman + Wilcoxon (R, q_min, loss area), Holm | `tools/closed_loop_stats.py` | `results/closed_loop_stats.json` |
| A1/A2/A3 comparison incl. PPO-A2, CRN-paired, Holm over seeds | `tools/attacker_compare.py --ppo-a2-dir ... --countermoves ...` | `results/attacker_compare_v2` |

Counter-move model in A2/A3 (`tifs/attacker/profiles.py`): a decoy stop is noticed with p_detect after t_detect;
noticed -> bypass with p_bypass (decoy no longer applies) or leave the branch at once; not noticed -> the attacker is
deceived for the rest of the episode.  A quarantine stop is followed by a new source address that evades with
p_evade.  Not measured: impersonating an allow-listed member (FC/GCS/SIM address) - an address conflict would
disturb the running simulator; joining the C2 Wi-Fi (allow-listed subnet) needs the PSK, which is the threat model of
the Wi-Fi mechanisms.

Limitation: the defender observes the CTI outputs of the recorded run; after an A2 switch the real CTI would
see the new technique, so A2 results lean in the attacker's favour for CTI-driven policies.
