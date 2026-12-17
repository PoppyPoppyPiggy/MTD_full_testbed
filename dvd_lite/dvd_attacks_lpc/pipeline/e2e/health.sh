#!/bin/bash
# Testbed health after boot: each check prints PASS/FAIL and is written to $RUN/results/health.json.
# Exit 1 if any required check fails.
OUT=${1:-/dev/stdout}
unset R; declare -A CHK
chk() { local name=$1; shift; if eval "$@" >/dev/null 2>&1; then CHK[$name]=PASS; else CHK[$name]=FAIL; fi; echo "${CHK[$name]}  $name   ($*)"; }
for c in flight-controller-lite companion-computer-lite ground-control-station-lite simulator-lite attacker; do
  chk "container_$c" "[ \"\$(docker inspect -f '{{.State.Running}}' $c)\" = true ]"
done
chk sim_api        "curl -s -m 5 -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/ | grep -qE '^[23]'"
chk cc_web         "docker exec attacker sh -c 'timeout 5 bash -c \"</dev/tcp/10.13.0.3/3000\"'"
chk cc_mavlink     "docker exec attacker sh -c 'timeout 5 bash -c \"</dev/tcp/10.13.0.3/5760\"'"
chk attacker_wifi  "docker exec attacker iw dev | grep -q Interface"
chk attacker_tools "docker exec attacker sh -c 'command -v aircrack-ng && python3 -c \"import scapy\"'"
chk ctrlplane_isolated "iptables -S | grep -q tifs-ctrlplane && ! docker exec attacker sh -c 'timeout 4 bash -c \"</dev/tcp/10.13.0.5/8000\"'"
chk gcs_heartbeat  "cd /home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc && /home/user/tifs/.venv/bin/python -c 'from tifs.testbed import prepare; import json; p = prepare(\"ground\"); print(json.dumps(p)); assert p.get(\"hb\")'"
python3 - "$OUT" <<EOF
import json, sys, time
r = {$(for k in "${!CHK[@]}"; do printf '"%s": "%s", ' "$k" "${CHK[$k]}"; done)}
json.dump({"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "checks": r, "all_pass": all(v == "PASS" for v in r.values())},
          open(sys.argv[1], "w") if sys.argv[1] != "/dev/stdout" else sys.stdout, indent=1)
EOF
for v in "${CHK[@]}"; do [ "$v" = PASS ] || exit 1; done
exit 0
