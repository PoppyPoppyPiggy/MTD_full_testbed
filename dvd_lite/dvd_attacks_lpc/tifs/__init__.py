"""
Shared code for the TIFS revision experiments on the DVD-lite testbed.

Pipeline order (scenario order; entry points in ../pipeline/):
  01 collect single attacks        cti/collect_dvd_dataset.py
  02 collect fixed scenarios       cti/collect_campaigns.py
  03 build 1 s windows             cti/build_windows.py           (tifs.features.Featurizer)
  04 train / evaluate CTI          cti/train_eval_scenario.py
  05 measure MTD resource use      mtd_internal/measure_mtd_resources.py
  06 measure MTD effect            mtd_internal/measure_mtd_effect.py
  07 train MTD policy              mtd/multi_mtd_ppo.py
  08 closed loop on the testbed    mtd/closed_loop.py
  09 metrics                       tifs.metrics.network / tifs.metrics.resilience
  10 report                        tools/build_report_html.py, notebooks/tifs_analysis.ipynb

Modules
  tifs.config     paths, testbed addresses, safety constants, MTD mechanism catalogue
  tifs.taxonomy   attack techniques and their ATT&CK stage
  tifs.testbed    shell / netns / SIM API / capture / FC-state helpers (WSL host, root)
  tifs.metrics    network performance (delay, jitter, loss, throughput, percentiles) and resilience
"""
