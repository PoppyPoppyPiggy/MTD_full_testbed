#!/bin/bash
# End-to-end rerun from testbed boot to report, every step recorded (pipeline/e2e/lib.sh).  Trimmed plan,
# EVAL_CRITERIA §11 (registered 2026-12-17 before the run):
#   - no new attack collection: the measured 40 flows x 3 runs are staged into the run (hashes recorded);
#   - defence experiments on the representative 10-flow subset (tools/select_flow_subset.py);
#   - Wi-Fi effect: 8 mechanisms x the subset's 10 techniques, 2 new passes merged with the earlier pass;
#   - PPO 130 jobs (10 seeds at budgets 0.25/0.5, 3 seeds for the trend and the price curve);
#   - CTI model study not rerun (copied with provenance); simulator inputs and deployed model retrained.
#   sudo RUN_ID=e2e_20261217 bash pipeline/00_run_all.sh
# The main chain starts two offline chains beside it (same RUN_ID): `cti` after staging and `ppo` after the
# measurements.  Rerunning with the same RUN_ID resumes after the last finished step.
# Outputs: /home/user/tifs/e2e/<RUN_ID>/{data,results,console,steps,logs,status_*.json}.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
source $HERE/e2e/lib.sh
S=$HERE/e2e/steps
export RUN RUN_ID
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }

chain_cti() {
  CHAIN=cti
  step cti_windows "CTI: 1 s window features rebuilt from the staged runs"         bash $S/s05_cti.sh windows
  step cti_pool    "CTI: pooled (rate-invariant) features"                        bash $S/s05_cti.sh pool
  step cti_export  "CTI: out-of-fold hierarchical TCN outputs for the simulator"  bash $S/s05_cti.sh export
  step cti_live    "CTI: deployed model for the closed loop"                      bash $S/s05_cti.sh live
  step cti_study   "CTI: model study (9 models x 3 seeds), copied with provenance" bash $S/s05_cti.sh study_copy
}
chain_ppo() {
  CHAIN=ppo
  step ppo "PPO-Lagrangian grid: 130 jobs on the 10-flow subset (cross-fitted, CRN, p=0 main)" bash $S/s07_ppo.sh
}

chain_cl2() {   # second closed-loop campaign, A2 attacker (EVAL_CRITERIA §12); started by hand after the main chain
  CHAIN=cl2
  step cl2_smoke "closed loop A2: no-MTD check of the subset flows + one A2 run"   bash $S/s11_closed_loop_a2.sh smoke
  step cl2_plan  "closed loop A2: fixed block plan (flows, seeds, arm order)"      bash $S/s11_closed_loop_a2.sh plan
  [ -f $RUN/closed_loop_a2.go ] || { status hold cl2_plan "waiting for the go file after the power/ETA report"; exit 0; }
  step cl2_main  "closed loop A2: CTI+PPO vs static vs threshold, CRN blocks"      bash $S/s11_closed_loop_a2.sh main
}

case "${1:-main}" in
  cti) chain_cti; exit ;;
  ppo) chain_ppo; exit ;;
  cl2) chain_cl2; exit ;;
esac

CHAIN=main
step snapshot   "keep attacker tools: commit the attacker container to a local image" bash $S/s00_snapshot_attacker.sh
step boot       "boot: start.sh lite+WPA2, hwsim cards to attacker, stage1, isolation" bash $S/s01_boot.sh
step health     "health checks: containers, SIM, CC web/MAVLink, Wi-Fi, tools, isolation, GCS heartbeat" bash $S/s02_health.sh
step probe      "baseline network probe: C2 probe off/on x 3 runs"              bash $S/s03_probe.sh
step stage      "stage the measured attack runs (40 flows x 3, scenarios, singles)" bash $S/s04_collect.sh stage
if [ ! -f $RUN/steps/cti_study.done ]; then
  CHAIN=cti nohup bash $HERE/00_run_all.sh cti > $RUN/logs/chain_cti.log 2>&1 &
fi
step resources  "MTD resource cost per mechanism x intensity"                   bash $S/s06_measure.sh resources
step hop_member "hop cost for a schedule-following member"                      bash $S/s06_measure.sh hop_member
step wifi_effect "MTD effect over the Wi-Fi path, 8 x 10 cells x 2 new passes"  bash $S/s06_measure.sh wifi_effect
step timing     "timing race: recon vs endpoint moves"                          bash $S/s06_measure.sh timing
step observe    "member observer: delay to follow a moved port"                bash $S/s06_measure.sh observe
wait_for cti_export
step timing_fit "fit the timing model (a, P(learn))"                            bash $S/s06_measure.sh timing_fit
if [ ! -f $RUN/steps/ppo.done ]; then
  CHAIN=ppo nohup bash $HERE/00_run_all.sh ppo > $RUN/logs/chain_ppo.log 2>&1 &
  sleep 30
fi
wait_for ppo
wait_for cti_live
step closed_loop "closed-loop validation: 4 arms x 4 scenarios x 3 reps"        bash $S/s09_closed_loop.sh
wait_for cti_study
step report     "analysis + report build"                                       bash $S/s10_report.sh
# after the report: compress finished pcaps, remove what docs/DATA_RETENTION.md allows (logged with sizes)
step retention  "data retention (docs/DATA_RETENTION.md)"                       nice $TPY $L/tools/data_retention.py --apply --compress $RUN/data
status done report "end-to-end run complete"
