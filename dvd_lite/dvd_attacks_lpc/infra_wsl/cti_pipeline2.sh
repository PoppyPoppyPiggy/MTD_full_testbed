#!/bin/bash
# singles done -> re-collect failed single runs -> agent campaigns -> internal MTD costs -> windows -> evals
set -u
REPO=/home/user/tifs/MTD_full_testbed/dvd_lite/dvd_attacks_lpc
PY=/home/user/tifs/.venv/bin/python
LOG=/home/user/tifs/logs
RAW=/home/user/tifs/data/cti_raw
P=$LOG/cti_pipeline2.log
while pgrep -f collect_dvd_dataset.py >/dev/null; do sleep 30; done
echo "$(date) singles done" >> $P
cd $REPO/cti
# failed single runs (attack_rc=1, mostly from the attack_lib before the 15:31 fix) are moved, not deleted
FAILED=/home/user/tifs/data/cti_raw_failed_$(date +%Y%m%d_%H%M)
for d in $RAW/*/; do
  if grep -q '"attack_rc": 1' "$d/meta.json" 2>/dev/null; then mkdir -p $FAILED; mv "$d" $FAILED/; fi
done
echo "$(date) moved failed runs to $FAILED: $(ls $FAILED 2>/dev/null | tr '\n' ' ')" >> $P
$PY collect_dvd_dataset.py --out $RAW --reps 2 --benign-reps 5 >> $LOG/cti_collect.log 2>&1
echo "$(date) singles re-collected" >> $P
$PY collect_campaigns.py --out /home/user/tifs/data/cti_campaigns_smoke --n 1 --seed 99 >> $LOG/cti_campaigns.log 2>&1
echo "$(date) smoke campaign rc=$?" >> $P
$PY collect_campaigns.py --out /home/user/tifs/data/cti_campaigns --n 24 --seed 1 >> $LOG/cti_campaigns.log 2>&1
echo "$(date) campaigns done rc=$?" >> $P
curl -s -X POST localhost:8000/stage1 >/dev/null; sleep 25
REPS=3 $PY $REPO/mtd_internal/measure_internal_mtd.py >> $LOG/internal_mtd.log 2>&1
echo "$(date) internal mtd done rc=$?" >> $P
curl -s -X POST localhost:8000/reset >/dev/null
$PY build_windows.py $RAW /home/user/tifs/data/cti_windows.csv > $LOG/build_singles.log 2>&1
$PY build_windows.py $RAW,/home/user/tifs/data/cti_campaigns /home/user/tifs/data/cti_windows_all.csv > $LOG/build_all.log 2>&1
$PY train_eval_cti.py /home/user/tifs/data/cti_windows.csv /home/user/tifs/results/cti_eval > $LOG/cti_eval.log 2>&1
echo "$(date) cti_eval rc=$?" >> $P
$PY train_eval_flow.py /home/user/tifs/data/cti_windows_all.csv /home/user/tifs/results/cti_flow_eval --aug 600 > $LOG/cti_flow_eval.log 2>&1
echo "$(date) flow_eval rc=$?" >> $P
$PY eval_reasoning.py /home/user/tifs/data/cti_campaigns /home/user/tifs/results/cti_flow_eval/P1_flow_aware_pred.csv /home/user/tifs/results/cti_reasoning.json > $LOG/cti_reasoning.log 2>&1
echo "$(date) reasoning rc=$? ALLDONE" >> $P
chown -R user:user /home/user/tifs/results /home/user/tifs/data 2>/dev/null
