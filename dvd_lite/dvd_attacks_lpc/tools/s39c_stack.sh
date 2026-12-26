#!/bin/bash
# §39c ip_shuffle_move resource rows on stack K, 2 rounds of measure_ips m1 (1 ref + 3 levels each, rotated order)
K=$1
ORD=("0.5:4,0.75:7,1.0:15" "0.75:7,1.0:15,0.5:4" "1.0:15,0.5:4,0.75:7" "0.5:4,1.0:15,0.75:7" "0.75:7,0.5:4,1.0:15" "1.0:15,0.75:7,0.5:4")
cd /home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc
exec 9>/run/lock/tifs_testbed$K.lock
echo "$(date +%T) waiting for stack $K"; flock 9
source infra_stacks/hwsim_lock.sh; hwsim_lock_shared c$K
source infra_stacks/run_guard.sh
export TIFS_STACK=$K TIFS_IPS_MODE=move TIFS_HOP_SCHEDULE=1 TIFS_STATIC_INTENSITY=prob TIFS_EXTRA_ALLOW=192.168.13.200
for r in 0 1; do
  o=/home/user/tifs/results/s39c/stack${K}_r$r
  mkdir -p $o
  L=${ORD[$(( (2*K + r) % 6 ))]}
  echo "$(date +%T) s39c stack $K round $r levels $L"
  nice -n 10 /home/user/tifs/.venv/bin/python mtd_internal/measure_ips.py m1 --ref-reps 1 --ref-window 180 \
    --levels $L --out $o
  echo "$(date +%T) round $r rc=$?"
done
echo "$(date +%T) s39c done"
