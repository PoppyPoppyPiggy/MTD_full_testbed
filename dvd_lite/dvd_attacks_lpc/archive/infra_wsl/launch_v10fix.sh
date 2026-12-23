#!/usr/bin/env bash
# Retrain RL (no CTI) and RL+CTI with the v11 env/trainer, 10 seeds each, one process per core.
# Output: ~/tifs/runs/v10fix/<strategy>/seed_<n>/  (config.json has the git commit and full config)
set -euo pipefail
LPC=/home/user/tifs/MTD_full_testbed/dvd_lite/dvd_attacks_lpc
RUNS=/home/user/tifs/runs/v10fix
mkdir -p "$RUNS"
for strat in rl_nocti rl_cti; do
  for s in $(seq 0 9); do
    d="$RUNS/$strat/seed_$s"; mkdir -p "$d"
    OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 setsid nohup /usr/bin/python3 "$LPC/mtd/rl_train_v11.py" \
      --strategy "$strat" --seed "$s" --episodes 2000 --out "$d" > "$d/train.log" 2>&1 < /dev/null &
    echo "$!" > "$d/pid"
  done
done
echo "launched 20 runs under $RUNS"
