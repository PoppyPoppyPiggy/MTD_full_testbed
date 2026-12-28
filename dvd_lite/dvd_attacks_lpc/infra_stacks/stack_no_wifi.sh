#!/bin/bash
# DVD-lite stack K on a host without mac80211_hwsim (a cloud container): the published DVD images, unchanged, with the
# same names and addresses as stack_up.sh K, so the harness runs with TIFS_STACK=K.
# Differences from the WSL testbed, to be stated with every number measured here:
#   - the C2 link CC wlan1 <-> GCS wlan2 is a veth pair: no radio, no association, no Wi-Fi attacker, no PSK or channel
#   - the attacker container is the CC image (nmap, Python, pymavlink) running nothing
#   - the image tag is `latest`; the digests are written to $S/images.txt
#   stack_no_wifi.sh up|down K DVD_DIR          (root, docker)
set -euo pipefail
ACT=${1:?up or down}; K=${2:?stack number}; DVD=${3:?Damn-Vulnerable-Drone checkout}
[[ "$K" =~ ^[1-9]$ ]] || { echo "K must be 1..9"; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(dirname "$HERE")
P=tifs-s$K; NET3=10.$((13 + K)).0; S=/home/user/tifs/stacks/s$K
CC=$P-companion-computer-lite; GCS=$P-ground-control-station-lite; IMG=n1ckaleks/damn-vulnerable-drone
DC=(docker compose -p "$P" -f "$DVD/docker-compose-lite.yaml" -f "$S/override.yaml")
if [ "$ACT" = down ]; then "${DC[@]}" down -v --remove-orphans; exit 0; fi

mkdir -p "$S" /home/user/tifs/runs; touch /home/user/tifs/harness_v3.enabled
rm -rf "$S/mgmt"; cp -a "$DVD/simulator/mgmt" "$S/mgmt"
python3 - "$S/mgmt" "$NET3" <<'PY'
import sys, pathlib
m, net3 = pathlib.Path(sys.argv[1]), sys.argv[2]
u = m / "routes/utils.py"; s = u.read_text()
a = 'full_name = f"{name}-lite" if LITE else name'
assert s.count(a) == 1
u.write_text(s.replace(a, 'full_name = os.environ.get("STACK_PREFIX", "") + (f"{name}-lite" if LITE else name)'))
b = m / "routes/bridge.py"; s = b.read_text()
assert s.count("10.13.0.3") == 1
b.write_text(s.replace("10.13.0.3", f"{net3}.3"))
PY
cat > "$S/override.yaml" <<YAML
services:
  flight-controller-lite: {container_name: $P-flight-controller-lite, networks: {simulator: {ipv4_address: $NET3.2}}}
  companion-computer-lite: {container_name: $CC, ports: !reset [], networks: {simulator: {ipv4_address: $NET3.3}}}
  ground-control-station-lite:
    container_name: $GCS
    environment: !override [LITE=true, HEADLESS=1]
    volumes: !reset []
    devices: !reset []
    networks: {simulator: {ipv4_address: $NET3.4}}
  simulator-lite:
    container_name: $P-simulator-lite
    ports: !reset []
    environment: [LITE=true, STACK_PREFIX=$P-]
    volumes: !override ["$S/mgmt:/app/simulator/mgmt", /var/run/docker.sock:/var/run/docker.sock]
    networks: {simulator: {ipv4_address: $NET3.5}}
  attacker:
    image: $IMG-companion-computer-lite:latest
    container_name: $P-attacker
    hostname: $P-attacker
    entrypoint: [sleep, infinity]
    environment: ["ATT_ROUTER=tcp:$NET3.3:5760", "ATT_WEB=http://$NET3.3:3000/login", ATT_RECON_NET=$NET3.0/24,
                  ATT_RECON_HOSTS=$NET3.2-5, ATT_SCAN_HOST=$NET3.3, ATT_SCAN_CC=$NET3.3]
    cap_add: [NET_RAW, NET_ADMIN]
    networks: {simulator: {ipv4_address: $NET3.240}}
networks:
  simulator:
    name: $P-simulator
    internal: true                     # nothing the attacker does can leave the stack
    driver_opts: {com.docker.network.bridge.name: br-$P}
    ipam: !override {config: [{subnet: "$NET3.0/24"}]}
YAML
"${DC[@]}" up -d --no-build --pull never
docker image inspect -f '{{index .RepoDigests 0}}' $IMG-{flight-controller,companion-computer,ground-control-station,simulator}-lite:latest > "$S/images.txt"
git -C "$DVD" rev-parse HEAD >> "$S/images.txt"

cpid=$(docker inspect -f '{{.State.Pid}}' $CC); gpid=$(docker inspect -f '{{.State.Pid}}' $GCS)
ip link add "w1s$K" type veth peer name "w2s$K"
ip link set "w1s$K" netns "$cpid" name wlan1; ip link set "w2s$K" netns "$gpid" name wlan2
nsenter -t "$cpid" -n sh -c 'ip addr add 192.168.13.1/24 dev wlan1; ip link set wlan1 up'
nsenter -t "$gpid" -n sh -c 'ip addr add 192.168.13.14/24 dev wlan2; ip link set wlan2 up'
if [ ! -e /proc/net/if_inet6 ]; then            # no IPv6 in this kernel: see ipv4_only.c
  gcc -shared -fPIC -O2 -o "$S/ipv4_only.so" "$HERE/ipv4_only.c" -ldl
  docker cp "$S/ipv4_only.so" $CC:/usr/lib/ipv4_only.so
  docker exec -i $CC sh -c 'mv /usr/bin/mavlink-routerd /usr/bin/mavlink-routerd.real && cat > /usr/bin/mavlink-routerd && chmod +x /usr/bin/mavlink-routerd' <<'SH'
#!/bin/bash
LD_PRELOAD=/usr/lib/ipv4_only.so exec -a mavlink-routerd /usr/bin/mavlink-routerd.real "$@"
SH
fi
docker cp "$ROOT/cti/attack_lib.py" $P-attacker:/tmp/attack_lib.py

# CC telemetry destinations as in stack_up.sh: the GCS on the C2 link
for _ in $(seq 60); do docker exec $CC test -s /instance/telemetry.db 2>/dev/null && break; sleep 1; done
docker exec -i $CC python3 - <<'PY'
import sqlite3
c = sqlite3.connect("/instance/telemetry.db")
c.execute("delete from udp_destination")
c.executemany("insert into udp_destination values (?,?,?)",
              [(1, "127.0.0.1", 14560), (2, "127.0.0.1", 14540), (3, "192.168.13.14", 14550)])
c.commit()
PY
echo "stack $K up"
