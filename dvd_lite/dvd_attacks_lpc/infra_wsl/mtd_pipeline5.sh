#!/bin/bash
# Resumes mtd_pipeline4 after it was stopped on 2026-12-15 23:01 KST:
#   - effect matrix: step 06 crashed on an attack-tool timeout under src_quarantine (rows for src_quarantine,
#     fc_stream_div, wifi_psk_rot, wifi_chan_hop missing); battery_spoof was scored False by a predicate bug
#   -> rescore recorded rows, measure only the missing rows (same --reps 1, same mechanism list), then PPO,
#      closed loop, analysis and notebook.  Resource costs (step 05) were complete and are kept.
set -u
REPO=/home/user/tifs/MTD_full_testbed/dvd_lite/dvd_attacks_lpc
VPY=/home/user/tifs/.venv/bin/python
LOG=/home/user/tifs/logs
R=/home/user/tifs/results
P=$LOG/mtd_pipeline5.log
echo "$(date) start" >> $P
cp -n $R/mtd_effect_matrix.json $R/mtd_effect_matrix_before_rescore_20261215.json
cd $REPO/mtd_internal
$VPY measure_mtd_effect.py --rescore >> $P 2>&1
MECHS="none,ip_shuffle,mav_port_hop,mav_decoy,web_port_hop,rate_limit,rate_limit@0.5,rate_limit@0.75,src_quarantine,fc_stream_div,wifi_psk_rot,wifi_chan_hop"
$VPY measure_mtd_effect.py --reps 1 --mechs $MECHS >> $LOG/mtd_effect.log 2>&1
echo "$(date) effect matrix rc=$?" >> $P
$VPY multi_mtd.py revert_all >> $P 2>&1
chown -R user:user $R
cd $REPO
for H in none 60; do
  OUTD=$R/multi_mtd; EXTRA=""
  if [ $H != none ]; then OUTD=$R/multi_mtd_rediscover$H; EXTRA="--rediscover-s $H"; fi
  if [ -d $OUTD ]; then mv $OUTD ${OUTD}_superseded_20261215; fi
  sudo -u user nice -n 10 /usr/bin/python3 mtd/multi_mtd_ppo.py --pred $R/cti_scenario_eval/P3_predictions.csv \
    --effect $R/mtd_effect_matrix.json --resources $R/mtd_resource_costs.json --out $OUTD \
    --budgets 0.1,0.25,0.5 --iters 300 --seeds 3 $EXTRA > $LOG/multi_mtd_ppo_$H.log 2>&1
  echo "$(date) ppo rediscover=$H rc=$?" >> $P
done
POL=$R/multi_mtd/policy_f0.25_s0.json
for SC in SC1_mission_hijack SC2_mode_hijack SC3_crash SC4_telemetry_deception SC5_c2_denial SC6_web_pivot SC7_exfiltration; do
  for POLICY in none static_all threshold ppo; do
    if ls /home/user/tifs/data/mtd_closed_loop/*_${SC}_flight_${POLICY}_r0/meta.json >/dev/null 2>&1; then continue; fi
    $VPY mtd/closed_loop.py --scenario $SC --context flight --policy $POLICY --ppo $POL --rep 0 --seed 5 >> $LOG/closed_loop.log 2>&1
    echo "$(date) closed loop $SC $POLICY rc=$?" >> $P
  done
done
$VPY mtd_internal/multi_mtd.py revert_all >> $P 2>&1
chown -R user:user $R /home/user/tifs/data 2>/dev/null
runuser -u user -- nice -n 19 $VPY tools/analyze_runs.py --jobs 2 >> $P 2>&1
runuser -u user -- nice -n 19 $VPY tools/build_notebook.py >> $P 2>&1
echo "$(date) DONE" >> $P
