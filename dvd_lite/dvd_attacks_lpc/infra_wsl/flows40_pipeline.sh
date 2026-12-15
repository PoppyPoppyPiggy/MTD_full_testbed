#!/bin/bash
# 40 attack flows x 3 repetitions on the testbed, after mtd_pipeline5 has finished (decision of 2026-12-16),
# then windows and the 40-flow identification study on the real runs.  Code: worktree branch cti-flow39-gpu.
set -euo pipefail
WT=/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc
VPY=/home/user/tifs/.venv/bin/python
GPY=/home/user/tifs/.venv_gpu/bin/python
LOG=/home/user/tifs/logs
P=$LOG/flows40_pipeline.log
OUT=/home/user/tifs/data/cti_flows40
echo "$(date) waiting for mtd_pipeline5" >> $P
while pgrep -f mtd_pipeline5.sh >/dev/null; do sleep 60; done
grep -q DONE $LOG/mtd_pipeline5.log || echo "$(date) note: mtd_pipeline5 ended without DONE" >> $P
echo "$(date) collection start" >> $P
cd $WT/cti
# collect_flows exits 1 if runs are still missing after the retries; the check below reports them
$VPY collect_flows.py --out $OUT --reps 3 --seed 1 --retries 2 >> $LOG/cti_flows40.log 2>&1 || echo "$(date) collect_flows rc=$?" >> $P
$VPY $WT/tools/check_stage.py runs $OUT --min 110 >> $P 2>&1
echo "$(date) collection checked" >> $P
$VPY build_windows.py /home/user/tifs/data/cti_raw,/home/user/tifs/data/cti_campaigns,$OUT \
    /home/user/tifs/data/cti_windows_flows40.csv > $LOG/build_flows40.log 2>&1
$VPY $WT/tools/check_stage.py csv /home/user/tifs/data/cti_windows_flows40.csv --min 10000 >> $P 2>&1
chown -R user:user /home/user/tifs/data/cti_flows40 /home/user/tifs/data/cti_windows_flows40.csv
cd $WT
runuser -u user -- nice -n 19 env OMP_NUM_THREADS=4 $GPY cti/flow39_eval.py --windows /home/user/tifs/data/cti_windows_flows40.csv \
    --out /home/user/tifs/results/flow40_eval_real --protocols real,aug --seeds 5 >> $LOG/flow40_eval.log 2>&1
$VPY $WT/tools/check_stage.py json /home/user/tifs/results/flow40_eval_real/flow40_report.json --key "" --min 1 >> $P 2>&1
runuser -u user -- nice -n 19 $GPY tools/make_flow40_view.py --report /home/user/tifs/results/flow40_eval_real \
    --report /home/user/tifs/results/flow40_eval_aug --out /home/user/tifs/results/flow40_view >> $P 2>&1
echo "$(date) DONE" >> $P
