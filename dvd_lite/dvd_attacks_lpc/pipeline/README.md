# Pipeline in scenario order

Each numbered script is a thin entry point to the module that does the work; arguments pass through.
Shared code lives in `tifs/` (config, taxonomy, scenarios, testbed I/O, features, probes, metrics).

| step | entry point | module | runs as | output |
|---|---|---|---|---|
| 01 | `pipeline/01_collect_single_attacks.py` | `cti/collect_dvd_dataset.py` | root, testbed | labelled single-attack runs (ground / flight) |
| 02 | `pipeline/02_collect_scenarios.py` | `cti/collect_campaigns.py` | root, testbed | fixed attack scenarios SC1-SC7, attacker log + FC ground truth |
| 03 | `pipeline/03_build_windows.py` | `cti/build_windows.py` | offline | 1 s window features from the captures (tifs/features.py) |
| 04 | `pipeline/04_train_eval_cti.py` | `cti/train_eval_scenario.py` | offline | two-stage CTI classifier: technique, scenario, next technique |
| 05 | `pipeline/05_measure_mtd_resources.py` | `mtd_internal/measure_mtd_resources.py` | root, testbed | resource cost per mechanism x intensity |
| 06 | `pipeline/06_measure_mtd_effect.py` | `mtd_internal/measure_mtd_effect.py` | root, testbed | effect of each mechanism on each technique |
| 07 | `pipeline/07_train_mtd_policy.py` | `mtd/multi_mtd_ppo.py` | offline, /usr/bin/python3 (torch) | resource-constrained multi-mechanism policy (PPO-Lagrangian) |
| 08 | `pipeline/08_closed_loop.py` | `mtd/closed_loop.py` | root, testbed | live CTI -> policy -> concurrent MTD while a scenario runs |
| 09 | `pipeline/09_analyze_runs.py` | `tools/analyze_runs.py` | offline | C2 network metrics (jitter, PDV p95/p99, loss) and resilience |
| 10 | `pipeline/10_report.py` | `tools/build_notebook.py` | offline | execute notebooks/tifs_analysis.ipynb -> static HTML; tools/build_report_html.py |

Data flow (paths from `tifs/config.py`):

```
01 -> data/cti_raw/<run>/            br.pcap, wifi.pcap, attack.jsonl, meta.json
02 -> data/cti_campaigns/<run>/      same + per-step attacker log and FC ground truth
03 -> data/cti_windows_all.csv       one row per run x second
04 -> results/cti_scenario_eval/     P1/P3_predictions.csv, scenario_eval_report.json, cti_model.pkl
05 -> results/mtd_resource_costs.json
06 -> results/mtd_effect_matrix.json
07 -> results/multi_mtd/             policy_f<budget>_s<seed>.json, multi_mtd_ppo_report.json (shadow prices)
08 -> data/mtd_closed_loop/<run>/    captures + per-second CTI / policy / applied MTD log
09 -> results/analysis/              network_metrics.csv, resilience_metrics.csv, series/<set>/<run>.csv
10 -> results/tifs_analysis.html, results/tifs_report.html   (static, open from disk - no server)
```

The automated runs use `~/tifs/infra/cti_pipeline3.sh` (01-04) and `~/tifs/infra/mtd_pipeline4.sh` (05-08, 10).
Testbed steps must not overlap: they share one vehicle and one attacker container.
