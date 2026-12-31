#!/bin/bash
# Interim and final effect analysis of the 5-repetition effect matrix (tools/effect_analysis.py).
# Reads result files only - nothing is sent to the testbed.  Run at low priority, as user:
#     nohup nice -n 19 bash infra_wsl/effect_analysis_watch.sh &
#  - after every finished repetition: analysis (results/effect_analysis/, one snapshot per stage), figures + gallery
#  - when the matrix is final (all repetitions, re-measurements done): final analysis
#  - when the closed-loop repetitions 1-4 are done: the noisy-OR check again with all closed-loop runs, then exit
# Every analysis writes one line to logs/effect_analysis.log.
set -u
WT=/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc
GPY=/home/user/tifs/.venv_gpu/bin/python
LOG=/home/user/tifs/logs/effect_analysis.log
P=/home/user/tifs/logs/followup_pipeline.log
VIEW=/mnt/c/Users/user/Desktop/tifs_view
cd $WT
state() {
  $GPY -c "
import sys; sys.path.insert(0, 'tools')
import effect_analysis as EA
res = EA.jload(EA.R5)
if not res or not res.get('rows'):
    print('none 0')
else:
    s = EA.select(res)[1]; print(s['status'], s['reps_complete'])
" 2>/dev/null
}
run() {
  echo "$(date) analysis start ($1)" >> $LOG
  $GPY tools/effect_analysis.py > /tmp/effect_analysis_last.json 2>> $LOG
  local rc=$?
  $GPY tools/make_figures.py >> $LOG 2>&1
  mkdir -p $VIEW/followup && cp /home/user/tifs/results/effect_analysis/effect_analysis*.json $VIEW/followup/ 2>/dev/null
  echo "$(date) analysis done ($1) rc=$rc" >> $LOG
}
echo "$(date) watcher start" >> $LOG
last=""
while true; do
  st=$(state)
  set -- $st
  status=${1:-none}; reps=${2:-0}
  if [ "$reps" -gt 0 ] && [ "$st" != "$last" ]; then
    run "$status reps=$reps"
    last=$st
  fi
  if [ "$status" = "final" ] && grep -q "closed loop done" $P 2>/dev/null; then
    run "final + closed loop r1-4"
    echo "$(date) watcher end" >> $LOG
    exit 0
  fi
  grep -q "DONE$" $P 2>/dev/null && { echo "$(date) pipeline DONE, watcher end" >> $LOG; exit 0; }
  sleep 300
done
