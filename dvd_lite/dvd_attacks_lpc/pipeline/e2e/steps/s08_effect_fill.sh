#!/bin/bash
# Wired effect matrix (12 mechanism specs x 10 techniques, toward 5 reps) while the PPO grid runs offline: the
# testbed would otherwise be idle.  Stops when the PPO step is done; the rows written so far are kept.
source "$(dirname "$0")/../env.sh"
cd $L/mtd_internal
rm -f /home/user/tifs/harness_v3.enabled
T="recon_scan,mavlink_fingerprint,cc_bruteforce,param_extract,mission_extract,waypoint_inject,mode_inject,battery_spoof,flight_termination,link_flood"
MS=none,ip_shuffle,mav_port_hop,mav_decoy,web_port_hop,rate_limit,rate_limit@0.5,rate_limit@0.75,src_quarantine,fc_stream_div,wifi_psk_rot,wifi_chan_hop
REPS=5
[ "$SMOKE" = 1 ] && { T=recon_scan; MS=none,rate_limit; REPS=1; }
nice -n 5 $VPY measure_mtd_effect.py --reps $REPS --shuffle-seed 2026 --remeasure-env-errors \
  --mechs $MS --techs $T --out $R/mtd_effect_matrix_e2e.json &
M=$!
until [ -f $RUN/steps/ppo.done ] || ! kill -0 $M 2>/dev/null || grep -qs '"rc": [1-9]' $RUN/steps/ppo.json; do sleep 60; done
kill -INT $M 2>/dev/null; sleep 20; kill $M 2>/dev/null
$VPY multi_mtd.py revert_all
python3 -c "import json; r=json.load(open('$R/mtd_effect_matrix_e2e.json'))['rows']; print(len(r), 'rows')" || true
exit 0
