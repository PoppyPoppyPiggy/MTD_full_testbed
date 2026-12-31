#!/bin/bash
# Bring up extra DVD-lite stack K (1 or 2) next to the original one, for parallel closed-loop blocks (EVAL_CRITERIA
# 12.4). Same images, same compose file (read from the main checkout, never written), plus:
#   compose project tifs-sK, containers tifs-sK-<name>, bridge network tifs-sK-simulator on 10.(13+K).0.0/24
#   (bridge br-tifs-sK), no published host ports; a patched COPY of the simulator mgmt that addresses its own
#   containers; three new hwsim radios tifs-sK-{cc,gcs,att} made over netlink (no module reload) and moved into
#   the CC / GCS / attacker as wlan1 / wlan2 / wlan3; AP SSID Drone_Wifi_sK on its own channel; the attacker kept
#   off the stack's control plane like the original (infra/isolate_control_plane.sh with this stack's addresses).
# Before and after: snapshot.sh of everything that is not ours; the diff is printed and kept in $S/.
#   stack_up.sh K          (root)
set -euo pipefail
K=${1:?stack number}
[[ "$K" =~ ^[1-4]$ ]] || { echo "K must be 1..4"; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
DVD=/home/user/tifs/MTD_full_testbed/Damn-Vulnerable-Drone
export TIFS_ROOT=/home/user/tifs HOME=/home/user
P=tifs-s$K; NET3=10.$((13 + K)).0; CH=$(case $K in 1) echo 1;; 2) echo 11;; 3) echo 3;; 4) echo 9;; esac); SSID=Drone_Wifi_s$K   # hwsim: a radio hears only its own channel
S=/home/user/tifs/stacks/s$K
mkdir -p "$S" /home/user/tifs/logs/attacker_s$K
bash "$HERE/snapshot.sh" "$S/before_up.txt"

# ---- simulator mgmt copy, addressing this stack's containers and CC
rm -rf "$S/mgmt"; cp -a "$DVD/simulator/mgmt" "$S/mgmt"
python3 - "$S/mgmt" "$NET3" <<'EOF'
import sys, pathlib
m, net3 = pathlib.Path(sys.argv[1]), sys.argv[2]
u = m / "routes/utils.py"; s = u.read_text()
a = 'full_name = f"{name}-lite" if LITE else name'
assert s.count(a) == 1
u.write_text(s.replace(a, 'full_name = os.environ.get("STACK_PREFIX", "") + (f"{name}-lite" if LITE else name)'))
b = m / "routes/bridge.py"; s = b.read_text()
assert s.count("10.13.0.3") == 1
b.write_text(s.replace("10.13.0.3", f"{net3}.3"))
print("mgmt patched")
EOF
sed -e "s/^ssid=.*/ssid=$SSID/" -e "s/^channel=.*/channel=$CH/" "$DVD/companion-computer/conf/hostapd_wpa2.conf" > "$S/hostapd.conf"
sed -e "s/ssid=\"Drone_Wifi\"/ssid=\"$SSID\"/" "$DVD/ground-control-station/conf/wpa_supplicant_wpa2.conf" > "$S/wpa_supplicant.conf"

# ---- compose override
cat > "$S/override.yaml" <<EOF
services:
  flight-controller-lite:
    container_name: $P-flight-controller-lite
    networks: {simulator: {ipv4_address: $NET3.2}}
  companion-computer-lite:
    container_name: $P-companion-computer-lite
    ports: !reset []
    networks: {simulator: {ipv4_address: $NET3.3}}
  ground-control-station-lite:
    container_name: $P-ground-control-station-lite
    networks: {simulator: {ipv4_address: $NET3.4}}
  simulator-lite:
    container_name: $P-simulator-lite
    ports: !reset []
    environment: [LITE=true, STACK_PREFIX=$P-]
    volumes: !override
      - $S/mgmt:/app/simulator/mgmt
      - /var/run/docker.sock:/var/run/docker.sock
    networks: {simulator: {ipv4_address: $NET3.5}}
  attacker:
    container_name: $P-attacker
    hostname: $P-attacker
    volumes: !override
      - /home/user/tifs/MTD_full_testbed/dvd_lite/dvd_attacks_lpc:/opt/lpc:ro
      - /home/user/tifs/logs/attacker_s$K:/opt/out
    networks: {simulator: {ipv4_address: $NET3.240}}
networks:
  simulator:
    name: $P-simulator
    driver_opts: {com.docker.network.bridge.name: br-$P}
    ipam: !override {config: [{subnet: "$NET3.0/24"}]}
EOF
DC=(docker compose -p "$P" -f "$DVD/docker-compose-lite.yaml" -f /home/user/tifs/infra/dvd-override.e2e.yaml -f "$S/override.yaml")
"${DC[@]}" config > "$S/compose.resolved.yaml"
grep -qE 'published|host_ip' "$S/compose.resolved.yaml" && { echo "refusing: a host port is published"; exit 1; }
grep -q "container_name: attacker$\|container_name: companion-computer-lite$" "$S/compose.resolved.yaml" && { echo "refusing: original container name"; exit 1; }
"${DC[@]}" up -d --no-build --pull never
for i in $(seq 1 60); do
  n=$(docker ps --filter "name=^$P-" --format '{{.Names}}' | wc -l)
  [ "$n" -ge 5 ] && docker exec $P-companion-computer-lite test -s /instance/telemetry.db 2>/dev/null && break
  sleep 2
done
docker ps --filter "name=^$P-" --format '{{.Names}} {{.Status}}'

# ---- radios: create, move into the containers, name them like the original stack
python3 "$HERE/hwsim_radio.py" new $P-cc $P-gcs $P-att
for pair in cc:companion-computer-lite:wlan1 gcs:ground-control-station-lite:wlan2 att:attacker:wlan3; do
  IFS=: read -r r c w <<< "$pair"
  phy=$P-$r; ifc=$(ls /sys/class/ieee80211/$phy/device/net/ | head -1)
  pid=$(docker inspect -f '{{.State.Pid}}' $P-$c)
  iw phy "$phy" set netns "$pid"
  nsenter -t "$pid" -n ip link set "$ifc" name "$w"
  echo "radio $phy ($ifc) -> $P-$c as $w"
done

# ---- AP on the CC, client on the GCS (start.sh --wifi wpa2 steps)
docker cp "$S/hostapd.conf" $P-companion-computer-lite:/etc/hostapd.conf
docker cp "$S/wpa_supplicant.conf" $P-ground-control-station-lite:/etc/wpa_supplicant/wpa_supplicant.conf
docker exec $P-companion-computer-lite sh -c '
  ip a a 192.168.13.1/24 dev wlan1 2>/dev/null; ip link set wlan1 up;
  : > /var/lib/dhcp/dhcpd.leases; chmod 644 /var/lib/dhcp/dhcpd.leases;
  nohup hostapd /etc/hostapd.conf > /var/log/hostapd.log 2>&1 &
  sleep 5; rm -f /var/run/dhcpd.pid; (dhcpd -d > /var/log/dhcpd.log 2>&1 &)'
docker exec $P-ground-control-station-lite sh -c '
  pkill -x wpa_supplicant 2>/dev/null; wpa_supplicant -B -i wlan2 -c /etc/wpa_supplicant/wpa_supplicant.conf -D nl80211;
  ip addr replace 192.168.13.14/24 dev wlan2; ip route replace 192.168.13.0/24 dev wlan2'
bash "$HERE/reattach_wifi.sh" "$K"

# ---- CC telemetry destinations = the original stack's rows, addresses mapped to this stack
docker exec -i $P-companion-computer-lite python3 - "$NET3" <<'EOF'
import sqlite3, sys
net3 = sys.argv[1]
c = sqlite3.connect("/instance/telemetry.db")
c.execute("delete from udp_destination")
for i, (ip, port) in enumerate([("127.0.0.1", 14560), ("127.0.0.1", 14540), ("192.168.13.14", 14550),
                                (f"{net3}.6", 14550), ("172.17.0.1", 14550)], 1):
    c.execute("insert into udp_destination values (?,?,?)", (i, ip, port))
c.commit(); print(c.execute("select * from udp_destination").fetchall())
EOF

# ---- attacker off this stack's control plane (same rules as the original stack)
ATT=$NET3.240 GW=$NET3.1 SIM=$NET3.5 bash /home/user/tifs/infra/isolate_control_plane.sh
curl -s -m 180 -X POST http://$NET3.5:8000/stage1 > /dev/null && echo "stage1 triggered"

bash "$HERE/snapshot.sh" "$S/after_up.txt"
diff "$S/before_up.txt" "$S/after_up.txt" > "$S/diff_up.txt" && echo "others unchanged" || { echo "OTHERS CHANGED:"; cat "$S/diff_up.txt"; }
