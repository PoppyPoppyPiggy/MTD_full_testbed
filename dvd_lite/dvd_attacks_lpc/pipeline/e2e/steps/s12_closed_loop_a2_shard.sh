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
# hwsim lock (infra_stacks/hwsim_lock.sh, added 20 Dec): hold a shared lock on /run/lock/hwsim.lock for the runner's
# lifetime; wait while another project holds it exclusively to reload the module
source "$L/infra_stacks/hwsim_lock.sh"
hwsim_lock_shared s$K
# disk and capture guards (infra_stacks/run_guard.sh, added 20 Dec after the disk filled): no run starts with < 50 GB
# free; a run directory over the size cap has its captures stopped and is set aside as a testbed fault; any tcpdump
# still writing into a run's directory after the run is stopped
source "$L/infra_stacks/run_guard.sh"
RUN_GUARD_STOP=$OUT2/stop.s$K
echo $$ > $OUT2/runners/s$K
if [ "$K" = 0 ]; then
  docker events --format '{{json .}}' >> $RUN/logs/docker_events.jsonl 2>/dev/null &
  EVP=$!
  trap 'kill $EVP 2>/dev/null' EXIT
fi
T0=$(cat $OUT2/t0)
CAP=$(( T0 + ${CL2_CAP_H:-14} * 3600 ))
# Testbed guard (added 19 Dec 02:00 after the hwsim outage, OVERNIGHT_LOG): before and after every run, this
# stack's radios (CC wlan1, GCS wlan2, attacker wlan3), the GCS association and a GCS heartbeat over the Wi-Fi.
# Failed before a run: the runner pauses (re-checks every 60 s) and starts nothing. Failed after a run, or a run
# that wrote no meta.json: the run directory is moved to _superseded_testbed_fault/ (not a result) and the same arm,
# same seed, runs again once the testbed passes. Decided on the testbed state only, never on the run's outcome.
if [ "$K" = 0 ]; then SP=""; else SP="tifs-s$K-"; fi
preflight() {
  docker exec ${SP}companion-computer-lite test -e /sys/class/net/wlan1 || { echo "CC wlan1 missing"; return 1; }
  docker exec ${SP}attacker test -e /sys/class/net/wlan3 || { echo "attacker wlan3 missing"; return 1; }
  docker exec ${SP}ground-control-station-lite wpa_cli -i wlan2 status 2>/dev/null | grep -q wpa_state=COMPLETED \
    || { echo "GCS not associated"; return 1; }
  # the C2 Wi-Fi carries traffic GCS -> CC. Between runs the vehicle stack is down (mavlink-router starts with
  # stage1), so the heartbeat itself is checked inside every run by prepare(); a run without it gets valid_run = false
  docker exec ${SP}ground-control-station-lite ping -c 3 -W 2 -I wlan2 192.168.13.1 > /dev/null 2>&1 \
    || { echo "GCS cannot reach the CC over Wi-Fi"; return 1; }
}
wait_testbed() {
  local why
  while ! why=$(preflight); do
    echo "$(date +%T) [s$K] testbed check failed ($why): paused"
    [ -f $OUT2/stop.s$K ] && return 1
    sleep 60
  done
}
cl() {
  local SC=$1 POL=$2 REP=$3 PROF=$4; shift 4
  local suf=""; [ $PROF = A2 ] && suf=_A2
  local pat="$D/mtd_closed_loop/*_${SC}_flight_${POL}_wifi${suf}_r${REP}" rc dir why
  ls -d $pat >/dev/null 2>&1 && return
  for try in 1 2 3; do
    wait_testbed || return 1
    disk_guard s$K || return 1
    echo "$(date +%T) [s$K] >>> $SC $POL $PROF r$REP"
    size_watch "$pat" & local SW=$!
    TIFS_HOP_SCHEDULE=1 TIFS_EXTRA_ALLOW=$WIFI_ATT nice -n 5 $GPY mtd/closed_loop.py --scenario $SC --context flight \
      --policy $POL --cti hier --cti-dir $R/cti_live_pooled --wifi-attacker-ip $WIFI_ATT --attacker-full-scan \
      --policy-report $RD/multi_mtd_ppo_report.json \
      --attacker-profile $PROF --retries 2 --rep $REP --seed $REP "$@"
    rc=$?; why=""
    kill $SW 2>/dev/null; wait $SW 2>/dev/null
    kill_stray_captures "$pat"
    echo "$(date +%T) [s$K] <<< $SC $POL $PROF r$REP rc=$rc"
    dir=$(ls -d $pat 2>/dev/null | head -1)
    if [ -n "$dir" ] && [ -f "$dir/SIZE_CAP_EXCEEDED" ]; then why="run directory over the size cap"
    elif [ -n "$dir" ] && [ -f "$dir/meta.json" ] && why=$(preflight); then return 0; fi
    [ -z "${why:-}" ] && why="no meta.json"
    echo "$(date +%T) [s$K] testbed fault ($why): run set aside, same arm again"
    mkdir -p $D/_superseded_testbed_fault
    [ -n "$dir" ] && mv "$dir" $D/_superseded_testbed_fault/
    $VPY mtd_internal/multi_mtd.py revert_all > /dev/null 2>&1
  done
  echo "$(date +%T) [s$K] three testbed faults on one arm: stopping this runner"; touch $OUT2/stop.s$K; return 1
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
  ok=1
  for A in ${ORDER//,/ }; do arm $A $F $REP A2 < /dev/null || { ok=0; break; }; done
  # a block is done only with every arm's run present; otherwise its claim is released (finished arms are kept)
  [ $ok = 1 ] && touch $OUT2/claims/$B/done || { rm -rf $OUT2/claims/$B; echo "$(date +%T) [s$K] block $B released"; break; }
done
$VPY mtd_internal/multi_mtd.py revert_all
rm -f $OUT2/runners/s$K
echo "$(date +%T) [s$K] runner done; still running: $(ls $OUT2/runners | tr '\n' ' ')"
# data retention (docs/DATA_RETENTION.md, added 23 Dec): the last runner to finish compresses the finished runs'
# pcaps and removes what the rules allow, logging every path and size to ~/tifs/results/retention/
if [ -z "$(ls $OUT2/runners)" ]; then
  nice $TPY $L/tools/data_retention.py --apply --compress $D/mtd_closed_loop >> $RUN/logs/retention.log 2>&1 \
    && echo "$(date +%T) [s$K] data retention done (logs/retention.log)"
fi
