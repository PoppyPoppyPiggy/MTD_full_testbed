# Algorithm review (2026-12-15)

Three read-only reviews: the CTI classifier, the MTD policy (PPO-Lagrangian) and the closed loop. All checks
were offline (smoke data in /tmp, no traffic to the testbed). The smoke "real" campaigns are stitched from the
same singles, so smoke accuracies are not evidence. Only the measured pipeline output counts.

Status: **fixed** = changed in code; **reported** = now measured in the output, no code change to the method;
**open** = a follow-up for the paper, not done.

## 1. CTI classifier (`cti/train_eval_scenario.py`, `cti/augment_flows.py`)

| # | Finding | Status |
|---|---|---|
| C1 | Stage-1 "out-of-fold" probabilities leaked for augmented rows. Folds were grouped by run_id, but an augmented flow is made of copies of single runs that sat in the training folds. Smoke: OOF accuracy 0.99 grouped by run vs 0.74 source-disjoint. | **fixed**: every augmented row records `source_run`; OOF folds are grouped by source run |
| C2 | Pre-attack windows carried the run's scenario label, although nothing is identifiable before the first step. | **fixed**: scenario = "none" before the first attack step (augmented and real runs) |
| C3 | Single-run windows were labelled scenario/next = "none" and contradicted near-identical augmented windows. | **fixed**: stage 2 is fit on scenario flows only |
| C4 | Scenario accuracy at early steps has a hard ceiling (several scenarios share the prefix), and accuracy alone hides it. | **reported**: prefix-oracle bound 1/\|consistent scenarios\| and probability mass on the consistent set, per step |
| C5 | The probabilities fed to the policy were not checked for calibration. | **reported**: Brier, ECE, NLL and reliability bins for P(technique) and P(scenario); notebook §5 plots the reliability curve |
| C6 | Time to identify counted from the first attack window and dropped runs never identified. | **fixed**: counted from the window at which the prefix becomes unique; never-identified runs reported as censored |
| C7 | The policy is trained on P3 out-of-fold outputs but deployed with the model fit on all runs (sharper outputs). | **open**: calibrate both, or compare P3 OOF vs deployed outputs on closed-loop pcaps |
| C8 | Training data has no MTD active; MTD changes the traffic the CTI sees. | **open**: re-featurise closed-loop pcaps and compare CTI accuracy with MTD on/off |
| C9 | Referee question: why not an HMM forward filter over the known scenario graph, or a GRU/TCN? | **open**: add as baselines |
| C10 | BRANCH hard-coded | **fixed**: from `tifs.scenarios.branch_prefixes()` |

Checked and fine: the 32 base features are traffic counts; identity/time columns are excluded; EWMA/cummax are per run;
P3 augmentation uses singles only, so no test campaign leaks into augmentation.

## 2. MTD policy (`mtd/multi_mtd_ppo.py`)

| # | Finding | Status |
|---|---|---|
| P1 | Evaluation used argmax only, with no feasibility check. | **fixed**: greedy (deployed) and stochastic evaluation, per-resource feasibility flags, share of feasible seeds |
| P2 | Shadow-price units: per-episode breach vs per-step cost sum; dual step divided by the budget; last-iterate λ. | **fixed**: cost u/horizon (λ = breach probability per unit of time-averaged use), budget-independent dual step, λ averaged over the last 50 iterations, mean ± 95% CI over seeds; advantage scaled by 1/(1+Σλ) |
| P3 | With h = ∞ (scripted attacker never re-discovers) the intensity of moving mechanisms buys nothing: the problem degenerates. | **reported**: stated in the report notes; the `--rediscover-s 60` run is the intensity trade-off result |
| P4 | No budget-feasible static baseline. | **fixed**: best feasible static intensity vector (greedy, training runs) and the threshold rule restricted to it, per budget; `vs_best_feasible_static` |
| P5 | The action at t acted on the same window it was computed from. | **fixed**: one decision period of delay (acts on window t+1) |
| P6 | Policy evaluated on its training runs. | **fixed**: 30 % of runs per scenario held out; training-run numbers reported separately |
| P7 | Breach looked only at the last step. | **fixed**: kill chain (every step must succeed); runs whose steps do not all appear are dropped and listed |
| P8 | A new stop draw for every new (mechanism, level). | **fixed**: one draw per mechanism per step, raised conditionally when a higher level is used |
| P9 | `load_resources` let ground rows overwrite flight rows (also the flight mask). | **fixed**: per-context costs and gaps; the flight mask uses flight gaps |
| P10 | torch used every core next to the testbed. | **fixed**: one thread; environment reads numpy arrays instead of pandas rows |
| P11 | Resources may be collinear (shadow prices not separately identifiable). | **reported**: correlation matrix of the measured costs |

## 3. Closed loop (`mtd/closed_loop.py`, `mtd_internal/multi_mtd.py`)

| # | Finding | Status |
|---|---|---|
| L1 | On an error the loop waited up to 600 s for the attacker before reverting MTD; a failed attacker counted as "defended". | **fixed**: revert first; `error`, `attacker_error`, `attacker_alive_at_end`, `valid_run`; the notebook counts valid runs only |
| L2 | Decoy redirect exempted only the wired GCS; port-hop REJECT reset established sessions. | **fixed**: allow-list (wired + Wi-Fi GCS, FC, SIM) before the decoy redirect; REJECT on NEW connections only |
| L3 | Intensity changes of static mechanisms were applied only at the next move time (up to 120 s) but logged at once. | **fixed**: static mechanisms re-applied immediately when switched on or when the level changes |
| L4 | `fc_stream_div` off left the randomised rates. | **reported**: recorded in the log (rates persist until the SITL reset of the next run) |
| L5 | Slow applies blocked the loop and were not measured. | **reported**: `mtd_step_ms` and `skipped_windows` per decision |
| L6 | The decision read the last window right when it closed (packets still in the buffer). | **fixed**: 0.4 s grace after a window closes |
| L7 | The RF used every core next to the capture threads. | **fixed**: `n_jobs = 1` at inference |
| L8 | A dead capture thread was silent. | **fixed**: `capture_events` in meta; packets per capture per decision |
| L9 | Live `static_network` ignored the flight mask. | **fixed** |
| L10 | Hysteresis ON 0.45 / OFF 0.30 has no effect on levels {0, .5, .75, 1}; no minimum dwell time. | **open** |
| L11 | Rule swaps are flush-then-add (brief gap). | **open**: `iptables-restore --noflush` |
| L12 | `t_respond` counts from the decision, not from when the rules are in place. | **open**: use the `t` of `mtd_actions` |
| L13 | A mode change caused by a C2 failsafe could be credited to the attacker. | **open**: compare the new mode with the attacker's commanded mode |
