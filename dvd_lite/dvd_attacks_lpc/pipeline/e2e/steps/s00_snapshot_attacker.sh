#!/bin/bash
# Keep the attacker's installed tools (iw, aircrack-ng, scapy ...) across the reboot without downloading them again:
# start.sh recreates every container (compose down -v), so the running attacker is committed to a local image and
# the e2e compose override starts the attacker from it.  The original override file is not changed.
source "$(dirname "$0")/../env.sh"
set -euo pipefail
IMG=tifs/attacker-tools:e2e
if ! docker image inspect $IMG >/dev/null 2>&1; then
  docker exec attacker sh -c 'command -v iw && command -v aircrack-ng && python3 -c "import scapy; print(scapy.__version__)"'
  docker commit -m "tifs e2e: attacker with tools" attacker $IMG
fi
docker image inspect $IMG -f 'image {{.Id}} created {{.Created}}'
sed "s#image: kalilinux/kali-rolling#image: $IMG#" /home/user/tifs/infra/dvd-override.wsl.yaml > /home/user/tifs/infra/dvd-override.e2e.yaml
grep -n "image:" /home/user/tifs/infra/dvd-override.e2e.yaml
