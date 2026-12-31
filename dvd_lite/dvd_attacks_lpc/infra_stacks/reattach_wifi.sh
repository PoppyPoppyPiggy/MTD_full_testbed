#!/bin/bash
# Extra stack k: check that the CC radio (wlan1) is inside its CC and the GCS (wlan2) is associated; same contract as
# /home/user/tifs/infra/reattach_cc_wifi.sh for the original stack. The extra stacks' CCs are never restarted by a
# run (the SIM reset only restarts SITL), so a missing wlan1 is an error here, not something to repair silently.
#   reattach_wifi.sh K
set -u
K=$1
CC=tifs-s$K-companion-computer-lite; GCS=tifs-s$K-ground-control-station-lite
docker exec $CC test -e /sys/class/net/wlan1 || { echo "CC wlan1 missing (stack $K)"; exit 1; }
# stack_no_wifi.sh: a wired pair stands in for the radio, nothing to associate
docker exec $CC test -e /sys/class/net/wlan1/phy80211 || { echo "CC wlan1 present (wired)"; exit 0; }
for i in $(seq 1 20); do
  docker exec $GCS wpa_cli -i wlan2 status 2>/dev/null | grep -q wpa_state=COMPLETED && { echo "CC wlan1 present"; exit 0; }
  [ "$i" = 1 ] && docker exec $GCS wpa_cli -i wlan2 reassociate >/dev/null 2>&1
  sleep 1
done
echo "GCS not associated (stack $K)"; exit 1
