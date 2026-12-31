#!/bin/bash
# Baseline network probe: does the C2 TIMESYNC probe disturb the link? 3 runs with the probe off, 3 on (SC2).
source "$(dirname "$0")/../env.sh"
set -euo pipefail
cd $L/cti
REPS="0 1 2"; [ "$SMOKE" = 1 ] && REPS="0"
for r in $REPS; do for pr in off on; do
  $VPY collect_flows.py --out $D/cti_probecheck_$pr --flows SC2_mode_hijack --reps 1 --rep-start $r --probe $pr --seed 7 --retries 1
done; done
$VPY $L/tools/net_metrics.py runs $D/cti_probecheck_on,$D/cti_probecheck_off --jobs 2
$VPY $L/tools/net_metrics.py probecheck --on $D/cti_probecheck_on --off $D/cti_probecheck_off --out $R/net_probecheck.json
head -40 $R/net_probecheck.json
