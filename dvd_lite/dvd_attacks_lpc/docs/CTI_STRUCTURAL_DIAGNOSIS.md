# Why the 40-flow identification stayed above ECE 0.10: structural diagnosis and fixes

Date: 2026-12-16. Data: `data/cti_windows_flows40.csv` (148 measured runs on 39 flows + single-technique runs).
Code: `cti/flow40_diag_run.py` (diagnostic variants), `cti/flow40_diag_alt.py` (fixed protocol and classifier
alternatives), `cti/flow40_diag_analyze.py` (all analyses and figures). Results: `results/flow40_diag/diagnosis.json`.
Figures: `fig_diag_factors`, `fig_diag_reliability`, `fig_diag_shift`, `fig_diag_alt` (gallery and `results/flow40_diag`).

All numbers: causal TCN, GroupKFold(5) by run, 3 seeds, mean ± s.d. over the 15 fold × seed models, attack windows of
the test runs, ECE with 15 equal-width bins unless stated.

## 1. Correction of the earlier explanation

The earlier report attributed the ECE floor to flows that share a prefix and cannot be told apart early. That limits
**accuracy**, not calibration: a predictor that spreads its mass uniformly over the flows consistent with the observed
technique prefix is calibrated (ECE 0.053, at the estimator floor 0.055) and more accurate (0.382) than the trained
model (0.275). The excess ECE therefore has other causes, measured below.

## 2. Diagnostics (D1–D7)

| | Check | Result |
|---|---|---|
| D1 | ECE estimator floor | A perfectly calibrated predictor with the model's confidences scores 0.013 when windows are independent and **0.055** when the windows of one (run, step) segment share their outcome (p95 0.086). Debiased L2 CE (Kumar et al. 2019) and classwise ECE reported alongside. |
| D2 | Reference over compatible flows | Uniform over flows consistent with the true prefix: acc 0.382, ECE 0.053, NLL 1.69. The model puts **19 %** of its mass on flows the observed prefix already excludes; 96 % of its errors fall inside the compatible set. |
| D3 | Oracle technique | Technique head accuracy **0.978**. Adding the true technique as input does not help the flat flow head (acc 0.290, ECE 0.112 after measured-run calibration); the technique sequence alone gives acc 0.313. The flow head, not technique recognition, is the bottleneck. |
| D4 | Reliability by step | Over-confident at steps 2–3 (confidence − accuracy +0.22), under-confident at step 5; one global temperature cannot fix both. Step-wise temperature: 0.106 → 0.102. |
| D5 | Distribution shift | A window classifier separates augmented from measured windows with AUC **0.99**; measured training vs test runs AUC 0.45 (no shift between measured runs). The early-stopping / calibration split is **93 % augmented** (7 % measured), and its temperature (1.07) differs from the one fitted on measured runs (1.81). |
| D6 | Learning curve in measured runs | Accuracy 0.16 (0 per flow), 0.31 (≤ 1), 0.29 (≤ 2), 0.275 (all, ~76 runs). More measured runs do not raise accuracy; accuracy on the measured training runs is 0.51 vs 0.275 on test runs, so the weight-5 measured runs are memorised. |
| D7 | Dwell-gap windows and step weighting | 47 % of attack-labelled windows have no attacker packets, and step 1 holds 35 % of the windows. Neither drives ECE: gap 0.114 vs active 0.116 (after measured-run calibration); window- vs step-segment-weighted ECE 0.175 vs 0.182. Both are reported separately from now on. |

## 3. Contribution of each cause (same test runs)

| Step | ECE | Accuracy (window / segment) | NLL | Final-window accuracy |
|---|---|---|---|---|
| Current: temperature on the validation split (93 % augmented) | 0.175 ± 0.028 | 0.275 / 0.298 | 2.41 | 0.78 |
| Temperature on held-out measured runs | 0.106 ± 0.017 | 0.275 | 2.25 | 0.78 |
| Early stopping **and** calibration on measured runs (retrained) | 0.105 ± 0.036 | 0.276 / 0.290 | 2.38 | 0.72 |
| + augmentation fix (all 40 flows augmented) | 0.098 ± 0.020 | 0.309 / 0.338 | 1.91 | 0.85 |
| + per-flow loss balancing | 0.100 ± 0.022 | 0.310 / 0.342 | 1.89 | 0.85 |
| **Hierarchical head** (position in the graph + next technique) | **0.078 ± 0.016** | **0.329 / 0.366** | **1.77** | **0.88** |
| Hierarchical + top-label isotonic (measured runs) | **0.057 ± 0.013** | 0.340 | – | – |
| Masked flow head, decoded prefix | 0.063 ± 0.019 | 0.257 / 0.276 | 1.98 | 0.75 |
| Masked flow head, true prefix (bound) | 0.060 ± 0.019 | 0.305 / 0.343 | 1.69 | 0.92 |
| Technique prefix alone (n-gram baseline) | 0.055 ± 0.026 | 0.327 / 0.339 | 1.97 | 0.78 |

Calibration error is attributed in this order: calibration-set shift −0.069, augmentation fix −0.007 (with +0.033
accuracy and −0.47 NLL), output structure (hierarchical) −0.020, isotonic −0.021.

### The augmentation "gap" was a code issue

The 9 flows without augmented sequences all contain `waypoint_inject`. Its single-technique runs have 1–2 attack
windows, and `augment_flows.Banks` dropped segments shorter than 3 windows, so `make_aug` skipped every flow that
contains it. `augment_flows.MIN_SEG` now controls this (1 in the fixed protocol); no extra collection is needed.

## 4. Structural alternatives (all classifiers)

- **Masked output.** The flow softmax is restricted to the flows consistent with the technique prefix: true prefix in
  training, the prefix decoded causally from the model's own technique head at test time (a technique enters after it is
  the top class with p > 0.5 in 2 consecutive windows). Calibration is good (0.063), but decoding errors (prefix
  correct in 87 % of windows) cost accuracy and the final-window accuracy (0.75). With the true prefix it is the best
  bound (final 0.92), so the masking is limited by prefix decoding, not by the head.
- **Hierarchical.** Head 1 predicts the position in the attack graph (the technique prefix seen so far, 58 positions;
  accuracy 0.987, ECE 0.005), head 2 the next technique or END. P(flow) = Σ over positions on the flow's path of
  P(position) · P(next) / (number of flows sharing that position and next). It predicts only what is identifiable
  from the past and spreads mass over the flows that the next step will separate, so it is the most accurate and best
  calibrated variant without an oracle. **Recommended**, with top-label isotonic fitted on held-out measured runs.
- **Graph-constrained forward filter.** Kept as a non-learned baseline only (accuracy 0.338, ECE 0.097, final 0.94).

## 5. Early classification (ETSC / ECTS-benchmark protocol)

Decision rule per test run: the first attack window whose top probability reaches τ (τ chosen on the calibration
runs by the harmonic mean HM of accuracy and 1 − earliness).

| Model | Accuracy at decision | Earliness | HM | ASAP accuracy | ALAP accuracy |
|---|---|---|---|---|---|
| Flat (fixed protocol) | 0.50 | 0.59 | 0.43 | 0.05 | 0.85 |
| Hierarchical | 0.52 | 0.62 | 0.43 | 0.07 | 0.88 |
| Hierarchical, balanced | 0.55 | 0.63 | 0.44 | 0.07 | 0.87 |
| Masked (true prefix, bound) | 0.59 | 0.62 | 0.46 | 0.05 | 0.92 |
| Technique prefix alone | 0.65 | 0.66 | 0.45 | 0.05 | 0.78 |

The early-decision trade-off is close across models; the hierarchical head gains at the end of the attack (ALAP) and in
calibration, not in earliness.

## 6. Protocol changes adopted (see `docs/RELATED_PROTOCOLS.md`)

| Element | Before | Now | Source |
|---|---|---|---|
| Split | GroupKFold by run | unchanged; folds also checked for flow coverage (each test fold 19–24 flows, training folds 39–40) | Tiresias (by machine), ETSC (per vessel) |
| Early stopping | 15 % random split of all training sequences (93 % augmented) | 15 % of the measured training runs, loss = NLL | Guo 2017; Ovadia 2019 |
| Calibration | same split as early stopping | 25 % of the measured training runs, held out of training; temperature, top-label isotonic and Platt compared | Guo 2017; ECTS benchmark (disjoint calibration set) |
| Calibration metrics | ECE (15 bins) | + equal-mass ECE, debiased L2 calibration error, classwise ECE, NLL, Brier, estimator floor | Kumar 2019; Ovadia 2019 |
| Weighting | windows | windows and step segments (each (run, step) weighted equally); dwell-gap windows reported separately | – |
| Early classification | accuracy by steps seen | + earliness, HM, ASAP / ALAP / threshold baselines | ETSC; ECTS benchmark |
| Baselines | ML models | + technique-prefix (n-gram) baseline, graph filter, uniform over consistent flows | Tiresias |
| Shift | – | adversarial validation (augmented vs measured, measured train vs test) | Ovadia 2019 |

Not adopted, with reason: ml_edm (no license) and ETSC (GPL-3.0) code is not copied; their metrics are reimplemented.
aeon TEASER needs equal-length series, so it is left out.

## 7. Next steps

1. Use the hierarchical head with measured-run early stopping and isotonic calibration in `cti/flow39_eval.py`
   for all sequence models (TCN, GRU, Transformer) and report the comparison table there.
2. Report the bootstrap CI by run and Wilcoxon-Holm tests across fold × seed for the main comparisons.
