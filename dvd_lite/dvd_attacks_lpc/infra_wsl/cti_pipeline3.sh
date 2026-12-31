#!/bin/bash
# singles done -> re-collect failed single runs -> fixed-scenario runs -> windows -> scenario classifier eval -> HTML
set -u
REPO=/home/user/tifs/MTD_full_testbed/dvd_lite/dvd_attacks_lpc
PY=/home/user/tifs/.venv/bin/python
LOG=/home/user/tifs/logs
RAW=/home/user/tifs/data/cti_raw
P=$LOG/cti_pipeline3.log
echo "$(date) waiting for single-attack collection" >> $P
while pgrep -f collect_dvd_dataset.py >/dev/null; do sleep 30; done
echo "$(date) singles done" >> $P
cd $REPO/cti
FAILED=/home/user/tifs/data/cti_raw_failed_$(date +%Y%m%d_%H%M)
for d in $RAW/*/; do
  if grep -q '"attack_rc": 1' "$d/meta.json" 2>/dev/null; then mkdir -p $FAILED; mv "$d" $FAILED/; fi
done
echo "$(date) failed single runs moved to $FAILED: $(ls $FAILED 2>/dev/null | tr '\n' ' ')" >> $P
$PY collect_dvd_dataset.py --out $RAW --reps 2 --benign-reps 5 >> $LOG/cti_collect.log 2>&1
echo "$(date) singles re-collected" >> $P
$PY collect_campaigns.py --out /home/user/tifs/data/cti_campaigns --flight-reps 3 --ground-reps 1 >> $LOG/cti_campaigns.log 2>&1
echo "$(date) scenario runs done rc=$?" >> $P
$PY build_windows.py $RAW,/home/user/tifs/data/cti_campaigns /home/user/tifs/data/cti_windows_all.csv > $LOG/build_all.log 2>&1
echo "$(date) windows built rc=$?" >> $P
$PY train_eval_scenario.py /home/user/tifs/data/cti_windows_all.csv /home/user/tifs/results/cti_scenario_eval --aug 700 > $LOG/cti_scenario_eval.log 2>&1
echo "$(date) scenario eval rc=$?" >> $P
$PY $REPO/tools/build_report_html.py >> $P 2>&1
echo "$(date) html rc=$? DONE" >> $P
chown -R user:user /home/user/tifs/results /home/user/tifs/data 2>/dev/null
