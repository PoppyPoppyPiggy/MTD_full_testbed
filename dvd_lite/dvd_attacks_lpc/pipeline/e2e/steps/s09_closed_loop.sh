#!/bin/bash
# Closed-loop validation on the testbed (EVAL_CRITERIA §7): 4 arms x SC2/4/6/7 x 3 reps = 48 flight runs, Wi-Fi
# attacker (allow-listed member address), attacker seed = rep for every arm, synchronised hop schedule (as the
# simulator's slot model).  Policies: member, budget 0.5, p = 0, fold 0, CTI arm (selected-median seed).
source "$(dirname "$0")/../env.sh"
set -uo pipefail
RD=$R/ppo/main/member/cti/p0/b0.5/f0
IFS='|' read PP SV TV <<< "$($VPY $E/pick_policies.py $RD)"
echo "ppo=$PP static=$SV threshold=$TV"
touch /home/user/tifs/harness_v3.enabled /home/user/tifs/round5b.skip
cl() {
  local SC=$1 POL=$2 REP=$3; shift 3
  ls -d $D/mtd_closed_loop/*_${SC}_flight_${POL}_wifi_r${REP} >/dev/null 2>&1 && return
  echo "$(date +%T) >>> $SC $POL r$REP"
  TIFS_HOP_SCHEDULE=1 TIFS_EXTRA_ALLOW=$WIFI_ATT nice -n 5 $GPY mtd/closed_loop.py --scenario $SC --context flight \
    --policy $POL --cti hier --cti-dir $R/cti_live_pooled --wifi-attacker-ip $WIFI_ATT --attacker-full-scan \
    --policy-report $RD/multi_mtd_ppo_report.json \
    --rep $REP --seed $REP "$@"
  echo "$(date +%T) <<< $SC $POL r$REP rc=$?"
}
if [ "$SMOKE" = 1 ]; then
  cl SC2_mode_hijack none 201
  cl SC2_mode_hijack ppo 201 --ppo $PP
else
  for REP in 201 202 203; do
    for SC in ${SCEN//,/ }; do
      cl $SC none $REP
      # no budget-feasible seed on validation -> no selected policy (EVAL_CRITERIA 11.8): the PPO arm is reported
      # as "no selected policy", the other arms still run
      [ -n "$PP" ] && cl $SC ppo $REP --ppo $PP
      [ "$SV" != none ] && cl $SC static_all $REP --on-levels $SV
      [ "$TV" != none ] && cl $SC threshold $REP --on-levels $TV
    done
  done
fi
$VPY mtd_internal/multi_mtd.py revert_all
rm -f /home/user/tifs/harness_v3.enabled
ls -d $D/mtd_closed_loop/*_r20[123] | wc -l
