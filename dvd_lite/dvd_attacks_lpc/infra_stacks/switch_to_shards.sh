#!/bin/bash
# Switch closed loop 2 from the single-stack runner (s11, stack 0) to one shard runner per stack (s12), at a run
# boundary: HOLD makes the next closed_loop.py wait before it starts; once stack 0's current run is over, the s11
# runner (and its docker-events recorder) is stopped, blocks whose arms all exist are marked claimed, stack 0's
# runner starts first (it takes the half-done block, so a block stays on one stack), then stacks 1, 2.
#   switch_to_shards.sh "1 2"      (root; the stacks that passed validation)
set -uo pipefail
STACKS=${1:-"1 2"}
RUN=/home/user/tifs/e2e/e2e_20261217; OUT2=$RUN/results/closed_loop_a2; L=/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc
HOLD=/home/user/tifs/closed_loop.hold
touch $HOLD
echo "$(date +%T) hold set; waiting for stack 0's current run"
# the next stack-0 closed_loop.py prints "waiting: <HOLD> exists" before it touches anything (no run directory yet)
until tail -n 1 $RUN/console/cl2_main.log | grep -q "waiting: $HOLD exists"; do sleep 5; done
echo "$(date +%T) stack 0 idle"
for p in $(pgrep -f 's11_closed_loop_a2.sh main'); do echo "s11 runner $p"; kill -KILL $p; done
for p in $(pgrep -f 'mtd/closed_loop.py'); do
  tr '\0' '\n' < /proc/$p/environ 2>/dev/null | grep -q '^TIFS_STACK=' || { echo "waiting closed_loop $p"; kill -TERM $p; }
done
for p in $(pgrep -f "docker events --format"); do echo "events recorder $p"; kill $p; done
sleep 2
mkdir -p $OUT2/claims $OUT2/runners
tail -n +2 $OUT2/plan.tsv | while IFS=$'\t' read B F REP ORDER; do
  n=0; for A in ${ORDER//,/ }; do
    P=$A; [ $A = static ] && P=static_all
    ls -d $RUN/data/mtd_closed_loop/*_${F}_flight_${P}_wifi_A2_r${REP} > /dev/null 2>&1 && n=$((n + 1))
  done
  na=$(echo ${ORDER//,/ } | wc -w)
  if [ $n = $na ]; then mkdir -p $OUT2/claims/$B && echo "0 s11" > $OUT2/claims/$B/by && touch $OUT2/claims/$B/done
  elif [ $n -gt 0 ]; then echo "block $B half done ($n/$na arms)"; fi
done
echo "claimed (done by s11): $(ls $OUT2/claims | wc -l) blocks"
rm -f $HOLD
cd $L
export RUN_ID=e2e_20261217 RUN
setsid nohup script -q -c "bash pipeline/e2e/steps/s12_closed_loop_a2_shard.sh 0" $RUN/console/cl2_shard_s0.log > /dev/null 2>&1 < /dev/null &
sleep 15
for K in $STACKS; do
  setsid nohup script -q -c "bash pipeline/e2e/steps/s12_closed_loop_a2_shard.sh $K" $RUN/console/cl2_shard_s$K.log > /dev/null 2>&1 < /dev/null &
  sleep 3
done
sleep 10
ps -eo pid,args | grep 's12_closed' | grep -v grep
