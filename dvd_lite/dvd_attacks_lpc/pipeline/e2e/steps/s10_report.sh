#!/bin/bash
# Analysis of the closed-loop runs and the end-to-end report (static HTML, no server).
source "$(dirname "$0")/../env.sh"
set -uo pipefail
chown -R user:user $RUN
as() { runuser -u user -- env HOME=/home/user TIFS_DATA=$D TIFS_RESULTS=$R "$@"; }
as nice -n 10 $VPY tools/ppo_grid_stats.py $R/ppo $R/ppo_grid_stats > /dev/null || echo "ppo_grid_stats failed"
as nice -n 10 $VPY tools/closed_loop_stats.py --out $R/closed_loop_stats.json || echo "closed_loop_stats failed"
as nice -n 10 $GPY tools/e2e_report.py --run $RUN
