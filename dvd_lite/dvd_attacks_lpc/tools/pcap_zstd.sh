#!/bin/bash
# Lossless zstd compression of the pcaps of FINISHED closed-loop runs (data size management, OVERNIGHT_LOG 20 Dec).
# Per file: sha256 of the original -> zstd -> the decompressed stream must hash to the same sha256 -> only then is
# the original removed.  Manifests (append-only, one line per file):
#   $OUT/originals.sha256    sha256 of every original pcap   (check: tools/pcap_zstd.sh --verify)
#   $OUT/compressed.sha256   sha256 of every .pcap.zst       (check: sha256sum -c)
# Readers open X.pcap or X.pcap.zst transparently (tifs/pcapio.py).
#   pcap_zstd.sh ROOT_DIR...      compress every *.pcap below the given run roots
#   pcap_zstd.sh --verify         re-hash every .zst's decompressed stream against originals.sha256
set -uo pipefail
OUT=${PCAP_ZSTD_OUT:-/home/user/tifs/e2e/e2e_20261217/results/pcap_zstd}
mkdir -p "$OUT"
if [ "${1:-}" = --verify ]; then
  bad=0; n=0
  while read -r h p; do
    n=$((n + 1))
    z="$p.zst"; [ -f "$z" ] || { [ -f "$p" ] && continue; echo "MISSING $p"; bad=$((bad + 1)); continue; }
    [ "$(zstd -dcq "$z" | sha256sum | cut -d' ' -f1)" = "$h" ] || { echo "BAD $z"; bad=$((bad + 1)); }
  done < "$OUT/originals.sha256"
  echo "verified $n originals, $bad bad"; [ $bad = 0 ]; exit
fi
one() {
  p=$1
  [ -s "$p" ] || exit 0
  # never touch a capture that is still being written
  [ -n "$(find "$p" -mmin -10)" ] && { echo "SKIP recent $p"; exit 0; }
  pgrep -f -- "-w $p" > /dev/null && { echo "SKIP open $p"; exit 0; }
  h=$(sha256sum "$p" | cut -d' ' -f1)
  zstd -q -T1 -10 -f "$p" -o "$p.zst" || { rm -f "$p.zst"; echo "FAIL zstd $p"; exit 0; }
  hz=$(zstd -dcq "$p.zst" | sha256sum | cut -d' ' -f1)
  [ "$h" = "$hz" ] || { rm -f "$p.zst"; echo "FAIL verify $p"; exit 0; }
  touch -r "$p" "$p.zst"; chown --reference="$p" "$p.zst" 2>/dev/null
  (flock 9; echo "$h  $p" >> "$OUT/originals.sha256"
   echo "$(sha256sum "$p.zst" | cut -d' ' -f1)  $p.zst" >> "$OUT/compressed.sha256") 9>"$OUT/.lock"
  echo "$(stat -c %s "$p") $(stat -c %s "$p.zst") $p" >> "$OUT/sizes.txt"
  rm -f "$p"
}
export -f one; export OUT
find "$@" -name '*.pcap' -type f -print0 | xargs -0 -n 1 -P "${PCAP_ZSTD_JOBS:-4}" bash -c 'one "$0"'
awk '{a+=$1; b+=$2} END{printf "files %d  original %.2f GB  compressed %.2f GB\n", NR, a/1e9, b/1e9}' "$OUT/sizes.txt"
