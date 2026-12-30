<!-- copied from results/flow40_eval_v2/report.md (cti/flow40_eval_v2.py --report); 5 folds x 3 seeds -->

> The RF, XGBoost, MiniRocket and n-gram rows were not compared under equal conditions with the neural models. Do not quote them against the TCN; see `docs/CTI_COMPARISON.md`.
# 40-flow identification, revised protocol

GroupKFold(5) by run × seeds; early stopping and calibration on held-out measured runs; augmentation for all 40 flows. Attack windows of the test runs. Calibrated = temperature then top-label isotonic (both fitted on the calibration runs); `temp` = temperature only.

| Model | n | Acc (window) | Acc (segment) | Top-3 | Final-window acc | ECE iso | ECE temp | ECE segment (iso) | Debiased L2 CE (iso) | Classwise ECE | NLL (temp) | Brier (temp) | Early acc | Earliness | HM |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| tcn_hier | 15 | 0.340 ± 0.029 | 0.374 ± 0.030 | 0.556 ± 0.019 | 0.890 ± 0.050 | 0.057 ± 0.013 | 0.078 ± 0.015 | 0.063 ± 0.014 | 0.084 ± 0.021 | 0.019 ± 0.002 | 1.767 ± 0.037 | 0.682 ± 0.015 | 0.520 ± 0.084 | 0.620 ± 0.036 | 0.433 ± 0.030 |
| gru_hier | 15 | 0.333 ± 0.034 | 0.369 ± 0.034 | 0.556 ± 0.021 | 0.914 ± 0.049 | 0.065 ± 0.017 | 0.078 ± 0.021 | 0.063 ± 0.018 | 0.098 ± 0.027 | 0.019 ± 0.002 | 1.764 ± 0.035 | 0.679 ± 0.013 | 0.563 ± 0.082 | 0.610 ± 0.021 | 0.458 ± 0.032 |
| transformer_hier | 15 | 0.330 ± 0.022 | 0.362 ± 0.025 | 0.553 ± 0.021 | 0.871 ± 0.068 | 0.067 ± 0.015 | 0.079 ± 0.015 | 0.072 ± 0.017 | 0.095 ± 0.020 | 0.021 ± 0.002 | 1.800 ± 0.033 | 0.697 ± 0.018 | 0.496 ± 0.105 | 0.604 ± 0.033 | 0.433 ± 0.038 |
| tcn_flat | 15 | 0.320 ± 0.027 | 0.347 ± 0.029 | 0.539 ± 0.030 | 0.837 ± 0.086 | 0.074 ± 0.022 | 0.098 ± 0.020 | 0.077 ± 0.024 | 0.095 ± 0.019 | 0.023 ± 0.004 | 1.911 ± 0.088 | 0.725 ± 0.028 | 0.500 ± 0.126 | 0.585 ± 0.074 | 0.433 ± 0.055 |
| gru_flat | 15 | 0.308 ± 0.036 | 0.330 ± 0.036 | 0.544 ± 0.032 | 0.783 ± 0.068 | 0.077 ± 0.023 | 0.097 ± 0.020 | 0.081 ± 0.023 | 0.102 ± 0.027 | 0.022 ± 0.003 | 1.898 ± 0.079 | 0.720 ± 0.031 | 0.518 ± 0.105 | 0.579 ± 0.053 | 0.453 ± 0.033 |
| transformer_flat | 15 | 0.282 ± 0.026 | 0.302 ± 0.033 | 0.524 ± 0.024 | 0.614 ± 0.100 | 0.078 ± 0.026 | 0.092 ± 0.023 | 0.084 ± 0.026 | 0.090 ± 0.031 | 0.025 ± 0.003 | 2.085 ± 0.082 | 0.768 ± 0.032 | 0.488 ± 0.105 | 0.588 ± 0.063 | 0.436 ± 0.037 |
| rf | 15 | 0.252 ± 0.019 | 0.275 ± 0.023 | 0.489 ± 0.022 | 0.639 ± 0.090 | 0.067 ± 0.027 | 0.096 ± 0.015 | 0.068 ± 0.030 | 0.089 ± 0.030 | 0.028 ± 0.003 | 2.495 ± 0.117 | 0.836 ± 0.012 | 0.560 ± 0.093 | 0.724 ± 0.074 | 0.357 ± 0.059 |
| xgb | 15 | 0.225 ± 0.021 | 0.242 ± 0.021 | 0.439 ± 0.021 | 0.542 ± 0.064 | 0.069 ± 0.009 | 0.071 ± 0.021 | 0.068 ± 0.011 | 0.104 ± 0.027 | 0.030 ± 0.003 | 2.657 ± 0.065 | 0.867 ± 0.023 | 0.385 ± 0.072 | 0.611 ± 0.071 | 0.376 ± 0.031 |
| minirocket | 15 | 0.117 ± 0.023 | 0.123 ± 0.023 | 0.272 ± 0.044 | 0.163 ± 0.064 | 0.033 ± 0.011 | 0.056 ± 0.017 | 0.033 ± 0.011 | 0.043 ± 0.011 | 0.029 ± 0.004 | 3.103 ± 0.144 | 0.929 ± 0.014 | 0.205 ± 0.063 | 0.898 ± 0.056 | 0.125 ± 0.048 |
| ngram_prefix | 15 | 0.332 ± 0.018 | 0.353 ± 0.015 | 0.585 ± 0.048 | 0.817 ± 0.071 | 0.058 ± 0.013 | 0.050 ± 0.023 | 0.066 ± 0.016 | 0.099 ± 0.028 | 0.019 ± 0.003 | 1.833 ± 0.167 | 0.681 ± 0.019 | 0.696 ± 0.034 | 0.624 ± 0.012 | 0.487 ± 0.011 |

Dwell-gap vs active windows (ECE, isotonic):

- tcn_hier: gap 0.055 ± 0.009, active 0.067 ± 0.019
- gru_hier: gap 0.056 ± 0.019, active 0.082 ± 0.022
- transformer_hier: gap 0.061 ± 0.017, active 0.084 ± 0.018
- tcn_flat: gap 0.066 ± 0.017, active 0.093 ± 0.024
- gru_flat: gap 0.074 ± 0.023, active 0.093 ± 0.030
- transformer_flat: gap 0.079 ± 0.020, active 0.090 ± 0.033
- rf: gap 0.079 ± 0.021, active 0.073 ± 0.026
- xgb: gap 0.071 ± 0.016, active 0.079 ± 0.018
- minirocket: gap 0.042 ± 0.016, active 0.034 ± 0.011
- ngram_prefix: gap 0.058 ± 0.012, active 0.062 ± 0.017

## Reading

- Hierarchical heads beat flat heads for every encoder (window accuracy +0.02 to +0.05, final-window accuracy +0.05 to +0.26, NLL -0.12 to -0.29) and are better calibrated (ECE 0.057-0.067 vs 0.074-0.078).
- tcn_hier and gru_hier are tied within one standard deviation; tcn_hier is used for the PPO input (cti/export_ppo_pred.py -> results/flow40_eval_v2/ppo_pred_hier.csv, out-of-fold for all 148 runs).
- The n-gram prefix baseline (decoded prefix + attack-graph successor counts) matches the neural heads on window accuracy and has the best HM (0.487): most of the information is the order of techniques, not the packet detail inside a technique.
- RF / XGB on the same window features are well calibrated but less accurate; MiniROCKET's low ECE comes with near-chance accuracy (it predicts close to the prior), so ECE alone is not a model-selection criterion.
- Remaining ECE of the best models (0.057) is at the estimator floor measured on the diagnosis (0.055).
