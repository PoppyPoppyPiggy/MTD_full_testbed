#!/bin/bash
# MTD measurements on the testbed, one part per call:
#   resources | hop_member | wifi_effect | recon | timing | timing_fit | observe
source "$(dirname "$0")/../env.sh"
set -euo pipefail
cd $L/mtd_internal
v3() { touch /home/user/tifs/harness_v3.enabled; }
if [ "$SMOKE" = 1 ]; then
  RES="--mechs ip_shuffle --levels 1.0 --window 20 --ref-reps 1"
  HOP="--levels 1.0 --window 30"
  WMECH="--mechs none,ip_shuffle,mav_port_hop"; WTECH=recon_scan,mavlink_fingerprint,mode_inject; PASSES=1
  RECON="--n-v1 1 --n-v2 1"; TIM="--n 1 --specs mav_port_hop@1.0"; OBS="1.0:60"
else
  RES="--window 60 --levels 0.5,0.75,1.0"
  HOP="--levels 0.5,0.75,1.0 --window 150"
  # trimmed plan §11.3: all 10 techniques of the subset, 2 new passes + the earlier v3 pass (7 techniques)
  WMECH=""; WTECH=recon_scan,mavlink_fingerprint,param_extract,mission_extract,mode_inject,battery_spoof,cc_bruteforce,waypoint_inject,flight_termination,link_flood; PASSES=2
  RECON="--n-v1 5 --n-v2 10"; TIM="--n 6"; OBS="1.0:600,0.75:300,0.5:300"
fi
case $1 in
  resources)  rm -f /home/user/tifs/harness_v3.enabled
              $VPY measure_mtd_resources.py $RES --out $R/mtd_resource_costs.json ;;
  hop_member) v3; TIFS_HOP_SCHEDULE=1 nice -n 5 $VPY measure_mtd_resources.py --member --mechs mav_port_hop,web_port_hop \
                $HOP --probe-every 3 --ref-reps 1 --out $R/mtd_resource_costs_hop_member_raw.json
              $VPY multi_mtd.py revert_all
              $VPY $L/tools/merge_member_costs.py $R/mtd_resource_costs.json $R/mtd_resource_costs_hop_member_raw.json \
                $R/mtd_resource_costs_hop_member.json ;;
  # mechanisms x techniques over the Wi-Fi path, 3 passes (was 1): n = 3 per cell
  wifi_effect) v3
              F=()
              for k in $(seq 1 $PASSES); do
                F+=($R/mtd_wifi_path/wifi_path_v3_allowdev_pass$k.json)
                [ -f $R/mtd_wifi_path/wifi_path_v3_allowdev_pass$k.done ] && continue
                TIFS_EXTRA_ALLOW=$WIFI_ATT nice -n 5 $VPY measure_wifi_path.py --attacker-ip $WIFI_ATT --out $R/mtd_wifi_path \
                  $WMECH --techs $WTECH --tag _pass$k
                touch $R/mtd_wifi_path/wifi_path_v3_allowdev_pass$k.done
              done
              [ "$SMOKE" = 1 ] || F=(/home/user/tifs/results/mtd_wifi_path/wifi_path_v3_allowdev.json "${F[@]}")
              $VPY $E/merge_rows.py $R/mtd_wifi_path/wifi_path_v3_allowdev_3pass.json "${F[@]}" ;;
  recon)      v3; nice -n 5 $GPY measure_recon_versions.py $RECON --out $R/recon_versions ;;
  timing)     v3; nice -n 5 $VPY measure_timing.py $TIM --out $R/mtd_timing/timing_recon2.json ;;
  # NOTE: fit_timing's kill-chain P(learn) check reads closed-loop runs; the e2e closed loop comes later, so it reads
  # the pre-e2e v3 closed-loop runs (data/mtd_closed_loop) - recorded as a deviation in OVERNIGHT_LOG
  timing_fit) nice -n 10 $VPY $L/tools/fit_timing.py --timing $R/mtd_timing/timing_recon2.json \
                --pred $R/flow40_eval_v2/ppo_pred_hier_pooled.csv --data $D --closed-loop /home/user/tifs/data/mtd_closed_loop \
                --out $R/mtd_timing/timing_model.json ;;
  observe)    v3; TIFS_HOP_SCHEDULE=1 $VPY measure_observe_delay.py --plan $OBS ;;
esac
$VPY multi_mtd.py revert_all >/dev/null 2>&1 || true
