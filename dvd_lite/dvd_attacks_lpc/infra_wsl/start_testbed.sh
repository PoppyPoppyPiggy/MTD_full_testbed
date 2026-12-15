#!/usr/bin/env bash
# Bring the DVD-lite Wi-Fi testbed up after a WSL restart (run as root).
# start.sh ends in `compose logs -f`, so it is detached; no timeout wrapper
# (an earlier `timeout 3600` stopped the containers after an hour).
set -uo pipefail
source /home/user/tifs/env.sh 2>/dev/null || true
LOG=/home/user/tifs/logs/dvd/start.log
cd /home/user/tifs/MTD_full_testbed/Damn-Vulnerable-Drone
DVD_EXTRA_COMPOSE=/home/user/tifs/infra/dvd-override.wsl.yaml setsid nohup ./start.sh --mode lite --wifi wpa2 > "$LOG" 2>&1 < /dev/null &
for i in $(seq 1 60); do
  sleep 5
  n=$(docker ps --format '{{.Names}}' | grep -cE 'lite$|^attacker$')
  [ "$n" -ge 5 ] && grep -qiE 'associated|CTRL-EVENT-CONNECTED|wifi.*ready|logs -f' "$LOG" && break
done
docker ps --format '{{.Names}}\t{{.Status}}' | grep -E 'lite|attacker'
bash /home/user/tifs/infra/attach_wifi_to_attacker.sh > /home/user/tifs/logs/attacker/attach_wifi.log 2>&1 && echo "wifi attached to attacker" || echo "attach_wifi failed (see logs/attacker/attach_wifi.log)"
curl -s -m 120 -X POST http://localhost:8000/stage1 > /dev/null && echo "stage1 triggered"
[ -x /home/user/tifs/infra/isolate_control_plane.sh ] && bash /home/user/tifs/infra/isolate_control_plane.sh
