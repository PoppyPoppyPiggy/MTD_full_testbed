#!/bin/bash
# Attack data collection (wired attacker 10.13.0.240), one part per call: singles | campaigns | flows
source "$(dirname "$0")/../env.sh"
set -euo pipefail
cd $L/cti
if [ "$SMOKE" = 1 ]; then
  S_ARGS="--attacks recon_scan,mode_inject --contexts ground --reps 1 --benign-reps 1"
  C_ARGS="--scenarios SC2_mode_hijack --flight-reps 2 --ground-reps 1"
  F_ARGS="--flows SC2_mode_hijack,SC4_telemetry_deception --reps 1"; F_MIN=1
else
  S_ARGS="--reps 2 --benign-reps 5"
  # 5 flight runs per scenario: 20 distinct flight trajectories for SC2/4/6/7 (EVAL_CRITERIA §1)
  C_ARGS="--flight-reps 5 --ground-reps 1"
  F_ARGS="--reps 3"; F_MIN=110
fi
case $1 in
  # trimmed plan (EVAL_CRITERIA §11.2): no new collection; the measured 40 flows x 3 runs (+ scenarios, singles) are
  # linked read-only into this run and their content hashes recorded
  stage)     SRC=/home/user/tifs/data
             for d in cti_raw cti_campaigns cti_flows40; do [ -e $D/$d ] || ln -s $SRC/$d $D/$d; done
             for f in cti_windows_flows40.csv cti_windows_flows40_pooled.csv; do [ -f $D/$f ] || cp -p $SRC/$f $D/$f; done
             ( cd $D && for d in cti_raw cti_campaigns cti_flows40; do echo "$d $(ls -d $d/*/ | wc -l) runs"; done
               sha256sum cti_windows_flows40.csv cti_windows_flows40_pooled.csv ) | tee $R/data_staged.txt ;;
  singles)   $VPY collect_dvd_dataset.py --out $D/cti_raw $S_ARGS ;;
  campaigns) $VPY collect_campaigns.py --out $D/cti_campaigns $C_ARGS ;;
  flows)     $VPY collect_flows.py --out $D/cti_flows40 $F_ARGS --seed 1 --retries 2 --probe on
             $VPY $L/tools/check_stage.py runs $D/cti_flows40 --min $F_MIN
             $VPY $L/tools/net_metrics.py runs $D/cti_flows40 --jobs 2
             $VPY $L/tools/net_metrics.py summary $D/cti_flows40 --out $R/net_metrics_flows40.json ;;
esac
