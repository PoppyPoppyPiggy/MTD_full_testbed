#!/bin/bash
# After flows40_pipeline (39 x 3 collection): the attacker-strengthening measurements approved on 2026-12-16.
#  1. CTI re-calibration on the measured runs (GPU, background; validation share 0.3, ts / isotonic / ts+iso)
#  2. effect matrix, 5 repetitions per cell, cell order shuffled per repetition, environment failures re-measured
#  3. counter-moves: decoy identification / bypass and quarantine evasion by a new source address (20 each)
#  4. PPO-Lagrangian trained against A2 (3 budgets x 10 seeds, h = measured recon time, measured counter-moves)
#     in parallel with: closed loop, repetitions 1-4 of the 4 policies (rep 0 = mtd_pipeline5)
#  5. analysis: resilience metrics, closed-loop tests, A1/A2/A3 comparison, figures, notebook
# Code: worktree branch cti-flow39-gpu.  Every stage writes one line to logs/followup_pipeline.log.
set -u
WT=/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc
VPY=/home/user/tifs/.venv/bin/python
GPY=/home/user/tifs/.venv_gpu/bin/python
TPY=/usr/bin/python3
LOG=/home/user/tifs/logs
D=/home/user/tifs/data
R=/home/user/tifs/results
P=$LOG/followup_pipeline.log
VIEW=/mnt/c/Users/user/Desktop/tifs_view
asuser() { runuser -u user -- "$@"; }
echo "$(date) waiting for flows40_pipeline" >> $P
while pgrep -f flows40_pipeline.sh >/dev/null; do sleep 60; done
grep -q "DONE$" $LOG/flows40_pipeline.log || echo "$(date) note: flows40_pipeline ended without DONE" >> $P
echo "$(date) start" >> $P

# --- 1. CTI re-calibration (background, GPU, no testbed traffic)
( cd $WT && asuser nice -n 19 env OMP_NUM_THREADS=4 $GPY cti/flow39_eval.py --windows $D/cti_windows_flows40.csv \
    --out $R/flow40_eval_real_cal --protocols real --seeds 5 --val-frac 0.3 >> $LOG/flow40_eval_cal.log 2>&1
  echo "$(date) cti recalibration rc=$?" >> $P ) &
CAL=$!

# --- 2. effect matrix x 5
cd $WT/mtd_internal
MECHS="none,ip_shuffle,mav_port_hop,mav_decoy,web_port_hop,rate_limit,rate_limit@0.5,rate_limit@0.75,src_quarantine,fc_stream_div,wifi_psk_rot,wifi_chan_hop"
echo "$(date) effect matrix x5 start" >> $P
$VPY measure_mtd_effect.py --reps 5 --mechs $MECHS --shuffle-seed 2026 --remeasure-env-errors \
    --out $R/mtd_effect_matrix_r5.json >> $LOG/mtd_effect_r5.log 2>&1
echo "$(date) effect matrix x5 rc=$?" >> $P
$VPY multi_mtd.py revert_all >> $P 2>&1
$VPY $WT/tools/effect_matrix_ci.py --effect $R/mtd_effect_matrix_r5.json --out $R/mtd_effect_matrix_r5_ci >> $P 2>&1

# --- 3. counter-moves
echo "$(date) countermoves start" >> $P
$VPY measure_countermoves.py --n 20 --out $R/mtd_countermoves.json >> $LOG/mtd_countermoves.log 2>&1
echo "$(date) countermoves rc=$?" >> $P
$VPY multi_mtd.py revert_all >> $P 2>&1
chown -R user:user $R

# --- 4a. PPO against A2 (background, CPU, one process per budget)
cd $WT
PIDS=""
for B in 0.1 0.25 0.5; do
  OUTD=$R/multi_mtd_A2_f$B
  [ -d $OUTD ] && mv $OUTD ${OUTD}_superseded_$(date +%Y%m%d%H%M)
  asuser nice -n 19 env OMP_NUM_THREADS=1 $TPY mtd/multi_mtd_ppo.py --pred $R/cti_scenario_eval/P3_predictions.csv \
    --effect $R/mtd_effect_matrix_r5.json --resources $R/mtd_resource_costs.json --out $OUTD \
    --budgets $B --iters 300 --seeds 10 --attacker A2 --attack-budget-s 600 --countermoves $R/mtd_countermoves.json \
    --rediscover-s 60 --rediscover-from $D/cti_flows40 > $LOG/multi_mtd_ppo_A2_f$B.log 2>&1 &
  PIDS="$PIDS $!"
done
echo "$(date) ppo A2 training started:$PIDS" >> $P

# --- 4b. closed loop, repetitions 1-4 (testbed)
POL=$R/multi_mtd/policy_f0.25_s0.json
for REP in 1 2 3 4; do
  for SC in SC1_mission_hijack SC2_mode_hijack SC3_crash SC4_telemetry_deception SC5_c2_denial SC6_web_pivot SC7_exfiltration; do
    for POLICY in none static_all threshold ppo; do
      if ls $D/mtd_closed_loop/*_${SC}_flight_${POLICY}_r${REP}/meta.json >/dev/null 2>&1; then continue; fi
      $VPY mtd/closed_loop.py --scenario $SC --context flight --policy $POLICY --ppo $POL --rep $REP \
          --seed $((5 + REP)) >> $LOG/closed_loop.log 2>&1
      echo "$(date) closed loop r$REP $SC $POLICY rc=$?" >> $P
    done
  done
done
$VPY mtd_internal/multi_mtd.py revert_all >> $P 2>&1
chown -R user:user $R $D/mtd_closed_loop 2>/dev/null
echo "$(date) closed loop done" >> $P
for p in $PIDS; do wait $p; done
echo "$(date) ppo A2 training done" >> $P
asuser $VPY tools/merge_ppo_reports.py --out $R/multi_mtd_A2 $R/multi_mtd_A2_f0.1 $R/multi_mtd_A2_f0.25 $R/multi_mtd_A2_f0.5 >> $P 2>&1

# --- 5. analysis
asuser nice -n 19 $VPY tools/analyze_runs.py --jobs 2 >> $P 2>&1
asuser $VPY tools/closed_loop_stats.py --out $R/closed_loop_stats.json >> $P 2>&1
asuser nice -n 19 env OMP_NUM_THREADS=1 $GPY tools/attacker_compare.py --effect $R/mtd_effect_matrix_r5.json \
    --countermoves $R/mtd_countermoves.json --ppo-a2-dir $R/multi_mtd_A2 --h auto \
    --out $R/attacker_compare_v2 > $LOG/attacker_compare_v2.log 2>&1
echo "$(date) attacker compare rc=$?" >> $P
wait $CAL
asuser nice -n 19 $GPY tools/make_flow40_view.py --report $R/flow40_eval_real_cal --report $R/flow40_eval_real \
    --report $R/flow40_eval_aug --out $R/flow40_view >> $P 2>&1
asuser nice -n 19 $GPY tools/make_figures.py >> $P 2>&1
asuser nice -n 19 $GPY tools/make_notebook.py >> $P 2>&1
asuser nice -n 19 $GPY tools/build_notebook.py --no-validity --no-report >> $P 2>&1
asuser mkdir -p $VIEW/followup
asuser cp $R/mtd_effect_matrix_r5_ci.json $R/mtd_effect_matrix_r5_ci.csv $R/mtd_countermoves.json \
    $R/closed_loop_stats.json $R/attacker_compare_v2/attacker_compare.json $VIEW/followup/ 2>/dev/null
asuser cp $R/tifs_analysis.html $VIEW/tifs_analysis.html 2>/dev/null
echo "$(date) DONE" >> $P
