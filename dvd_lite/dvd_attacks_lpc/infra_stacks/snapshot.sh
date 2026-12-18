#!/bin/bash
# State of everything that is NOT ours, before and after an extra stack is brought up or down, so any side effect
# shows as a diff: other projects' containers (id, state, start time, restarts), their networks, hwsim radios and
# wireless interfaces in the host and in every running container's netns, loaded module parameters.
#   snapshot.sh OUT_FILE
set -u
OUT=$1
H=/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc/infra_stacks/hwsim_radio.py
{
  echo "## containers (not tifs-s*)"
  docker ps -a --format '{{.Names}}' | grep -v '^tifs-s' | sort | while read -r c; do
    docker inspect -f '{{.Name}} {{.Id}} {{.State.Status}} {{.State.StartedAt}} restarts={{.RestartCount}}' "$c"
  done
  echo "## networks (not tifs-s*)"
  docker network ls --format '{{.Name}} {{.ID}}' | grep -v '^tifs-s' | sort
  echo "## hwsim module"
  cat /sys/module/mac80211_hwsim/parameters/* 2>/dev/null | tr '\n' ' '; echo
  echo "## radios + wireless interfaces, host netns"
  python3 $H list; iw dev 2>/dev/null | grep -E 'phy#|Interface|channel|ssid'
  docker ps --format '{{.Names}}' | grep -v '^tifs-s' | sort | while read -r c; do
    p=$(docker inspect -f '{{.State.Pid}}' "$c")
    r=$(nsenter -t "$p" -n python3 $H list 2>/dev/null | tr '\n' ';')
    w=$(nsenter -t "$p" -n iw dev 2>/dev/null | grep -E 'phy#|Interface|ssid' | tr -s ' \t\n' ' ')
    [ -n "$r$w" ] && echo "$c radios=[$r] iw=[$w]"
  done
} > "$OUT" 2>&1
echo "snapshot -> $OUT ($(wc -l < "$OUT") lines)"
