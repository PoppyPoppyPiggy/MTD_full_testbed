#!/bin/bash
# Night watchdog: keep the CC Wi-Fi radio attached, and move single-attack runs whose preparation failed
# (no FC heartbeat over the C2 link) to a dated folder so pipeline3 re-collects them.  Nothing is deleted.
LOG=/home/user/tifs/logs/testbed_watchdog.log
DST=/home/user/tifs/data/cti_raw_prepfail_$(date +%Y%m%d)
while pgrep -f "cti_pipeline3.sh|mtd_pipeline4.sh" >/dev/null; do
  out=$(bash /home/user/tifs/infra/reattach_cc_wifi.sh 2>&1)
  [ "$out" != "CC wlan1 present" ] && echo "$(date) reattach: $out" >> $LOG
  if pgrep -f collect_dvd_dataset.py >/dev/null; then
    for m in /home/user/tifs/data/cti_raw/*/meta.json; do
      if grep -q '"hb": false' "$m" 2>/dev/null; then
        mkdir -p $DST; d=$(dirname "$m"); mv "$d" $DST/ && echo "$(date) moved $(basename $d) -> $DST" >> $LOG
      fi
    done
  fi
  sleep 10
done
echo "$(date) watchdog exit" >> $LOG
