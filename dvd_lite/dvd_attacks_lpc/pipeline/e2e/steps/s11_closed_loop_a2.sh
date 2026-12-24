#!/bin/bash
# Closed loop, second campaign (EVAL_CRITERIA §12, registered before the run): adaptive attacker A2 (retries a failed
# step up to 2 times, re-scanning first when the target looks moved), Wi-Fi member attacker, flight context.
# Arms: CTI+PPO, best budget-feasible static, threshold rule (fold 0 of member / budget 0.5 / p = 0, as s09); no-MTD
# arm dropped (12/12 reached in s09).  Blocks = (flow, attack seed); every arm of a block uses the same seed (CRN);
# arm order randomised per block (plan file); flows rotate over the 10-flow subset that passed the no-MTD check.
#   smoke : no-MTD A1 run of every subset flow not yet run over Wi-Fi (is the flow scoreable: objective reached?)
#           + one A2 run (SC2, static) to check the retry path end to end
#   plan  : write results/closed_loop_a2/plan.tsv (fixed before the first main run)
#   main  : run the plan until all blocks are done or the time cap (CL2_CAP_H, default 14 h from the first main run)
source "$(dirname "$0")/../env.sh"
set -uo pipefail
RD=$R/ppo/main/member/cti/p0/b0.5/f0
IFS='|' read PP SV TV <<< "$($VPY $E/pick_policies.py $RD)"
OUT2=$R/closed_loop_a2
CL_EXCLUDE=SC3_crash,F13,SC5_c2_denial,F02
mkdir -p $OUT2
touch /home/user/tifs/harness_v3.enabled /home/user/tifs/round5b.skip
# docker events of the campaign, for the evidence page (the daemon keeps no history)
docker events --format '{{json .}}' >> $RUN/logs/docker_events.jsonl 2>/dev/null &
EVP=$!
trap 'kill $EVP 2>/dev/null' EXIT
cl() {
  local SC=$1 POL=$2 REP=$3 PROF=$4; shift 4
  local suf=""; [ $PROF = A2 ] && suf=_A2
  ls -d $D/mtd_closed_loop/*_${SC}_flight_${POL}_wifi${suf}_r${REP} >/dev/null 2>&1 && return
  echo "$(date +%T) >>> $SC $POL $PROF r$REP"
  TIFS_HOP_SCHEDULE=1 TIFS_EXTRA_ALLOW=$WIFI_ATT nice -n 5 $GPY mtd/closed_loop.py --scenario $SC --context flight \
    --policy $POL --cti hier --cti-dir $R/cti_live_pooled --wifi-attacker-ip $WIFI_ATT --attacker-full-scan \
    --policy-report $RD/multi_mtd_ppo_report.json \
    --attacker-profile $PROF --retries 2 --rep $REP --seed $REP "$@"
  echo "$(date +%T) <<< $SC $POL $PROF r$REP rc=$?"
}
arm() {   # arm name -> closed_loop.py policy + flags
  case $1 in
    ppo) cl $2 ppo $3 $4 --ppo $PP ;;
    static) cl $2 static_all $3 $4 --on-levels $SV ;;
    threshold) cl $2 threshold $3 $4 --on-levels $TV ;;
    none) cl $2 none $3 $4 ;;
  esac
}
case "${1:-main}" in
smoke)
  for F in ${SUBSET//,/ }; do
    case ",$SCEN," in *",$F,"*) continue ;; esac          # already run over Wi-Fi in s09 (12/12 reached)
    # §11.5: flows that lose the vehicle (flight_termination: SC3, F13) or cut the link (link_flood: SC5, F02) are
    # not run in the flight closed loop - the next run's flight could not be set up
    case ",$CL_EXCLUDE," in *",$F,"*) echo "skip $F (EVAL_CRITERIA 11.5)"; continue ;; esac
    arm none $F 300 A1
  done
  arm static SC2_mode_hijack 300 A2
  $VPY $L/tools/closed_loop_a2_plan.py smoke --data $D/mtd_closed_loop --subset $SUBSET --scen $SCEN \
    --exclude $CL_EXCLUDE --out $OUT2/smoke.json
  ;;
plan)
  $VPY $L/tools/closed_loop_a2_plan.py plan --smoke $OUT2/smoke.json --out $OUT2/plan.tsv --seed 2026 \
    --first-seed 301 --blocks ${CL2_BLOCKS:-130} --threshold-blocks ${CL2_THR_BLOCKS:-20}
  sha256sum $OUT2/plan.tsv
  ;;
main)
  [ -f $OUT2/plan.tsv ] || { echo "no plan"; exit 1; }
  T0=$(cat $OUT2/t0 2>/dev/null || { date +%s > $OUT2/t0; cat $OUT2/t0; })
  CAP=$(( T0 + ${CL2_CAP_H:-14} * 3600 ))
  tail -n +2 $OUT2/plan.tsv | while IFS=$'\t' read B F REP ORDER; do
    [ "$(date +%s)" -ge "$CAP" ] && { echo "$(date +%T) time cap reached before block $B"; break; }
    echo "$(date +%T) === block $B $F r$REP order $ORDER"
    for A in ${ORDER//,/ }; do arm $A $F $REP A2 < /dev/null; done
  done
  # §12.3: an invalid run is run once more with the same seed (the invalid one is moved aside, not deleted)
  if [ ! -f $OUT2/rerun.done ]; then
    mkdir -p $D/mtd_closed_loop_invalid
    $VPY $L/tools/closed_loop_a2_plan.py invalid --data $D/mtd_closed_loop > $OUT2/invalid.txt
    while read DIR F A REP; do
      [ "$(date +%s)" -ge "$CAP" ] && { echo "time cap: no re-run of $DIR"; continue; }
      mv "$DIR" $D/mtd_closed_loop_invalid/ && echo "re-run $F $A r$REP (invalid: $(basename $DIR))"
      arm $A $F $REP A2 < /dev/null
    done < $OUT2/invalid.txt
    touch $OUT2/rerun.done
  fi
  ;;
esac
$VPY mtd_internal/multi_mtd.py revert_all
rm -f /home/user/tifs/harness_v3.enabled
