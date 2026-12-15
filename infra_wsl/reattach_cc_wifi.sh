#!/bin/bash
# Re-attach the companion computer's hwsim radio after the CC container was restarted (its netns is recreated
# and the wireless phy falls back to the host).  Same steps as Damn-Vulnerable-Drone/start.sh (AP part).
# Idempotent: does nothing if wlan1 is already inside the CC.
set -u
CC=companion-computer-lite
GCS=ground-control-station-lite
if docker exec $CC test -e /sys/class/net/wlan1; then echo "CC wlan1 present"; exit 0; fi
PHY=$(iw dev | awk '/phy#/{phy=$0} /Interface wlan1/{print phy; exit}' | awk -F'#' '{print "phy"$2}')
[ -n "$PHY" ] || { echo "wlan1 not on host either"; exit 1; }
PID=$(docker inspect -f '{{.State.Pid}}' $CC)
iw phy "$PHY" set netns "$PID"
docker exec $CC sh -c '
  ip a a 192.168.13.1/24 dev wlan1 2>/dev/null; ip link set wlan1 up;
  pkill -x hostapd; pkill -x dhcpd; pkill -x dnsmasq;
  : > /var/lib/dhcp/dhcpd.leases; chmod 644 /var/lib/dhcp/dhcpd.leases;
  nohup hostapd /etc/hostapd.conf > /var/log/hostapd.log 2>&1 &
  sleep 5; rm -f /var/run/dhcpd.pid; (dhcpd -d > /var/log/dhcpd.log 2>&1 &)'
docker exec $GCS sh -c 'wpa_cli -i wlan2 reassociate >/dev/null; ip addr replace 192.168.13.14/24 dev wlan2; ip route replace 192.168.13.0/24 dev wlan2'
for i in $(seq 1 20); do
  docker exec $GCS wpa_cli -i wlan2 status | grep -q wpa_state=COMPLETED && { echo "GCS associated after ${i}s"; exit 0; }
  sleep 1
done
echo "GCS not associated"; exit 1
