#!/bin/bash
# EVAL_CRITERIA §17c (registered 2026-12-23 before the run): the choosable cells the §20 missing-effect check
# still lists after §17b.  web_port_hop was never measured against any technique; the two Wi-Fi mechanisms were
# never measured against flight_termination on the pad.  Waits for §17b (pid in $1).  Same locks and checks.  (root)
source "$(dirname "$0")/../env.sh"
set -uo pipefail
WAIT_PID=${1:-}
if [ -n "$WAIT_PID" ]; then
  while kill -0 "$WAIT_PID" 2>/dev/null; do sleep 30; done
  echo "$(date +%T) $WAIT_PID ended"
fi
OUT=$R/mtd_effect_v2
exec 9>/run/lock/tifs_testbed0.lock; flock -n 9 || { echo "$(date +%T) stack 0 busy (tifs_testbed0.lock): not started"; exit 1; }
source "$L/infra_stacks/hwsim_lock.sh"; hwsim_lock_shared s17c
source "$L/infra_stacks/run_guard.sh"; disk_guard s17c || exit 1
check() {
  docker exec companion-computer-lite test -e /sys/class/net/wlan1 &&
  docker exec attacker test -e /sys/class/net/wlan3 &&
  docker exec ground-control-station-lite wpa_cli -i wlan2 status 2>/dev/null | grep -q wpa_state=COMPLETED &&
  docker exec ground-control-station-lite ping -c 3 -W 2 -I wlan2 192.168.13.1 > /dev/null 2>&1
}
check && echo "$(date +%T) testbed check before: ok" || { echo "$(date +%T) testbed check before FAILED"; exit 1; }
cd $L/mtd_internal
touch /home/user/tifs/harness_v3.enabled
run() {   # tag context tech conds
  echo "$(date +%T) == $1 ($2, $3: $4)"
  TIFS_HOP_SCHEDULE=1 TIFS_EXTRA_ALLOW=$WIFI_ATT nice -n 5 $VPY measure_flight_cell.py --context "$2" --tech "$3" \
    --conds "$4" --reps 3 --seed-base 1500 --attacker-ip $WIFI_ATT --registered "EVAL_CRITERIA §17c (2026-12-23) $1" \
    --out $OUT/$1_$3_$2.json
}
# flight: web_port_hop against every replayed technique (no-MTD reference in the same harness where §17 has none)
for t in recon_scan mavlink_fingerprint cc_bruteforce param_extract mission_extract mode_inject battery_spoof; do
  run H1 flight $t none,web_port_hop@1.0
done
run H1 flight waypoint_inject web_port_hop@1.0
run H1 flight flight_termination web_port_hop@1.0
# pad: Wi-Fi mechanisms against flight_termination
run G1 ground flight_termination none,wifi_chan_hop@1.0,wifi_psk_rot@1.0
$VPY multi_mtd.py revert_all > /dev/null 2>&1
check && echo "$(date +%T) testbed check after: ok" || echo "$(date +%T) testbed check after FAILED"
nice $TPY $L/tools/data_retention.py --apply >> $RUN/logs/retention.log 2>&1 && echo "$(date +%T) data retention done"
echo "$(date +%T) s17c done"
