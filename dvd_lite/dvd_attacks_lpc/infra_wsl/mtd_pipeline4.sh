#!/bin/bash
# after pipeline3 (scenario runs + CTI classifier):
#   measured resource use per mechanism x intensity -> measured effect matrix (incl. rate_limit levels)
#   -> resource-constrained PPO (intensity levels, shadow prices) -> real-time closed-loop runs -> HTML report
set -u
REPO=/home/user/tifs/MTD_full_testbed/dvd_lite/dvd_attacks_lpc
VPY=/home/user/tifs/.venv/bin/python
LOG=/home/user/tifs/logs
R=/home/user/tifs/results
P=$LOG/mtd_pipeline4.log
echo "$(date) waiting for pipeline3" >> $P
while pgrep -f cti_pipeline3.sh >/dev/null; do sleep 60; done
echo "$(date) pipeline3 done" >> $P
cd $REPO/mtd_internal
$VPY measure_mtd_resources.py --window 60 --levels 0.5,0.75,1.0 >> $LOG/mtd_resources.log 2>&1
echo "$(date) resource costs rc=$?" >> $P
MECHS="none,ip_shuffle,mav_port_hop,mav_decoy,web_port_hop,rate_limit,rate_limit@0.5,rate_limit@0.75,src_quarantine,fc_stream_div,wifi_psk_rot,wifi_chan_hop"
$VPY measure_mtd_effect.py --reps 1 --mechs $MECHS >> $LOG/mtd_effect.log 2>&1
echo "$(date) effect matrix rc=$?" >> $P
$VPY multi_mtd.py revert_all >> $P 2>&1
chown -R user:user $R
cd $REPO
for H in none 60; do
  OUTD=$R/multi_mtd; EXTRA=""
  if [ $H != none ]; then OUTD=$R/multi_mtd_rediscover$H; EXTRA="--rediscover-s $H"; fi
  sudo -u user /usr/bin/python3 mtd/multi_mtd_ppo.py --pred $R/cti_scenario_eval/P3_predictions.csv \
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
$VPY tools/build_report_html.py >> $P 2>&1
chown -R user:user $R /home/user/tifs/data
echo "$(date) DONE" >> $P
