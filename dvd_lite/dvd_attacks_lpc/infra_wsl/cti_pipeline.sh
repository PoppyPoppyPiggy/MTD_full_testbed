#!/bin/bash
# After the single-attack collection: real campaigns -> internal MTD cost measurement -> windows -> evaluations.
set -u
REPO=/home/user/tifs/MTD_full_testbed/dvd_lite/dvd_attacks_lpc
PY=/home/user/tifs/.venv/bin/python
LOG=/home/user/tifs/logs
while pgrep -f collect_dvd_dataset.py >/dev/null; do sleep 30; done
echo "$(date) singles done" >> $LOG/cti_pipeline.log
cd $REPO/cti
$PY collect_campaigns.py --out /home/user/tifs/data/cti_campaigns --n 24 --seed 1 >> $LOG/cti_campaigns.log 2>&1
echo "$(date) campaigns done rc=$?" >> $LOG/cti_pipeline.log
# internal MTD costs need the drone on the pad with C2 up
curl -s -X POST localhost:8000/stage1 >/dev/null; sleep 25
REPS=3 $PY $REPO/mtd_internal/measure_internal_mtd.py >> $LOG/internal_mtd.log 2>&1
echo "$(date) internal mtd done rc=$?" >> $LOG/cti_pipeline.log
$PY - <<'EOF' >> $LOG/internal_mtd.log 2>&1
import sys; sys.path.insert(0, "/home/user/tifs/MTD_full_testbed/dvd_lite/dvd_attacks_lpc/mtd_internal")
from dvd_internal_mtd import InternalMTD
print("final revert", InternalMTD().revert_all())
EOF
curl -s -X POST localhost:8000/reset >/dev/null
$PY build_windows.py /home/user/tifs/data/cti_raw /home/user/tifs/data/cti_windows.csv > $LOG/build_singles.log 2>&1
$PY build_windows.py /home/user/tifs/data/cti_raw,/home/user/tifs/data/cti_campaigns /home/user/tifs/data/cti_windows_all.csv > $LOG/build_all.log 2>&1
$PY train_eval_cti.py /home/user/tifs/data/cti_windows.csv /home/user/tifs/results/cti_eval > $LOG/cti_eval.log 2>&1
echo "$(date) cti_eval rc=$?" >> $LOG/cti_pipeline.log
$PY train_eval_flow.py /home/user/tifs/data/cti_windows_all.csv /home/user/tifs/results/cti_flow_eval --aug 600 > $LOG/cti_flow_eval.log 2>&1
echo "$(date) flow_eval rc=$? ALLDONE" >> $LOG/cti_pipeline.log
chown -R user:user /home/user/tifs/results /home/user/tifs/data 2>/dev/null
