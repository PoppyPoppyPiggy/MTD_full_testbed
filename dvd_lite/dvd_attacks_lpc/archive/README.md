# archive/ — 보관된 옛 코드와 결과

정리일: 2026-12-17. 아무것도 지우지 않았다. 모두 `git mv`로 옮겼다.
경로는 원래 위치를 그대로 유지한다. 예: `mtd/rl_train_v08.py` → `archive/mtd/rl_train_v08.py`.
되돌리기: `git mv archive/<경로> <경로>`.

옮기기 전 확인: 각 이름을 L 전체(archive 제외)와 대기 중인 큐 스크립트(q44x/q45x)에서 grep 했다.
지금 돌고 있는 코드(mtd/multi_mtd_ppo.py, mtd/closed_loop.py, mtd/attacker_env.py, mtd_internal/, tifs/, cti/live_cti_hier.py, tools/ 대시보드, pipeline/)와
남겨 둔 코드가 import 하는 파일은 옮기지 않았다. 테스트 67/67 통과(옮기기 전과 같음).

## 최상위

| path | 무엇이었나 | 왜 대체됐나 | 대체한 것 |
|---|---|---|---|
| bus_backup_20251118_182202/ | 옛 bus 로거(logger.py) 백업 | 일회성 백업 | monitors/, tifs/provenance.py |
| bus_backup_20251126_141159/ | 옛 bus 폴더 README 백업 | 일회성 백업 | monitors/ |
| checkpoints/ | v08 시절 PPO 학습 설정·지표 json | 옛 RL 환경 결과 | mtd/multi_mtd_ppo.py 출력(~/tifs/results) |
| eval_results/ | v08~v10 평가 결과(json·png) | 옛 시뮬레이터 결과 | ~/tifs/results 아래 결과 |
| evaluation_results_L4.json | L4 seeker 평가 결과 1개 | 옛 시뮬레이터 결과 | ~/tifs/results |
| figures/ | v 시절 논문 그림(png) | 옛 결과 그림 | tools/make_figures.py, tools/dashboard_figs.py |
| runs/ | tensorboard 로그(v08~v12 RL) | 옛 학습 로그 | ~/tifs/results, ~/tifs/runs |
| wandb/ | W&B 로컬 로그(v08~v10 RL) | 옛 학습 로그, W&B 안 씀 | ~/tifs/results |
| mtd_old/ | 옛 MTD 패키지 | 구조 개편 전 코드 | mtd/, mtd_internal/ |

## cti/, tools/, modules/

| path | 무엇이었나 | 왜 대체됐나 | 대체한 것 |
|---|---|---|---|
| cti/_superseded/ | 1차 제출 CTI 코드(campaign_graph, attacker_model, eval_reasoning, train_eval_cti, train_eval_flow) | 가정한 전이확률·확률 공격자 폐기 (폴더 안 README 참고) | tifs/scenarios.py, tifs/taxonomy.py, tifs/flow_graph.py, cti/train_eval_scenario.py |
| tools/evaluatoe_attack_success.py | 공격 성공 평가(오타 이름) | 옛 v09 평가 결과용 | tifs/attacks/success.py |
| tools/calculate_des_score.py | DES 점수 계산 | 옛 seeker 지표 | tifs/metrics/ |
| tools/summarize_v10fix.py | v10fix 재학습 요약 | 일회성 요약(docs/evidence/v10fix_summary.json에 결과 보존) | 없음(완료) |
| tools/verify_v11.py | v11 환경 검증 | 일회성 검증(docs/evidence/v11_verify.json에 결과 보존) | 없음(완료) |
| tools/attack_codes_refactor.py | 공격 스크립트 일괄 리팩터 | 일회성 변환 | modules/attacks/ (변환 완료본) |
| tools/debug_scan_inputs.py | 스캔 입력 디버그 | 일회성 디버그 | 없음 |
| modules/attacks/*.bak (10개) | 공격 스크립트 .sh 백업 | 같은 이름 .sh가 현재본 | modules/attacks/*.sh |
| modules/attacks_wiki_backup/ | attacks_wiki 백업 | 백업 | modules/attacks_wiki/ (주의: tools/integrate_mtd_interface.py를 다시 돌리면 이 폴더를 새로 만든다) |
| modules/attacks_wiki_backup2/ | attacks_wiki 두 번째 백업 | 백업 | modules/attacks_wiki/ |

## mtd/ — v05~v12 시절 단일 MTD RL 코드와 그 결과

현재 MTD 정책은 mtd/multi_mtd_ppo.py(PPO-Lagrangian, 측정값 기반)와 mtd/closed_loop.py다.
아래는 모두 그 이전의 시뮬레이터(seeker 공격자, 가정 상수) 시절 파일이다.

| path | 무엇이었나 | 왜 대체됐나 | 대체한 것 |
|---|---|---|---|
| mtd/1ls | 빈 파일(`ls` 오타) | 실수로 생김 | 없음 |
| mtd/controller_cti_policy.py | CTI 정책 컨트롤러 초안 | 아무도 import 안 함 | mtd/closed_loop.py |
| mtd/cti_state_transition_model.py | CTI 상태 전이 모델 | 가정 전이확률 | cti/live_cti_hier.py |
| mtd/cti_v08_integration.py | v08 CTI 연동 | v08 전용 | mtd/closed_loop.py |
| mtd/experimental_config.py | 실험 설정(v08) | 설정 일원화 | tifs/config.py |
| mtd/evaluate_full_comparison_v08.py | v08 전체 비교 평가 | 옛 시뮬레이터 | mtd/multi_mtd_ppo.py 평가부 |
| mtd/evaluate_mtd_comparison_v08.py | v08 MTD 비교 평가 | 옛 시뮬레이터 | mtd/multi_mtd_ppo.py |
| mtd/evaluate_scenario_based_v08.py | v08 시나리오 평가 | 옛 시뮬레이터 | mtd/closed_loop.py |
| mtd/python evaluate_scenario_based_v08.py | 위 파일의 잘못 저장된 사본(이름에 공백) | 사본 | 없음 |
| mtd/generate_level_grid_figures.py | 레벨 그리드 그림 | 옛 결과 그림 | tools/make_figures.py |
| mtd/generate_paper_figures_v08.py | v08 논문 그림 | 옛 결과 그림 | tools/make_figures.py |
| mtd/generate_publication_figures.py | 출판용 그림 | 옛 결과 그림 | tools/make_figures.py |
| mtd/ieee_figure_utils.py, ieee_figure_utils_v10.py, ieee_figure_utils_v101.py | IEEE 그림 유틸 | 스타일 일원화 | tifs/plotting/ |
| mtd/mtd_v08_ieee_figures.py, mtd_v08_ieee_figures_mod.py | v08 IEEE 그림 | 옛 결과 그림 | tools/make_figures.py |
| mtd/publication_visualizer_v08.py | v08 시각화 | 옛 결과 그림 | tools/make_figures.py |
| mtd/wandb_ieee_visualizer.py, wandb_ieee_visualizer_mod.py | W&B 로그 그림 | W&B 안 씀 | tools/make_figures.py |
| mtd/plot_mtd_from_json.py | json → 그림 | 옛 결과 그림 | tools/make_figures.py |
| mtd/mtd_complete_evaluation_v09.py, mtd_complete_evaluation_v09 copy.py | v09 종합 평가(+사본) | 옛 시뮬레이터 | mtd/multi_mtd_ppo.py |
| mtd/rl_deception_manager_v09_paper.py | v09 기만 매니저(논문판) | 옛 시뮬레이터 | mtd/closed_loop.py |
| mtd/rl_driven_deception_manager_v08.py, _v09.py, _v10.py | RL 기만 매니저 v08~v10 | 옛 시뮬레이터 | mtd/closed_loop.py + mtd_internal/multi_mtd.py |
| mtd/rl_environment_v09.py, rl_environment_v09 copy.py, rl_environment_v09_enhanced.py | RL 환경 v09(+사본, 변형) | v10~v12로 대체 후 다시 multi_mtd_ppo.TraceEnv로 대체 | mtd/multi_mtd_ppo.py |
| mtd/rl_train_v08.py, rl_train_v09.py, rl_train_sweep_v08.py, rl_train_v10 copy.py | 학습기 v08·v09·스윕·v10 사본 | 옛 시뮬레이터 | mtd/multi_mtd_ppo.py |
| mtd/run_multi_seed_experiments.py | 다중 시드 실행 | 옛 학습기용 | mtd/multi_mtd_ppo.py --seeds |
| mtd/run_testbed_mtd.py, run_testbed_mtd _old.py, run_testbed_mtd_v10.py, run_testbed_mtd_v11.py | 테스트베드 MTD 실행 v-시절 | 측정 하니스로 대체 | mtd/closed_loop.py, mtd_internal/ |
| mtd/seeker.py, seeker_agent.py, seeker_agent_v09 copy.py, seeker_agent_v10.py | seeker 공격자 모델 | 가정 공격자 | tifs/attacker/profiles.py, tifs/scenarios.py |
| mtd/sweep_config.yaml, sweep_architecture.yaml | W&B 스윕 설정(v08) | W&B 안 씀 | 없음 |
| mtd/eval_results.json, mtd_eval_2x2.png | v08 평가 결과·그림 | 옛 결과 | ~/tifs/results |
| mtd/checkpoints_test/, checkpoints_testbed_v10/, checkpoints_v08/, checkpoints_v08_L0~L4/ (5개), checkpoints_v08_wandb/, checkpoints_v09/, checkpoints_v10/ | v08~v10 학습 체크포인트(11개 폴더) | 옛 모델 | ~/tifs/results/multi_mtd_* |
| mtd/models3/ | v10 테스트베드용 모델 | 옛 모델 | ~/tifs/results/multi_mtd_* |
| mtd/enhanced_mtd_results_v5/, mtd_results_comprehensive/, mtd_results_random_baseline/, mtd_results_v4/ | v4~v5 결과 | 옛 결과 | ~/tifs/results |
| mtd/eval_L3_critical/, eval_L4_apt/, eval_quick/, eval_results/, eval_results_final/, eval_results_full/, eval_results_paper/, eval_results_scenario/, eval_results_v08/, eval_results_v088/, eval_scenario_v087/, evaluation_results/ | v08~v09 평가 결과(12개 폴더) | 옛 결과 | ~/tifs/results |
| mtd/figures/, figures_final2/, figures_mod/, figures_publication/, level_grid_figures/, paper_figures/, paper_figures_detailed/, plots/, plots2/, plots3/, plots5/ | 옛 그림(11개 폴더) | 옛 결과 그림 | tools/make_figures.py 출력 |
| mtd/paper_results/, paper_results_v097/, real_simulation_results/, results_experiment_01/, results_testbed_v10/, results_v10/, results_v3/, results_with_trained_model/ | 옛 결과(8개 폴더) | 옛 결과 | ~/tifs/results |

## 2026-12-23에 옮긴 것

남아 있던 옛 코드는 서로만 부르고, 지금 실험 코드는 하나도 부르지 않는다(import 전수 확인, 테스트 결과 동일).
폴더 구조를 그대로 옮겨서 `archive/tools/`의 진단 도구는 `archive/mtd/`를 그대로 찾는다.

| path | 무엇이었나 | 대체한 것 |
|---|---|---|
| attack_orchestrator.py, experiment_orchestrator.py, scenarios/, monitors/, run_monitors.py, start_monitors.sh, stop_monitors.sh, utils/, configs/, scripts/, attack_output, run_cti_data_pipeline.sh | 옛 bus 기반 공격·감시·데이터 수집 | tifs/scenario_runner.py, cti/collect_*.py, pipeline/ |
| ml/ | 옛 CTI 에이전트 v2 | cti/ |
| mtd/__init__.py, rl_*_v08·v10~v12.py, seeker_agent_v09/v11.py, config/, shared_state/, scripts/, old_ver/, README.md | 옛 시뮬레이터와 학습기 | mtd/multi_mtd_ppo.py |
| mtd/iptables_mtd_controller*.py, cti_status_reader.py, qos_monitor.py | 옛 컨트롤러와 리더 | mtd_internal/multi_mtd.py |
| ew/ | 전자전(EW) 채널 모델과 v10 환경 래퍼(논문의 중심이 아니다) | 없음 |
| tools/network_consistency.py, diag_training.py, reward_sweep.py, reward_decomposition.py | v10~v12 진단. docs/의 옛 분석 문서가 말하는 `tools/…` 경로는 이제 `archive/tools/…`다 | 없음 |
| tools/의 bus 로그·공격 스크립트 도구, attack_visualizer/, matlab/, ns3/, reset_bus.sh, ns3/ | 옛 로그 처리와 시각화 | tifs/metrics/, tools/make_figures.py |
| cti/scenarios.py | tifs/scenarios.py로 넘기던 파일 | tifs/scenarios.py |
| infra_wsl/cti_pipeline.sh, cti_pipeline2.sh, launch_v10fix.sh | 일회성 실행 | pipeline/00_run_all.sh |
| ieee_mtd_visualization.py | v08 그림 | tools/make_figures.py |
| README_root.md, README_dvd_lite.md, README_lpc.md, USER_MANUAL.md | 옛 구조(MARL, bus, NS-3)를 설명하던 안내 문서 | README.md |

저장소 루트의 `infra_wsl/cti_pipeline3.sh`, `mtd_pipeline4.sh`는 이 폴더의 `infra_wsl/`에 있는 것과 내용이 같은 사본이라 지웠다.

## 옮기지 않은 옛 파일

`tools/dashboard_template.html`은 큐 스크립트 q446/q451의 `git add` 대상이라 남겼다. `modules/`는 DVD 위키 공격 스크립트다.
