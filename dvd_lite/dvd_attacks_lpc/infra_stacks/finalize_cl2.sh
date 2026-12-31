#!/bin/bash
# After the shard runners of closed loop 2 have all finished: re-run invalid runs once on stack 0 (§12.3, via s11's
# re-run section; every plan block already exists so its main loop only skips), bring the extra stacks down with
# before/after snapshots, then the registered analysis and the evidence for every A2 run.
#   finalize_cl2.sh        (root; waits for results/closed_loop_a2/runners/ to be empty)
set -u
RUN=/home/user/tifs/e2e/e2e_20261217; O=$RUN/results/closed_loop_a2; L=/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc
while [ -n "$(ls $O/runners 2>/dev/null)" ]; do sleep 60; done
echo "$(date +%T) runners finished; claims done: $(ls $O/claims/*/done | wc -l)"
cd $L
export RUN_ID=e2e_20261217 RUN
stdbuf -oL bash pipeline/e2e/steps/s11_closed_loop_a2.sh main >> $RUN/console/cl2_rerun.log 2>&1 < /dev/null
echo "$(date +%T) re-runs done: $(cat $O/invalid.txt 2>/dev/null | wc -l) invalid listed"
for K in 2 1; do bash $L/infra_stacks/stack_down.sh $K > /home/user/tifs/stacks/down_s$K.log 2>&1; echo "stack $K down: $(tail -n 1 /home/user/tifs/stacks/down_s$K.log)"; done
/home/user/tifs/.venv/bin/python tools/closed_loop_a2_stats.py $RUN $O/closed_loop_a2_stats > $O/closed_loop_a2_stats.out 2>&1
echo "$(date +%T) stats done"
/home/user/tifs/.venv/bin/python tools/closed_loop_evidence.py --run-root $RUN --glob '*_wifi_A2_r[34][0-9][0-9]' --out $RUN/results/closed_loop_evidence_a2 > $O/evidence.out 2>&1
echo "$(date +%T) evidence done"
chown -R user:user $RUN/results $RUN/data $RUN/console $RUN/logs 2>/dev/null
echo "$(date +%T) finalize complete"
