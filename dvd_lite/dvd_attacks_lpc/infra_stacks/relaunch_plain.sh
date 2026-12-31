#!/bin/bash
# Relaunch the s12 shard runners without `script` (its stdin was /dev/null, so it never drained the pty and the console
# logs stayed empty; a full pty buffer would block a run). For each stack: ask the runner to stop at its next block
# boundary (stop.sK), wait for it to exit, then start it again with plain redirection to console/cl2_shard_sK.log.
set -u
RUN=/home/user/tifs/e2e/e2e_20261217; O=$RUN/results/closed_loop_a2; L=/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc
STACKS=${1:-"0 1 2"}
for K in $STACKS; do touch $O/stop.s$K; done
pending="$STACKS"
while [ -n "$pending" ]; do
  next=""
  for K in $pending; do
    if pgrep -f "s12_closed_loop_a2_shard.sh $K\$" > /dev/null; then next="$next $K"; continue; fi
    rm -f $O/stop.s$K
    [ -f $RUN/console/cl2_shard_s$K.log ] && mv $RUN/console/cl2_shard_s$K.log $RUN/console/cl2_shard_s$K.script_empty.log
    cd $L && RUN_ID=e2e_20261217 RUN=$RUN setsid nohup stdbuf -oL -eL bash pipeline/e2e/steps/s12_closed_loop_a2_shard.sh $K \
      >> $RUN/console/cl2_shard_s$K.log 2>&1 < /dev/null &
    echo "$(date +%T) stack $K relaunched (plain log)"
  done
  pending=$(echo $next)
  [ -n "$pending" ] && sleep 10
done
echo "$(date +%T) all relaunched"
