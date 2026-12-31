#!/bin/bash
# PPO-Lagrangian grid, trimmed plan (EVAL_CRITERIA §11.4, registered before the run), 10-flow subset:
#   main : standing {member, outsider} x budget {0.25,0.5} x fold 0-4 x arm {CTI, no CTI}, p = 0, 10 seeds  -> 40 jobs
#   trend: same grid at budget {0.75,1.0}, 3 seeds (trend only)                                               -> 40 jobs
#   price: standing x budget 0.5 x p {0.01,0.02,0.05,0.1,0.2} x fold 0-4, CTI arm, 3 seeds (sensitivity)       -> 50 jobs
# All jobs: cross-fitted folds, CRN table, attacker levels A1-A3, h = median measured recon time of the 40-flow runs.
source "$(dirname "$0")/../env.sh"
set -uo pipefail
P=$R/ppo
mkdir -p $P/logs
# EVAL_CRITERIA §11.7: techniques the Wi-Fi harness cannot score (no-MTD reference 0) take the wired in-flight rows
EFF=$R/mtd_wifi_path/effect_for_ppo.json
$VPY $L/tools/effect_fallback.py $R/mtd_wifi_path/wifi_path_v3_allowdev_3pass.json /home/user/tifs/results/mtd_effect_matrix_r5.json $EFF
export EFF
JOBS=$P/jobs.txt
: > $JOBS
if [ "$SMOKE" = 1 ]; then
  NF=2; ITERS=20
  for arm in cti nocti; do echo "main/member/$arm/p0/b0.5/f0 member 0.5 0 0 $arm 2" >> $JOBS; done
else
  NF=5; ITERS=600
  for st in member outsider; do for B in 0.25 0.5 0.75 1.0; do for f in 0 1 2 3 4; do for arm in cti nocti; do
    case $B in 0.25|0.5) n=10 ;; *) n=3 ;; esac
    echo "main/$st/$arm/p0/b$B/f$f $st $B $f 0 $arm $n" >> $JOBS
  done; done; done; done
  for st in member outsider; do for p in 0.01 0.02 0.05 0.1 0.2; do for f in 0 1 2 3 4; do
    echo "price/$st/cti/p$p/b0.5/f$f $st 0.5 $f $p cti 3" >> $JOBS
  done; done; done
fi
one() {
  local out=$1 st=$2 B=$3 f=$4 p=$5 arm=$6 seeds=$7
  [ -f $P/$out/multi_mtd_ppo_report.json ] && return 0
  local extra=""
  [ $st = outsider ] && extra="$extra --attacker-standing outsider"
  [ $arm = nocti ] && extra="$extra --obs-mask cti"
  nice -n 15 env OMP_NUM_THREADS=1 CUDA_VISIBLE_DEVICES= $TPY mtd/multi_mtd_ppo.py --pred $R/flow40_eval_v2/ppo_pred_hier_pooled.csv \
    --resources $R/mtd_resource_costs_hop_member.json --budgets $B --iters $ITERS --seeds $seeds --val-frac 0.25 \
    --stop-rule first_contact --rediscover-from $D/cti_flows40 --effect $EFF \
    --scenarios $SUBSET --out $P/$out --timing-model $R/mtd_timing/timing_model.json --decode on_mass --warm-start static \
    --recon-capability fullscan --move-model slot --use-price $p --n-folds $NF --fold $f --split-seed 0 --eval-reps 20 \
    --attacker-levels $extra > $P/logs/$(echo $out | tr / _).log 2>&1
  local rc=$?
  echo "$(date +%T) $out rc=$rc"
  [ $rc = 0 ] || tail -5 $P/logs/$(echo $out | tr / _).log
}
export -f one; export P ITERS NF EFF
NJ=${PPO_PARALLEL:-22}
echo "$(wc -l < $JOBS) jobs, $NJ in parallel"
xargs -P $NJ -L 1 bash -c 'one "$@"' _ < $JOBS
n_ok=$(ls $P/*/*/*/*/*/*/multi_mtd_ppo_report.json 2>/dev/null | wc -l)
echo "reports: $n_ok / $(wc -l < $JOBS)"
[ "$n_ok" -eq "$(wc -l < $JOBS)" ]
