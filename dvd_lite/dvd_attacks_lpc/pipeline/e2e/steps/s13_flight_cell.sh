#!/bin/bash
# EVAL_CRITERIA §13 (registered 2026-12-23): rate_limit x waypoint_inject re-measured in flight on stack 0.
# hwsim shared lock, disk guard, testbed check before and after, data retention at the end.   (root)
source "$(dirname "$0")/../env.sh"
set -uo pipefail
OUT=$R/mtd_flight_cell
mkdir -p $OUT
# one testbed user at a time (2026-12-23: two of my runs overlapped on stack 0 once)
exec 9>/run/lock/tifs_testbed0.lock; flock -n 9 || { echo "$(date +%T) stack 0 busy (tifs_testbed0.lock): not started"; exit 1; }
source "$L/infra_stacks/hwsim_lock.sh"; hwsim_lock_shared s13
source "$L/infra_stacks/run_guard.sh"; disk_guard s13 || exit 1
check() {
  docker exec companion-computer-lite test -e /sys/class/net/wlan1 &&
  docker exec attacker test -e /sys/class/net/wlan3 &&
  docker exec ground-control-station-lite wpa_cli -i wlan2 status 2>/dev/null | grep -q wpa_state=COMPLETED &&
  docker exec ground-control-station-lite ping -c 3 -W 2 -I wlan2 192.168.13.1 > /dev/null 2>&1
}
check && echo "$(date +%T) testbed check before: ok" || { echo "$(date +%T) testbed check before FAILED"; exit 1; }
cd $L/mtd_internal
touch /home/user/tifs/harness_v3.enabled
TIFS_EXTRA_ALLOW=$WIFI_ATT nice -n 5 $VPY measure_flight_cell.py --mech rate_limit --levels 0.5,0.75,1.0 \
  --tech waypoint_inject --reps 6 --seed-base 1300 --attacker-ip $WIFI_ATT --out $OUT/rate_limit_waypoint_inject.json
rc=$?
$VPY multi_mtd.py revert_all > /dev/null 2>&1
check && echo "$(date +%T) testbed check after: ok" || echo "$(date +%T) testbed check after FAILED"
nice $TPY $L/tools/data_retention.py --apply >> $RUN/logs/retention.log 2>&1 && echo "$(date +%T) data retention done"
exit $rc
