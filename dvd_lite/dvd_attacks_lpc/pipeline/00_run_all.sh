#!/bin/bash
# End-to-end rerun from testbed boot to report, every step recorded (pipeline/e2e/lib.sh).
#   sudo RUN_ID=e2e_20261217 bash pipeline/00_run_all.sh          main chain (testbed steps in order)
# The main chain starts two offline chains beside it (same RUN_ID): `cti` after the 40-flow collection and `ppo`
# after the measurements; they share $RUN/steps markers.  Rerunning with the same RUN_ID resumes after the last
# finished step.  Outputs: /home/user/tifs/e2e/<RUN_ID>/{data,results,console,steps,logs,status_*.json}.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
source $HERE/e2e/lib.sh
S=$HERE/e2e/steps
export RUN RUN_ID
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }

chain_cti() {
  CHAIN=cti
  step cti_windows "CTI: 1 s window features from all collected runs"           bash $S/s05_cti.sh windows
  step cti_pool    "CTI: pooled (rate-invariant) features"                        bash $S/s05_cti.sh pool
  step cti_export  "CTI: out-of-fold hierarchical TCN outputs for the simulator"  bash $S/s05_cti.sh export
  step cti_live    "CTI: deployed model for the closed loop"                      bash $S/s05_cti.sh live
  step cti_study   "CTI: model study, 9 models x 3 seeds, learning curves"        bash $S/s05_cti.sh study
}
chain_ppo() {
  CHAIN=ppo
  step ppo "PPO-Lagrangian grid: 130 jobs x 10 seeds (cross-fitted, CRN, p=0 main)" bash $S/s07_ppo.sh
}

case "${1:-main}" in
  cti) chain_cti; exit ;;
  ppo) chain_ppo; exit ;;
esac

CHAIN=main
step snapshot   "keep attacker tools: commit the attacker container to a local image" bash $S/s00_snapshot_attacker.sh
step boot       "boot: start.sh lite+WPA2, hwsim cards to attacker, stage1, isolation" bash $S/s01_boot.sh
step health     "health checks: containers, SIM, CC web/MAVLink, Wi-Fi, tools, isolation, GCS heartbeat" bash $S/s02_health.sh
step probe      "baseline network probe: C2 probe off/on x 3 runs"              bash $S/s03_probe.sh
step singles    "collection: single attacks (augmentation material)"           bash $S/s04_collect.sh singles
step campaigns  "collection: scenarios SC1-SC7, 5 flight + 1 ground runs each"  bash $S/s04_collect.sh campaigns
step flows      "collection: 40 attack flows x 3 runs (probe on)"               bash $S/s04_collect.sh flows
# offline CTI chain beside the testbed measurements
if [ ! -f $RUN/steps/cti_study.done ]; then
  CHAIN=cti nohup bash $HERE/00_run_all.sh cti > $RUN/logs/chain_cti.log 2>&1 &
fi
step resources  "MTD resource cost per mechanism x intensity"                   bash $S/s06_measure.sh resources
step hop_member "hop cost for a schedule-following member"                      bash $S/s06_measure.sh hop_member
step wifi_effect "MTD effect over the Wi-Fi path, 8 x 7 cells x 3 passes"        bash $S/s06_measure.sh wifi_effect
step recon      "attacker recon versions (re-discovery time)"                  bash $S/s06_measure.sh recon
step timing     "timing race: recon vs endpoint moves"                          bash $S/s06_measure.sh timing
step observe    "member observer: delay to follow a moved port"                bash $S/s06_measure.sh observe
wait_for cti_export
step timing_fit "fit the timing model (a, P(learn))"                            bash $S/s06_measure.sh timing_fit
if [ ! -f $RUN/steps/ppo.done ]; then
  CHAIN=ppo nohup bash $HERE/00_run_all.sh ppo > $RUN/logs/chain_ppo.log 2>&1 &
  sleep 30
fi
step effect_fill "wired effect matrix while the PPO grid runs"                  bash $S/s08_effect_fill.sh
wait_for ppo
wait_for cti_live
step closed_loop "closed-loop validation: 4 arms x 4 scenarios x 3 reps"        bash $S/s09_closed_loop.sh
wait_for cti_study
step report     "analysis + report build"                                       bash $S/s10_report.sh
status done report "end-to-end run complete"
