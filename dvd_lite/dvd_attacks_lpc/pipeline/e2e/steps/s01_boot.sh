#!/bin/bash
# Boot the DVD-lite Wi-Fi testbed from scratch (as infra/start_testbed.sh, with the e2e override):
# start.sh stops and recreates the lite stack + attacker, brings up the WPA2 Wi-Fi (mac80211_hwsim), then the two
# spare hwsim cards move into the attacker, the SIM runs stage 1, and the attacker is cut off the control plane.
# Kernel modules / .wslconfig are not touched; other containers (artex) are not touched.
source "$(dirname "$0")/../env.sh"
set -uo pipefail
source /home/user/tifs/env.sh 2>/dev/null || true
export TIFS_ROOT=/home/user/tifs
LOG=$RUN/logs/start.log
cd /home/user/tifs/MTD_full_testbed/Damn-Vulnerable-Drone
echo "[boot] start.sh --mode lite --wifi wpa2 (log: $LOG)"
DVD_EXTRA_COMPOSE=/home/user/tifs/infra/dvd-override.e2e.yaml setsid nohup ./start.sh --mode lite --wifi wpa2 > "$LOG" 2>&1 < /dev/null &
ok=0
for i in $(seq 1 90); do
  sleep 5
  n=$(docker ps --format '{{.Names}}' | grep -cE 'lite$|^attacker$')
  if [ "$n" -ge 5 ] && grep -qiE 'associated|CTRL-EVENT-CONNECTED|wifi.*ready|logs -f|Lab Environment is running' "$LOG"; then ok=1; break; fi
  [ $((i % 6)) -eq 0 ] && echo "[boot] $((i*5)) s: $n containers up"
done
tail -15 "$LOG"
[ $ok = 1 ] || { echo "[boot] testbed did not come up in 450 s"; exit 1; }
docker ps --format '{{.Names}}\t{{.Status}}\t{{.Image}}' | grep -E 'lite|attacker'
echo "[boot] move spare hwsim cards into the attacker"
bash /home/user/tifs/infra/attach_wifi_to_attacker.sh
echo "[boot] SIM stage1"
curl -s -m 120 -X POST http://localhost:8000/stage1; echo
echo "[boot] control-plane isolation"
bash /home/user/tifs/infra/isolate_control_plane.sh
iptables -S | grep tifs-ctrlplane
