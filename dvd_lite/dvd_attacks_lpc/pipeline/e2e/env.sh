#!/bin/bash
# Paths and interpreters for one end-to-end run (sourced by every step script). RUN is set by 00_run_all.sh.
: "${RUN:?RUN not set}"
export L=/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc
export E=$L/pipeline/e2e
export VPY=/home/user/tifs/.venv/bin/python        # scapy, sklearn, pymavlink (testbed steps)
export GPY=/home/user/tifs/.venv_gpu/bin/python    # torch + CUDA (CTI)
export TPY=/home/user/tifs/.venv_gpu/bin/python    # torch, run on CPU for PPO (CUDA hidden in s07)
# every output of this run stays under $RUN (tifs/config.py reads TIFS_DATA / TIFS_RESULTS)
export TIFS_DATA=$RUN/data TIFS_RESULTS=$RUN/results
export D=$TIFS_DATA R=$TIFS_RESULTS
export TIFS_CMDLOG=$RUN/logs/commands.jsonl       # attacker + MTD commands, verbatim (tifs/testbed.sh)
export WIFI_ATT=192.168.13.15                      # allow-listed Wi-Fi attacker address (not online otherwise)
export SCEN=SC2_mode_hijack,SC4_telemetry_deception,SC6_web_pivot,SC7_exfiltration   # measured over Wi-Fi
# SMOKE=1: every step with tiny sizes (one scenario, a few cells, 2 seeds), to check the chain end to end in ~1.5 h
export SMOKE=${SMOKE:-0}
# representative 10-flow subset for the simulator (EVAL_CRITERIA §11.1, tools/select_flow_subset.py)
export SUBSET=SC1_mission_hijack,SC2_mode_hijack,SC3_crash,SC4_telemetry_deception,SC5_c2_denial,SC6_web_pivot,SC7_exfiltration,F04,F13,F02
[ "$SMOKE" = 1 ] && export SCEN=SC2_mode_hijack SUBSET=SC2_mode_hijack
mkdir -p "$D" "$R" "$RUN/logs"
cd "$L"
