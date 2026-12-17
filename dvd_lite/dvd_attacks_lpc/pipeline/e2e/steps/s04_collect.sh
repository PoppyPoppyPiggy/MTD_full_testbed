#!/bin/bash
# Attack data collection (wired attacker 10.13.0.240), one part per call: singles | campaigns | flows
source "$(dirname "$0")/../env.sh"
set -euo pipefail
cd $L/cti
case $1 in
  singles)   $VPY collect_dvd_dataset.py --out $D/cti_raw --reps 2 --benign-reps 5 ;;
  # 5 flight runs per scenario: 20 distinct flight trajectories for SC2/4/6/7 (EVAL_CRITERIA §1)
  campaigns) $VPY collect_campaigns.py --out $D/cti_campaigns --flight-reps 5 --ground-reps 1 ;;
  flows)     $VPY collect_flows.py --out $D/cti_flows40 --reps 3 --seed 1 --retries 2 --probe on
             $VPY $L/tools/check_stage.py runs $D/cti_flows40 --min 110
             $VPY $L/tools/net_metrics.py runs $D/cti_flows40 --jobs 2
             $VPY $L/tools/net_metrics.py summary $D/cti_flows40 --out $R/net_metrics_flows40.json ;;
esac
