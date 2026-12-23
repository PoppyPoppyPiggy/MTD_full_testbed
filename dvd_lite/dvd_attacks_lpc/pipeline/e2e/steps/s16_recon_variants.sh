#!/bin/bash
# EVAL_CRITERIA §16 a-b (registered 2026-12-23): fingerprint recon identification and scan time; CTI detection per
# recon kind.  Waits for the §17 run (pid in $1, optional).  hwsim shared lock, disk guard, checks, retention.  (root)
source "$(dirname "$0")/../env.sh"
set -uo pipefail
OUT=$R/recon_variants
mkdir -p $OUT
# one testbed user at a time (2026-12-23: two of my runs overlapped on stack 0 once)
exec 9>/run/lock/tifs_testbed0.lock; flock -n 9 || { echo "$(date +%T) stack 0 busy (tifs_testbed0.lock): not started"; exit 1; }
source "$L/infra_stacks/hwsim_lock.sh"; hwsim_lock_shared s16
source "$L/infra_stacks/run_guard.sh"; disk_guard s16 || exit 1
check() {
  docker exec companion-computer-lite test -e /sys/class/net/wlan1 &&
  docker exec attacker test -e /sys/class/net/wlan3 &&
  docker exec ground-control-station-lite wpa_cli -i wlan2 status 2>/dev/null | grep -q wpa_state=COMPLETED &&
  docker exec ground-control-station-lite ping -c 3 -W 2 -I wlan2 192.168.13.1 > /dev/null 2>&1
}
check && echo "$(date +%T) testbed check before: ok" || { echo "$(date +%T) testbed check before FAILED"; exit 1; }
cd $L/mtd_internal
echo "$(date +%T) == a (identification, scan time)"
TIFS_HOP_SCHEDULE=1 TIFS_EXTRA_ALLOW=$WIFI_ATT CUDA_VISIBLE_DEVICES= nice -n 5 $GPY measure_recon_variants.py --part a \
  --reps 10 --attacker-ip $WIFI_ATT --out $OUT/a_identification.json
echo "$(date +%T) == b (CTI per recon kind)"
TIFS_EXTRA_ALLOW=$WIFI_ATT CUDA_VISIBLE_DEVICES= nice -n 5 $GPY measure_recon_variants.py --part b \
  --reps 3 --attacker-ip $WIFI_ATT --out $OUT/b_cti_detection.json
$VPY multi_mtd.py revert_all > /dev/null 2>&1
check && echo "$(date +%T) testbed check after: ok" || echo "$(date +%T) testbed check after FAILED"
nice $TPY $L/tools/data_retention.py --apply --compress $OUT >> $RUN/logs/retention.log 2>&1 && echo "$(date +%T) data retention done"
echo "$(date +%T) s16 done"
