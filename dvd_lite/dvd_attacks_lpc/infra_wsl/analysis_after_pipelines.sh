#!/bin/bash
# Step 09 + 10 after the automated measurement pipelines: refresh network / resilience metrics and the notebook.
# Runs once when cti_pipeline3 ends (scenario runs available) and again when mtd_pipeline4 ends (closed loop).
CODE=/home/user/tifs/MTD_full_testbed/dvd_lite/dvd_attacks_lpc
PY=/home/user/tifs/.venv/bin/python
LOG=/home/user/tifs/logs/analysis_after_pipelines.log
refresh() {
  echo "$(date) refresh ($1)" >> $LOG
  cd $CODE && runuser -u user -- nice -n 19 $PY tools/analyze_runs.py --jobs 2 >> $LOG 2>&1
  cd $CODE && runuser -u user -- nice -n 19 $PY tools/build_notebook.py >> $LOG 2>&1
}
while pgrep -f cti_pipeline3.sh > /dev/null; do sleep 60; done
refresh "after cti_pipeline3"
while pgrep -f mtd_pipeline4.sh > /dev/null; do sleep 60; done
refresh "after mtd_pipeline4"
echo "$(date) done" >> $LOG
