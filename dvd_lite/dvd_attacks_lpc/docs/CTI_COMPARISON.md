# CTI classifier comparison under equal conditions

State: written on 2026-12-31 before any run on the measured data. Code: `cti/compare_classifiers.py`, tests: `tests/test_compare_classifiers.py` (synthetic data only). It answers R1-1 and the question why the TCN was chosen.

## Why the earlier table is not enough

`docs/CTI_EVAL_V2.md` used the same runs for every model, and TCN, GRU and Transformer were treated alike. The other rows were not:

| Difference | Neural models | RF, XGBoost, MiniRocket |
|---|---|---|
| Weight of a measured run against an augmented one | 5 | 1 |
| Hierarchical output | yes, beside the flat one | flat only |
| Held-out runs | early stopping | added to training (RF, XGBoost, MiniRocket) |
| Tuning | none | none |

The n-gram row took the technique order from the TCN, so it was no independent baseline. LightGBM, which the manuscript names, was missing. The input was not the one of the deployed model. No test was made. Until this comparison is run, the paper must not say that the TCN is better than RF or XGBoost.

## What is the same now

| Item | Every model |
|---|---|
| Input | path-pooled window features, as deployed (`cti/pool_features.py`), past windows only |
| Runs | GroupKFold(5) by measured run, 3 seeds; the same training, held-out, calibration and test runs |
| Augmentation | 40 stitched runs per flow, training only |
| Weights | measured run 5, augmented run 1 |
| Output | flat and hierarchical |
| Tuning | 3 settings, chosen in each fold on seed 0 by the NLL of the held-out measured runs |
| Calibration | temperature, then top-label isotonic, on the calibration runs |

Models: TCN, GRU, Transformer, RF, XGBoost, LightGBM, MiniRocket, each with both outputs, and the order rule (uniform over the flows that fit the decoded technique order) on the technique output of TCN, RF, XGBoost and LightGBM.

Differences that remain and are stated in the paper: tree models see the past as running means and maxima, MiniRocket as the last 64 or 128 windows, neural models as the whole sequence; MiniRocket is fitted on 15 windows per run; three settings are a small search.

LightGBM was retrained after the first result with XGBoost's leaf and L2 limits (min_child_weight 1, reg_lambda 1), because its loss diverged after the first tree. The first value (.173) is reported beside the new one; see EVAL_CRITERIA §44.

## Measures and rules

- Primary: accuracy over the attack windows of a run, each measured run counted once, mean over the seeds.
- Beside it: the first third, the last third and the last window of the attack, and ECE for the same parts.
- Test: difference between two models on the same runs, bootstrap over the runs (10,000, seed 2026), Holm within each group of comparisons, 95 %.
  1. TCN against each other family, hierarchical output. "Better" only if the Holm-corrected p is below 0.05 and the difference is above 0; otherwise "no difference confirmed", never "equal".
  2. TCN against the order rules.
  3. Hierarchical against flat within each family.
- If the TCN is not better than another model, the paper says so, and gives inference time and calibration as the reasons for the choice only where they are measured. The deployed model and campaign B do not change with this result.
- All 15 fold x seed cells of every model are needed; the report refuses an incomplete set.
- Beside the calibrated accuracy the report gives the accuracy before the isotonic step, which can change which flow comes first. The rule uses the calibrated one.

## What it cannot show

- Data without MTD. With MTD on, technique accuracy was lower (notebook 2026-12-28, E-D).
- 148 measured runs of 40 flows, fewer than four per flow: nothing about unseen flows.
- The bootstrap covers the choice of runs, not of training sets: folds share training runs.

## Commands (GPU environment, not while a testbed campaign is running)

    OMP_NUM_THREADS=8 python cti/compare_classifiers.py --out ~/tifs/runs/cti_compare --folds 0
    OMP_NUM_THREADS=8 python cti/compare_classifiers.py --out ~/tifs/runs/cti_compare --folds 1,2,3,4
    python cti/compare_classifiers.py --out ~/tifs/runs/cti_compare --report

The first fold gives the run time. A stopped run goes on where it was.
