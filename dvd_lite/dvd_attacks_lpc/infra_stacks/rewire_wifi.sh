#!/bin/bash
# Re-create a stack's Wi-Fi after the hwsim module was reloaded by someone else (all radios gone, containers up).
# Same steps as stack_up.sh's radio/AP/client part, without touching the containers: three radios tifs-sK-{cc,gcs,att}
# over netlink (no module reload; stack 0 included, as tifs-s0-*), moved into CC / GCS / attacker as wlan1/2/3; the
# AP and the GCS client restarted with the configs already inside the containers.
#   rewire_wifi.sh K        (root; refuses while another process is using hwsim through a module reload script)
set -u
K=$1
HERE=$(cd "$(dirname "$0")" && pwd)
if [ "$K" = 0 ]; then P=""; else P="tifs-s$K-"; fi
R=tifs-s$K
if pgrep -f 'v1_hwsim.sh|wmediumd' > /dev/null; then echo "another hwsim user is running; not touching hwsim"; exit 2; fi
source "$HERE/hwsim_lock.sh"
hwsim_lock_shared rewire-s$K
CC=${P}companion-computer-lite; GCS=${P}ground-control-station-lite; ATT=${P}attacker
if docker exec $CC test -e /sys/class/net/wlan1; then echo "stack $K: CC wlan1 present, nothing to do"; exit 0; fi
python3 "$HERE/hwsim_radio.py" new $R-cc $R-gcs $R-att || exit 1
for pair in cc:$CC:wlan1 gcs:$GCS:wlan2 att:$ATT:wlan3; do
  IFS=: read -r r c w <<< "$pair"
  phy=$R-$r; ifc=$(ls /sys/class/ieee80211/$phy/device/net/ | head -1)
  pid=$(docker inspect -f '{{.State.Pid}}' $c)
  iw phy "$phy" set netns "$pid"
  nsenter -t "$pid" -n ip link set "$ifc" name "$w"
  echo "radio $phy ($ifc) -> $c as $w"
done
docker exec $CC sh -c '
  ip a a 192.168.13.1/24 dev wlan1 2>/dev/null; ip link set wlan1 up;
  pkill -x hostapd; pkill -x dhcpd; sleep 1;
  : > /var/lib/dhcp/dhcpd.leases; chmod 644 /var/lib/dhcp/dhcpd.leases;
  nohup hostapd /etc/hostapd.conf > /var/log/hostapd.log 2>&1 &
  sleep 5; rm -f /var/run/dhcpd.pid; (dhcpd -d > /var/log/dhcpd.log 2>&1 &)'
docker exec $GCS sh -c '
  pkill -x wpa_supplicant 2>/dev/null; sleep 1; wpa_supplicant -B -i wlan2 -c /etc/wpa_supplicant/wpa_supplicant.conf -D nl80211;
  ip addr replace 192.168.13.14/24 dev wlan2; ip route replace 192.168.13.0/24 dev wlan2'
for i in $(seq 1 30); do
  docker exec $GCS wpa_cli -i wlan2 status 2>/dev/null | grep -q wpa_state=COMPLETED && { echo "stack $K: GCS associated after ${i}s"; exit 0; }
  sleep 1
done
echo "stack $K: GCS not associated"; exit 1
