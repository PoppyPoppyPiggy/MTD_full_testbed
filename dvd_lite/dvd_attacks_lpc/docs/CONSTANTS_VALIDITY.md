# Validity of weights and constants (2026-12-15)

Every number that shapes a result. For each one: its value, where it lives, and its **basis**:

- **S** standard or specification, with a source
- **M** measured on this testbed
- **D** design choice, stated as such in the paper
- **T** tuned or assumed (needs a sensitivity result)

The sensitivity numbers come from `tools/weight_validity.py` → `results/weight_validity.json`, shown in notebook §11.

## 1. Reward weights: what the sweep shows

The sweep crosses every weight of each reward family, under two calibrations ("paper" = attack base rate 0.25, "dvd0" = 0). There are 3 seeds per configuration (5 for S3).

| family | weights varied | breach across all configs | cost across all configs | decisive weights |
|---|---|---|---|---|
| S1 manuscript weighted sum | λ_C ∈ {0.05, 0.5, 2}, terminal scale ∈ {0.1, 1}, B_mtd on/off, r_surv on/off | 0.000 – 0.000 | 2.3 – 3.7 (static policy: 0.25–0.29) | **none** |
| S2 potential-based shaping (PBRS) | λ_C ∈ {0.05, 0.5, 2}, breach penalty ∈ {100, 800} | 0.000 – 0.013 | 0.8 – 3.0 | λ_C on cost only; breach penalty has **no effect** |
| S3 CMDP (Lagrangian) | budget ∈ {0.5, 1, 2} × static cost | 0.000 – 0.112 | 0.02 – 0.30 | budget, under the "paper" calibration (breach, cost and P(defence) all decisive) |

What this means:

- **The manuscript's reward weights cannot be defended as tuned values, and they do not need to be.**
  - Across all 24 S1 settings and both calibrations, the learned policy reaches breach 0.
  - It pays 8–13× the static policy's cost.
  - No weight moves cost or P(defence) beyond seed noise. The terminal breach term dominates, and every setting collapses to "defend at maximum".
  - So the weights are not identifiable from behaviour, and the trade-off they claim to express does not happen.
- **The S2 breach penalty (100 vs 800) is inert.** Only λ_C trades cost against defence.
- **The CMDP budget is the one knob that moves the trade-off as intended.**
  - It is decisive for breach, cost and P(defence) under the paper calibration.
  - It is expressed in measured units: a fraction of measured resource use.
  - This is the evidence for replacing the weighted-sum reward with the resource-constrained formulation (multi_mtd_ppo.py). The weights become budgets, which have a physical meaning, and shadow prices, which are an output, not an input.
- Under dvd0, the S3 budget effect (Δbreach 0.03) is within seed noise (2 SD = 0.075). More seeds are needed before claiming a budget-breach curve there.

## 2. Constants by component

### Safety and protocol (S)

| constant | value | where | source |
|---|---|---|---|
| FS_GCS_TIMEOUT_S | 5 s | tifs/config.py | ArduPilot Copter parameter docs (FS_GCS_TIMEOUT default) |
| HEARTBEAT_HZ | 1 Hz | tifs/config.py | MAVLink common message set |
| jitter estimator gain | 1/16 | tifs/metrics/network.py | RFC 3550 §6.4.1 |
| IPDV, PDV vs segment minimum | definitions | tifs/metrics/network.py | RFC 3393, RFC 5481 |
| report quantiles | p50 / p95 / p99 | tifs/metrics/network.py | D: high percentiles, as used for PDV in RFC 5481 |

### Network metric parameters (D, tested)

| constant | value | sensitivity (attack phase, 16 recorded runs) | verdict |
|---|---|---|---|
| CLOCK_STEP_S (SITL clock-step threshold) | 0.3 s | 0.15 and 0.5 give identical PDV/jitter. At 1.0 the steps are missed: PDV p95 jumps 6 ms → 1.6 s | **inside a stable plateau (0.15–0.5)** |
| STEP_CONFIRM | 10 samples | 5 and 20: identical | robust |
| MAX_GAP (sequence tracker) | 32 | 16: one run gains 4.4 % false loss. 64: medians move 0 → 0.13 %, run ranking of loss ρ = 0.79 | **sensitive at the tails**: 32 is 1/8 of the 8-bit sequence space; kept, and loss is always reported next to the delivery deficit, which does not use MAX_GAP |
| STREAM_IDLE_S | 2 s | 5 s: robust. 1 s: streams split and clock-step count changes (ρ = 0.28) | keep ≥ 2 s (= 2 heartbeat periods) |

### Resilience parameters (D, tested)

The conclusion is the ranking of attacks by loss area. Default loss area per attack:

| attack | loss area |
|---|---|
| param_extract | 8.8 |
| mission_extract | 2.6 |
| recon_scan | 0.9 |
| link_flood | 0.8 |
| others | < 0.2 |

| constant | value | one-at-a-time change | Spearman ρ of the attack ranking | verdict |
|---|---|---|---|---|
| heartbeat age still "continuous" | 1.5 periods | 1.0 / 2.0 | 1.00 / 1.00 | robust |
| expected packets floor | 0.9 × nominal | 0.8 / 1.0 | 0.96 / 0.89 | robust at 0.8. At 1.0, normal rate jitter counts as loss, so it should not be 1.0 |
| recovery level | 0.95 Q0 | 0.90 / 0.99 | 1.00 / 1.00 | robust (at 0.99, 5.6 % of runs are "not recovered") |
| recovery hold | 5 s | 3 / 10 s | 1.00 / 1.00 | robust |
| post-attack horizon | 15 s | 10 / 30 s | 1.00 / 0.93 | 30 s runs past the recorded tail of single runs (47 % "not recovered" because the data ends). 15 s is the longest horizon every run set has |

### CTI classifier (D / T)

| constant | value | basis | status |
|---|---|---|---|
| window | 1 s | D, = heartbeat period | — |
| RF trees, min leaf, class weight | 300, 2, balanced_subsample | D (common defaults) | not tuned; no hyper-parameter search, so no selection bias |
| stage-1 OOF folds / trees | 5, 150 | D | grouped by source run (review fix C1) |
| EWMA half-lives | 10 s, 60 s (features); 60 s (P1) | T | **open: sensitivity after step 04 on real campaigns** (smoke data is stitched and leaky) |
| augmentation | 700 flows; lead-in 10–25 s, gaps 5–20 s, keep 60–100 %, time warp 0.8–1.25, lognormal σ 0.1 | T | **open: P1 with source-disjoint augmentation vs real runs; augmentation size sweep** |

### MTD mechanisms and policy

| constant | value | basis | note |
|---|---|---|---|
| intensity levels | {0, 0.5, 0.75, 1} | D | coarse grid; effect measured per level only for rate_limit (other mechanisms at 1.0) |
| move period T(l) | 220 − 200 l s (120 s at 0.5, 20 s at 1.0) | D, **no source (flagged 2026-12-23)** | matters only for attackers that re-discover (h < ∞). With h = ∞, intensity buys nothing (see ALGORITHM_REVIEW P3). No reference or measurement backs the formula or the 20 s minimum; it bounds what any policy can do against the A2 retry (0.16 s after a rescan, `docs/RECON_AS_IMPLEMENTED.md`). To be replaced by a measured cost curve (member failures / C2 gap per period) before it is used in a new result |
| hop overlap HOP_OVERLAP_S | 3.0 s until 2026-12-23, 3.2 s for new runs | M (2026-12-23) | ≥ max member reconnect after a hop (74 slot hops: median 1.92, p95 3.00, max 3.11 s; set by the member's 3 s probe period) + clock skew 0 (shared host clock). Finished results used 3.0 (3/200 member failures at level 1.0); not re-run |
| P(stop) for a re-discovering attacker | 1 − exp(−h/T) | D (Poisson move times) | h = 60 s run reported |
| rate_limit strictness | 10(1.5 − a) new conn/s, 400(1.5 − a) pkt/s | D | effect measured per level |
| ON / OFF thresholds | 0.45 / 0.30 | D | no effect on the level grid (review L10, open) |
| budgets | 0.1 / 0.25 / 0.5 of all-mechanisms-at-max use | D, measured units | swept; shadow prices are the output |
| PPO | γ 0.995, GAE λ 0.95, clip 0.2, entropy 0.01, lr 3e-4, 4 epochs, minibatch 512, 128 hidden, 16 episodes/iteration, 300 iterations | D (common PPO defaults) | not tuned |
| dual step η, λ averaging | 2.0, last 50 iterations | D | reported as mean ± 95 % CI over seeds |
| feasibility tolerance | +0.02 of the budget | D | — |
| held-out share | 30 % of runs per scenario | D | — |
| decision grace | 0.4 s | M-guided (tcpdump -U buffer + pipe) | — |
| effect matrix repetitions | 1 per (mechanism, technique) in pipeline4 | **weak** | stop probabilities are 0/1 estimates. **Open: ≥ 3 repetitions, or report Wilson intervals** |

## 3. What a reviewer can be shown

1. No reward weight of the manuscript changes the outcome (§1). The paper drops them for measured budgets.
2. Every metric threshold either comes from a standard, or sits inside a plateau where the conclusion (the attack ranking, the PDV level) does not change. The ranges are in the tables above.
3. The places where a constant does matter are listed with the reason and the safe side:
   - CLOCK_STEP_S ≥ 1 s
   - MAX_GAP at the tails
   - expected packets floor = 1.0
   - post horizon > recorded tail
4. Still open:
   - CTI half-lives and augmentation (after real campaign data)
   - effect-matrix repetitions
   - more seeds for S3 under dvd0
