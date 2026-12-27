# Leftover-MTD guard for the closed-loop stack runners (sourced; added 27 Dec 2026).
# Root cause it guards against (stack 4, 27 Dec 20:26-20:50; stacks 1 and 2 on 18 Dec): a run killed after it
# applied MTD never reaches MultiMTD.revert_all(); its TM_MAV_PORT_HOP / TM_WEB_PORT_HOP reject rules stay in the
# CC network namespace, so the next run's prepare() heartbeat and wifi_attacker.join() fail before the run's own
# revert_all() (which comes after them), and every later run on that stack fails the same way.
#   mtd_guard K TAG   before a run: count TM_* rules in stack K's CC netns; if any, log them and flush the TM_*
#                     chains (the iptables part of revert_all(); chains and their jumps stay, empty), plus the keyed
#                     shuffle route and a stray decoy process.  Wi-Fi PSK / channel are not touched.
mtd_guard() {
  local K=$1 tag=$2 cc pid n t ch
  if [ "$K" = 0 ]; then cc=companion-computer-lite; else cc=tifs-s$K-companion-computer-lite; fi
  pid=$(docker inspect -f '{{.State.Pid}}' $cc 2>/dev/null) || { echo "$(date +%T) [$tag] mtd_guard: no container $cc"; return 1; }
  n=$(nsenter -t $pid -n iptables-save 2>/dev/null | grep -c '^-A TM_')
  if [ "$n" -gt 0 ]; then
    echo "$(date +%T) [$tag] mtd_guard: $n leftover TM_* rules in $cc, flushed:"
    nsenter -t $pid -n iptables-save | grep '^-A TM_' | sed 's/^/    /'
    for t in filter nat; do
      for ch in $(nsenter -t $pid -n iptables -t $t -S | awk '$1=="-N" && $2 ~ /^TM_/ {print $2}'); do
        nsenter -t $pid -n iptables -t $t -F $ch
      done
    done
    nsenter -t $pid -n ip route del 192.168.13.14/32 dev wlan1 2>/dev/null
    docker exec $cc pkill -f mavlink_decoy.py 2>/dev/null
  fi
  return 0
}
