#!/bin/bash
# EVAL_CRITERIA §17 (registered 2026-12-23): effect cells broken by the mission-reset bug, re-measured with a fresh
# vehicle per cell.  Waits for the §13 run (pid in $1, optional) to end.  hwsim shared lock, disk guard, testbed check
# before and after, data retention at the end.   (root)
source "$(dirname "$0")/../env.sh"
set -uo pipefail
OUT=$R/mtd_effect_v2
mkdir -p $OUT
# one testbed user at a time (2026-12-23: two of my runs overlapped on stack 0 once)
exec 9>/run/lock/tifs_testbed0.lock; flock -n 9 || { echo "$(date +%T) stack 0 busy (tifs_testbed0.lock): not started"; exit 1; }
source "$L/infra_stacks/hwsim_lock.sh"; hwsim_lock_shared s17
source "$L/infra_stacks/run_guard.sh"; disk_guard s17 || exit 1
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
    --conds "$4" --reps 3 --seed-base 1400 --attacker-ip $WIFI_ATT --registered "EVAL_CRITERIA §17 (2026-12-23) $1" \
    --out $OUT/$1_$3_$2.json
}
run W1 flight waypoint_inject none,src_quarantine@1.0,mav_decoy@1.0,ip_shuffle@1.0
run W2 ground waypoint_inject none,wifi_chan_hop@1.0
run T1 flight flight_termination none,src_quarantine@1.0,mav_decoy@1.0,ip_shuffle@1.0
run L1 flight link_flood none,rate_limit@1.0,src_quarantine@1.0,mav_decoy@1.0,ip_shuffle@1.0,mav_port_hop@1.0
run L2 ground link_flood none,wifi_psk_rot@1.0,wifi_chan_hop@1.0
$VPY multi_mtd.py revert_all > /dev/null 2>&1
check && echo "$(date +%T) testbed check after: ok" || echo "$(date +%T) testbed check after FAILED"
nice $TPY $L/tools/data_retention.py --apply >> $RUN/logs/retention.log 2>&1 && echo "$(date +%T) data retention done"
echo "$(date +%T) s17 done"
