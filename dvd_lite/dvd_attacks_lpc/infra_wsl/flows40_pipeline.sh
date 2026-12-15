#!/bin/bash
# After mtd_pipeline5: probe on/off check (6 runs), 40 attack flows x 3 repetitions with the C2 latency probe,
# network metrics per run, windows, the 40-flow identification study on the measured runs, figures and notebook.
# Code: worktree branch cti-flow39-gpu.  (version 2, 2026-12-16 01:30 KST: + network probe and metrics)
set -euo pipefail
WT=/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc
VPY=/home/user/tifs/.venv/bin/python
GPY=/home/user/tifs/.venv_gpu/bin/python
LOG=/home/user/tifs/logs
D=/home/user/tifs/data
R=/home/user/tifs/results
P=$LOG/flows40_pipeline.log
OUT=$D/cti_flows40
echo "$(date) v2 waiting for mtd_pipeline5" >> $P
while pgrep -f mtd_pipeline5.sh >/dev/null; do sleep 60; done
grep -q DONE $LOG/mtd_pipeline5.log || echo "$(date) note: mtd_pipeline5 ended without DONE" >> $P
cd $WT/cti

# --- 1. does the probe change the experiment?  SC2 x 3, probe off / on interleaved
echo "$(date) probe check start" >> $P
for r in 0 1 2; do
  for pr in off on; do
    $VPY collect_flows.py --out $D/cti_probecheck_$pr --flows SC2_mode_hijack --reps 1 --rep-start $r --probe $pr \
        --seed 7 --retries 1 >> $LOG/cti_probecheck.log 2>&1 || echo "$(date) probecheck $pr r$r incomplete" >> $P
  done
done
$VPY $WT/tools/net_metrics.py runs $D/cti_probecheck_on,$D/cti_probecheck_off --jobs 2 >> $LOG/net_metrics.log 2>&1
$VPY $WT/tools/net_metrics.py probecheck --on $D/cti_probecheck_on --off $D/cti_probecheck_off \
    --out $R/net_probecheck.json >> $P 2>&1
PROBE=$($VPY -c "import json;print('on' if json.load(open('$R/net_probecheck.json'))['probe_ok'] else 'off')")
echo "$(date) probe check -> collection with probe $PROBE" >> $P

# --- 2. collection
echo "$(date) collection start (probe $PROBE)" >> $P
$VPY collect_flows.py --out $OUT --reps 3 --seed 1 --retries 2 --probe $PROBE >> $LOG/cti_flows40.log 2>&1 \
    || echo "$(date) collect_flows rc=$?" >> $P
$VPY $WT/tools/check_stage.py runs $OUT --min 110 >> $P 2>&1
echo "$(date) collection checked" >> $P

# --- 3. network metrics (flows + the closed-loop runs of pipeline 5 for the defence-loop latency)
$VPY $WT/tools/net_metrics.py runs $OUT,$D/mtd_closed_loop --jobs 2 >> $LOG/net_metrics.log 2>&1
$VPY $WT/tools/net_metrics.py summary $OUT --out $R/net_metrics_flows40.json >> $LOG/net_metrics.log 2>&1
$VPY $WT/tools/net_metrics.py summary $D/mtd_closed_loop --out $R/net_metrics_closed_loop.json >> $LOG/net_metrics.log 2>&1
echo "$(date) network metrics done" >> $P

# --- 4. windows and the 40-flow study on measured runs
$VPY build_windows.py $D/cti_raw,$D/cti_campaigns,$OUT $D/cti_windows_flows40.csv > $LOG/build_flows40.log 2>&1
$VPY $WT/tools/check_stage.py csv $D/cti_windows_flows40.csv --min 10000 >> $P 2>&1
chown -R user:user $OUT $D/cti_probecheck_on $D/cti_probecheck_off $D/cti_windows_flows40.csv $R
cd $WT
runuser -u user -- nice -n 19 env OMP_NUM_THREADS=4 $GPY cti/flow39_eval.py --windows $D/cti_windows_flows40.csv \
    --out $R/flow40_eval_real --protocols real --seeds 5 >> $LOG/flow40_eval.log 2>&1
$VPY $WT/tools/check_stage.py json $R/flow40_eval_real/flow40_report.json --key "" --min 1 >> $P 2>&1
runuser -u user -- nice -n 19 $GPY tools/make_flow40_view.py --report $R/flow40_eval_real \
    --report $R/flow40_eval_aug --out $R/flow40_view >> $P 2>&1
runuser -u user -- nice -n 19 $GPY tools/make_notebook.py >> $P 2>&1
runuser -u user -- nice -n 19 $GPY tools/build_notebook.py --no-validity --no-report >> $P 2>&1
runuser -u user -- cp $R/tifs_analysis.html /mnt/c/Users/user/Desktop/tifs_view/tifs_analysis.html
echo "$(date) DONE" >> $P
