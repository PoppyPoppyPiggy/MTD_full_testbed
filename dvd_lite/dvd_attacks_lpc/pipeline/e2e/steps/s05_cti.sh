#!/bin/bash
# CTI from the collected runs, one part per call: windows | pool | study | export | live
source "$(dirname "$0")/../env.sh"
set -euo pipefail
W=$D/cti_windows_flows40.csv
STUDY=""; [ "$SMOKE" = 1 ] && STUDY="--seeds 1 --models tcn_hier,rf"
MINW=10000; [ "$SMOKE" = 1 ] && MINW=100
case $1 in
  windows) cd $L/cti && $VPY build_windows.py $D/cti_raw,$D/cti_campaigns,$D/cti_flows40 $W
           $VPY $L/tools/check_stage.py csv $W --min $MINW ;;
  pool)    $GPY $L/cti/pool_features.py $W $D/cti_windows_flows40_pooled.csv ;;
  # model study (9 models x 3 seeds, grouped by run): the CTI tables of the paper; learning curves in raw/
  study)   nice -n 10 env OMP_NUM_THREADS=4 $GPY -W ignore cti/flow40_eval_v2.py --windows $W --out $R/flow40_eval_v2 $STUDY
           nice -n 10 env OMP_NUM_THREADS=4 $GPY -W ignore cti/flow40_eval_v2.py --windows $W --out $R/flow40_eval_v2 $STUDY --report ;;
  # out-of-fold hierarchical TCN outputs per window: the observations the PPO simulator replays
  export)  nice -n 10 $GPY cti/export_ppo_pred.py --windows $D/cti_windows_flows40_pooled.csv --out $R/flow40_eval_v2/ppo_pred_hier_pooled.csv ;;
  # trimmed plan: the 9-model study is not rerun; its existing outputs are copied with their provenance
  study_copy) mkdir -p $R/flow40_eval_v2
           cp -rp /home/user/tifs/results/flow40_eval_v2/{report.json,report.md,provenance.json,raw} $R/flow40_eval_v2/
           echo "copied from /home/user/tifs/results/flow40_eval_v2 (run $(python3 -c "import json;print(json.load(open('$R/flow40_eval_v2/provenance.json')).get('time', '?'))" 2>/dev/null))" ;;
  # the deployed CTI (all runs) for the closed loop
  live)    cd $L/cti && $GPY train_live_cti.py --windows $D/cti_windows_flows40_pooled.csv --out $R/cti_live_pooled ;;
esac
