#!/bin/bash
# PPO-Lagrangian grid under EVAL_CRITERIA (registered before the run):
#   main : standing {member, outsider} x budget {0.25,0.5,0.75,1.0} x fold 0-4 x arm {CTI, no CTI}, price p = 0,
#          10 seeds each, attacker levels A1-A3 evaluated              -> 80 jobs
#   price: standing x budget 0.5 x p {0.01,0.02,0.05,0.1,0.2} x fold 0-4, CTI arm  -> 50 jobs (sensitivity curve)
# All jobs: cross-fitted folds, CRN table, h = median measured recon time of the new 40-flow runs.
source "$(dirname "$0")/../env.sh"
set -uo pipefail
P=$R/ppo
mkdir -p $P/logs
JOBS=$P/jobs.txt
: > $JOBS
if [ "$SMOKE" = 1 ]; then
  NF=2; SEEDS=2; ITERS=20
  for arm in cti nocti; do echo "main/member/$arm/p0/b0.5/f0 member 0.5 0 0 $arm" >> $JOBS; done
else
  NF=5; SEEDS=10; ITERS=600
  for st in member outsider; do for B in 0.25 0.5 0.75 1.0; do for f in 0 1 2 3 4; do for arm in cti nocti; do
    echo "main/$st/$arm/p0/b$B/f$f $st $B $f 0 $arm" >> $JOBS
  done; done; done; done
  for st in member outsider; do for p in 0.01 0.02 0.05 0.1 0.2; do for f in 0 1 2 3 4; do
    echo "price/$st/cti/p$p/b0.5/f$f $st 0.5 $f $p cti" >> $JOBS
  done; done; done
fi
one() {
  local out=$1 st=$2 B=$3 f=$4 p=$5 arm=$6
  [ -f $P/$out/multi_mtd_ppo_report.json ] && return 0
  local extra=""
  [ $st = outsider ] && extra="$extra --attacker-standing outsider"
  [ $arm = nocti ] && extra="$extra --obs-mask cti"
  nice -n 15 env OMP_NUM_THREADS=1 $TPY mtd/multi_mtd_ppo.py --pred $R/flow40_eval_v2/ppo_pred_hier_pooled.csv \
    --resources $R/mtd_resource_costs_hop_member.json --budgets $B --iters $ITERS --seeds $SEEDS --val-frac 0.25 \
    --stop-rule first_contact --rediscover-from $D/cti_flows40 --effect $R/mtd_wifi_path/wifi_path_v3_allowdev_3pass.json \
    --scenarios $SCEN --out $P/$out --timing-model $R/mtd_timing/timing_model.json --decode on_mass --warm-start static \
    --recon-capability fullscan --move-model slot --use-price $p --n-folds $NF --fold $f --split-seed 0 --eval-reps 20 \
    --attacker-levels $extra > $P/logs/$(echo $out | tr / _).log 2>&1
  local rc=$?
  echo "$(date +%T) $out rc=$rc"
  [ $rc = 0 ] || tail -5 $P/logs/$(echo $out | tr / _).log
}
export -f one; export P ITERS SEEDS NF
NJ=${PPO_PARALLEL:-22}
echo "$(wc -l < $JOBS) jobs, $NJ in parallel"
xargs -P $NJ -L 1 bash -c 'one "$@"' _ < $JOBS
n_ok=$(ls $P/*/*/*/*/*/*/multi_mtd_ppo_report.json 2>/dev/null | wc -l)
echo "reports: $n_ok / $(wc -l < $JOBS)"
[ "$n_ok" -eq "$(wc -l < $JOBS)" ]
