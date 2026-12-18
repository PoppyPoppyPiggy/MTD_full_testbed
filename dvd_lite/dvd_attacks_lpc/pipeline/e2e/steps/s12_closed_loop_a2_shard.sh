#!/bin/bash
# Closed loop 2 (EVAL_CRITERIA §12), parallel execution (§12.4, an execution change): one runner per DVD-lite stack
# (TIFS_STACK = 0 original, 1 / 2 extra stacks from infra_stacks/stack_up.sh). Every runner walks the SAME fixed plan
# (results/closed_loop_a2/plan.tsv, sha256 registered) in order and takes the next block nobody has taken (mkdir
# claim, atomic); a whole block - all its arms, same seed, plan arm order - runs on one stack. Arms already present
# (a block begun by s11 before the switch) are skipped by cl(). Same time cap (t0 of the first main run).
#   s12_closed_loop_a2_shard.sh STACK
# Only stack 0's runner records docker events; no runner removes the harness flag (the last one to finish does).
source "$(dirname "$0")/../env.sh"
set -uo pipefail
K=${1:?stack}
export TIFS_STACK=$K
RD=$R/ppo/main/member/cti/p0/b0.5/f0
IFS='|' read PP SV TV <<< "$($VPY $E/pick_policies.py $RD)"
OUT2=$R/closed_loop_a2
mkdir -p $OUT2/claims $OUT2/runners
[ -f $OUT2/plan.tsv ] || { echo "no plan"; exit 1; }
touch /home/user/tifs/harness_v3.enabled /home/user/tifs/round5b.skip
echo $$ > $OUT2/runners/s$K
if [ "$K" = 0 ]; then
  docker events --format '{{json .}}' >> $RUN/logs/docker_events.jsonl 2>/dev/null &
  EVP=$!
  trap 'kill $EVP 2>/dev/null' EXIT
fi
T0=$(cat $OUT2/t0)
CAP=$(( T0 + ${CL2_CAP_H:-14} * 3600 ))
cl() {
  local SC=$1 POL=$2 REP=$3 PROF=$4; shift 4
  local suf=""; [ $PROF = A2 ] && suf=_A2
  ls -d $D/mtd_closed_loop/*_${SC}_flight_${POL}_wifi${suf}_r${REP} >/dev/null 2>&1 && return
  echo "$(date +%T) [s$K] >>> $SC $POL $PROF r$REP"
  TIFS_HOP_SCHEDULE=1 TIFS_EXTRA_ALLOW=$WIFI_ATT nice -n 5 $GPY mtd/closed_loop.py --scenario $SC --context flight \
    --policy $POL --cti hier --cti-dir $R/cti_live_pooled --wifi-attacker-ip $WIFI_ATT --attacker-full-scan \
    --attacker-profile $PROF --retries 2 --rep $REP --seed $REP "$@"
  echo "$(date +%T) [s$K] <<< $SC $POL $PROF r$REP rc=$?"
}
arm() {
  case $1 in
    ppo) cl $2 ppo $3 $4 --ppo $PP ;;
    static) cl $2 static_all $3 $4 --on-levels $SV ;;
    threshold) cl $2 threshold $3 $4 --on-levels $TV ;;
  esac
}
if [ "${2:-}" = validate ]; then
  # §12.4 validation: blocks 1-3 of the plan (already run on stack 0) on this stack, written to data_validation/
  # (never pooled with the campaign); then tools/stack_validation.py applies the fixed acceptance rule
  # one directory per stack: cl() skips an arm whose run directory exists, and every stack runs the same blocks
  export TIFS_DATA=$RUN/data_validation/s$K; D=$TIFS_DATA
  mkdir -p $D/mtd_closed_loop
  sed -n '2,4p' $OUT2/plan.tsv | while IFS=$'\t' read B F REP ORDER; do
    echo "$(date +%T) [s$K] === validation block $B $F r$REP order $ORDER"
    for A in ${ORDER//,/ }; do arm $A $F $REP A2 < /dev/null; done
  done
  $VPY mtd_internal/multi_mtd.py revert_all
  rm -f $OUT2/runners/s$K
  exit 0
fi
tail -n +2 $OUT2/plan.tsv | while IFS=$'\t' read B F REP ORDER; do
  [ "$(date +%s)" -ge "$CAP" ] && { echo "$(date +%T) [s$K] time cap reached before block $B"; break; }
  [ -f $OUT2/stop.s$K ] && { echo "$(date +%T) [s$K] stop file"; break; }
  mkdir $OUT2/claims/$B 2>/dev/null || continue
  echo "$K $(date +%s)" > $OUT2/claims/$B/by
  echo "$(date +%T) [s$K] === block $B $F r$REP order $ORDER"
  for A in ${ORDER//,/ }; do arm $A $F $REP A2 < /dev/null; done
  touch $OUT2/claims/$B/done
done
$VPY mtd_internal/multi_mtd.py revert_all
rm -f $OUT2/runners/s$K
echo "$(date +%T) [s$K] runner done; still running: $(ls $OUT2/runners | tr '\n' ' ')"
