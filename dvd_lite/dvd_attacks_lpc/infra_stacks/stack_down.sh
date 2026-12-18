#!/bin/bash
# Tear down extra stack K: its containers and network (volumes are kept and listed), its three hwsim radios (they fall
# back to the host netns when the containers go), its control-plane rules. Snapshot diff of everything else.
#   stack_down.sh K          (root)
set -uo pipefail
K=${1:?stack number}
[[ "$K" =~ ^[12]$ ]] || { echo "K must be 1 or 2"; exit 1; }
HERE=$(cd "$(dirname "$0")" && pwd)
DVD=/home/user/tifs/MTD_full_testbed/Damn-Vulnerable-Drone
export TIFS_ROOT=/home/user/tifs HOME=/home/user
P=tifs-s$K; NET3=10.$((13 + K)).0; S=/home/user/tifs/stacks/s$K
bash "$HERE/snapshot.sh" "$S/before_down.txt"
docker compose -p "$P" -f "$DVD/docker-compose-lite.yaml" -f /home/user/tifs/infra/dvd-override.e2e.yaml \
  -f "$S/override.yaml" down --remove-orphans
for i in $(seq 1 10); do python3 "$HERE/hwsim_radio.py" list | grep -q " $P-" && break; sleep 1; done
python3 "$HERE/hwsim_radio.py" del $P-cc $P-gcs $P-att
ATT=$NET3.240 GW=$NET3.1 SIM=$NET3.5 bash /home/user/tifs/infra/isolate_control_plane.sh --undo
echo "volumes kept: $(docker volume ls -q | grep "^${P}_" | tr '\n' ' ')"
bash "$HERE/snapshot.sh" "$S/after_down.txt"
diff "$S/before_down.txt" "$S/after_down.txt" > "$S/diff_down.txt" && echo "others unchanged" || { echo "OTHERS CHANGED:"; cat "$S/diff_down.txt"; }
