#!/bin/bash
# stack 0 queue, 2026-12-23: §13 (resume) -> §17 -> §16, strictly one after the other  (root)
export RUN=${RUN:-/home/user/tifs/e2e/e2e_20261217}
D=$(dirname "$0")
L=$RUN/logs
bash -x "$D/s13_flight_cell.sh" >> $L/s13_flight_cell.log 2>&1
bash -x "$D/s17_effect_remeasure.sh" >> $L/s17_effect_remeasure.log 2>&1
bash -x "$D/s16_recon_variants.sh" >> $L/s16_recon_variants.log 2>&1
echo "$(date +%T) queue done" >> $L/s16_recon_variants.log
