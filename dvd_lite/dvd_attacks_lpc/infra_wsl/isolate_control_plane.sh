#!/usr/bin/env bash
# Keep the attacker container away from the testbed control plane (simulator mgmt API),
# while leaving the attack-scenario targets reachable (CC web UI 10.13.0.3:3000, MAVLink, RTSP).
#   isolate_control_plane.sh          apply (idempotent)
#   isolate_control_plane.sh --undo   remove the rules
# Run as root. Docker rebuilds its chains on restart, so re-run after `docker restart`/WSL reboot.
set -euo pipefail
ATT=${ATT:-10.13.0.240}      # attacker container
GW=${GW:-10.13.0.1}          # bridge gateway = host (docker-published ports)
SIM=${SIM:-10.13.0.5}        # simulator container (mgmt API :8000)
GW_PORTS=${GW_PORTS:-3000,8000}
SIM_PORTS=${SIM_PORTS:-8000}
TAG="tifs-ctrlplane"

RULES=(
  # to the host itself (docker-proxy on the gateway address)
  "INPUT -s $ATT -d $GW -p tcp -m multiport --dports $GW_PORTS -m comment --comment $TAG -j DROP"
  # simulator container directly, bridged traffic (needs br_netfilter) ...
  "DOCKER-USER -s $ATT -d $SIM -p tcp -m multiport --dports $SIM_PORTS -m comment --comment $TAG -j DROP"
  # ... and the same match in FORWARD ahead of docker's ICC accept, in case DOCKER-USER is bypassed
  "FORWARD -s $ATT -d $SIM -p tcp -m multiport --dports $SIM_PORTS -m comment --comment $TAG -j DROP"
)
# host-published ports after docker DNAT (original destination = gateway); --ctorigdstport takes one port
for p in ${GW_PORTS//,/ }; do
  RULES+=("DOCKER-USER -s $ATT -p tcp -m conntrack --ctorigdst $GW --ctorigdstport $p -m comment --comment $TAG -j DROP")
done

if [ "${1:-}" = "--undo" ]; then
  for r in "${RULES[@]}"; do
    # shellcheck disable=SC2086
    while iptables -C $r 2>/dev/null; do iptables -D $r; done
  done
  echo "control-plane isolation removed"
  exit 0
fi

modprobe br_netfilter 2>/dev/null || true
sysctl -qw net.bridge.bridge-nf-call-iptables=1 || true
for r in "${RULES[@]}"; do
  # shellcheck disable=SC2086
  iptables -C $r 2>/dev/null || iptables -I $r
done
echo "control-plane isolation applied: $ATT -X-> $GW:{$GW_PORTS}, $SIM:{$SIM_PORTS}"
