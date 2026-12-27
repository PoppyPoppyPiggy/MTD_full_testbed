# REPO_MAP — dvd_attacks_lpc 지도

기준일 2026-12-17. 옛 파일은 `archive/`로 옮겼다(목록은 archive/README.md).
결과 파일은 이 폴더에 없다. 결과는 `~/tifs/results`에 쌓인다(경로는 tifs/config.py).

## 최상위

| 항목 | 내용 |
|---|---|
| tifs/ | 공용 패키지. 경로·상수·시나리오·특징·테스트베드 I/O. 실험 코드는 모두 여기를 쓴다. |
| cti/ | CTI 데이터 수집, 창(window) 특징, 분류기 학습·평가, 실시간 CTI. |
| mtd/ | MTD 정책 학습(PPO-Lagrangian)과 폐루프. 옛 v08~v12 RL 파일 일부가 남아 있다(아래 참고). |
| mtd_internal/ | 테스트베드 MTD 구동기와 측정 하니스(비용, 효과, 지연, Wi-Fi). |
| pipeline/ | 단계별 진입점 01~10. 각 파일은 실제 스크립트를 부르는 얇은 래퍼. |
| tools/ | 보기·보고서·분석 도구. 대시보드, live 페이지, 그림, 통계. |
| tests/ | pytest. 테스트베드 없이 돈다(67개). |
| docs/ | 설계·감사·로그 문서. OVERNIGHT_LOG.md는 여러 작업자가 끝에 덧붙인다. |
| infra_wsl/ | WSL 쪽 실행 스크립트. 테스트베드 기동, 큐 파이프라인(일회성 포함). |
| notebooks/ | tifs_analysis.ipynb. tools/make_notebook.py가 만든다. 직접 고치지 않는다. |
| modules/ | 공격 셸 스크립트. attacks/(저속 공격), attacks_wiki/(DVD 위키 기반). |
| configs/ | mtd_policy.yaml(옛 정책 설정). |
| scripts/ | run_mtd_agent.sh, start_mav_tcp_bridge.sh(옛 에이전트 실행). |
| ml/ | 옛 CTI 에이전트 v2(“Paper-Ready”). 현재 CTI는 cti/. |
| ew/ | 전자전(EW) 채널 모델과 v10 환경 래퍼. |
| monitors/, run_monitors.py, start_monitors.sh, stop_monitors.sh | 옛 컨테이너·텔레메트리·QoS 모니터. |
| scenarios/ | 옛 시나리오 러너(playlist.yml). 현재 시나리오는 tifs/scenarios.py. |
| utils/ | 옛 MTD 상태 리더, 하트비트. |
| attack_orchestrator.py, experiment_orchestrator.py | 옛 공격·실험 오케스트레이터. |
| ieee_mtd_visualization.py | 옛 v08 그림 스크립트(입력 eval_results/는 archive로 감). |
| run_cti_data_pipeline.sh | 옛 CTI 데이터 파이프라인. |
| attack_output | bus 심볼릭 링크(대상 없음). |
| ns3/, rl/, mavlink/ | 거의 빈 폴더(ns3 노드 json 하나). |
| README.md, USER_MANUAL.md, requirements.txt | 안내 문서와 의존성. |
| archive/ | 옮긴 옛 코드·결과. 지운 것 없음. |

## tifs/ (실행 중 — 건드리지 않음)

| 파일 | 내용 |
|---|---|
| config.py | 경로·주소·상수의 단일 출처. |
| scenarios.py, taxonomy.py, flow_graph.py | 고정 시나리오, 기법·전술 단계, 40개 공격 흐름. |
| features.py | 1초 창 특징(오프라인·실시간 공용). |
| scenario_runner.py | 시나리오 단계 실행과 "기법 성공" 정의. |
| testbed.py, probes.py, netprobe.py, wifi_attacker.py | 테스트베드 I/O, 측정 프로브, C2 지연 프로브, Wi-Fi 공격자. |
| hop.py | 멤버 동기 포트 호핑. |
| provenance.py, ci.py | 재현 기록, 신뢰구간. |
| attacker/profiles.py | 공격자 A1/A2/A3 모델. |
| attack_surface.py | 공격 표면·정찰 프로필(전 포트 스캔+지문 식별, wiki 1-16000 스캔, 수동 관찰). 값마다 출처 표시. `--attack-surface`. |
| attacks/success.py | 공격 성공 판정. |
| metrics/ | C2 네트워크 지표, 임무 회복력. |
| plotting/ | IEEE 그림 스타일, 주석. |

## mtd/

| 파일 | 내용 |
|---|---|
| multi_mtd_ppo.py | 실행 중. 자원 제약 다중 메커니즘 정책, PPO-Lagrangian, 트레이스 재생 환경(TraceEnv). |
| rate_policy.py | 이동형 MTD의 연속 이동률 행동(포아송/주기 스케줄, 노출 시간), 결정 시점(SMDP), 고정 이동률·근시안 닫힌 해 비교군. `--action-space rate`. |
| closed_loop.py | 실행 중. 실시간 CTI → 정책 → 동시 MTD 폐루프. |
| attacker_env.py | 실행 중. TraceEnv + 공격자 프로필. |
| config/, shared_state/, scripts/ | 옛 MTD 설정·상태 파일. ml/, attack_orchestrator.py가 읽는다. |
| rl_environment_v10~v12.py, rl_train_v10~v12.py, seeker_agent_v09/v11.py | 옛 시뮬레이터. tools/의 진단 도구와 ew/가 import 해서 남김. |
| rl_config_v08.py, rl_environment_v08.py, __init__.py | 옛 v08 패키지. __init__의 import가 이미 깨져 있다(`import mtd.x`는 실패, 경로 실행은 정상). |
| iptables_mtd_controller*.py, cti_status_reader.py, qos_monitor.py, old_ver/ | 옛 컨트롤러·리더. ml/, tools/network_consistency.py가 사용. |
| README.md | v05 아키텍처 메모(옛 문서). |

## mtd_internal/ (실행 중 — 건드리지 않음)

| 파일 | 내용 |
|---|---|
| multi_mtd.py | 동시 다중 메커니즘 MTD 구동(apply / revert_all). |
| dvd_internal_mtd.py, mavlink_decoy.py | 메커니즘별 구동기, MAVLink 미끼. |
| measure_mtd_effect.py | 06단계. 메커니즘 × 기법 효과 행렬. |
| measure_mtd_resources.py | 05단계. 메커니즘 × 강도 자원 비용. |
| measure_observe_delay.py, check_member_hop_wifi.py | 관찰 지연, Wi-Fi 멤버 도달성. |
| measure_timing.py, measure_recon_versions.py, measure_countermoves.py, measure_wifi_path.py, measure_internal_mtd.py | 타이밍 경쟁, 정찰 버전, 대응 이동, Wi-Fi 경로, 내부 자산 비용. |
| verify_mechanisms.py | 메커니즘 빠른 점검. |

## cti/

| 파일 | 내용 |
|---|---|
| live_cti_hier.py | 실행 중. 계층형 40흐름 실시간 CTI(TCN). |
| flow39_data.py, flow39_models.py, pool_features.py, augment_flows.py, train_eval_scenario.py, flow40_diag_alt.py | live_cti_hier/closed_loop가 import. 건드리지 않음. |
| collect_dvd_dataset.py, collect_campaigns.py, build_windows.py | 01·02·03단계. |
| collect_flows.py, attack_lib.py, net_probe.py | 40흐름 수집, 공격 원시 동작(공격자 컨테이너 안), GCS 지연 프로브. |
| train_live_cti.py, export_ppo_pred.py, check_live_cti_hier.py | 실시간 CTI 학습, PPO 입력 내보내기, 일관성 점검. |
| flow39_eval.py, flow40_eval_v2.py, flow40_diag_run.py, flow40_diag_analyze.py | 40흐름 식별 평가·진단. |
| scenarios.py | 호환용 shim(tifs/scenarios.py로 넘김). |

## tools/

| 파일 | 내용 |
|---|---|
| build_dashboard.py, dashboard_figs.py, report_template.html, dashboard_content.json | 실행 중. 연구 보고서형 dashboard.html. |
| dashboard_template.html | 옛 대시보드 템플릿. 큐 스크립트가 `git add` 해서 남김. |
| live_dashboard.py, live_now.py, overnight_view.py | 실행 중. live.html. |
| tifs_console.py | 콘솔 뷰어. |
| make_figures.py, make_flow40_view.py, plot_timing_model.py, make_notebook.py, build_notebook.py, build_report_html.py | 그림, 갤러리, 노트북, HTML 보고서(10단계). |
| analyze_runs.py, net_metrics.py | 09단계 네트워크·회복력 지표. |
| effect_analysis.py, effect_matrix_ci.py, closed_loop_stats.py, attacker_compare.py, budget_sweep_report.py, mini_loop_report.py, wifi_path_report.py, verify_summary.py | 결과 분석·통계 보고. |
| fit_timing.py, fit_endpoint_ambiguity.py, fit_calibration.py, h_recon_v2.py, merge_member_costs.py, merge_ppo_reports.py, cti_path_eval.py, cti_wifi_calib.py, weight_validity.py, check_stage.py | 모델 적합, 병합, 보정, 단계 점검. |
| network_consistency.py, diag_training.py, reward_sweep.py, reward_decomposition.py | 옛 v10~v12 시뮬레이터 진단. |
| analyze_bus.py, events_to_timeline.py, gen_*.py, extract_mav_metrics.py, export_to_ns3.py, packet_monitor.py, generate_attack_profiles.py, integrate_mtd_interface.py, run_all_attacks.py, wiki_parse_attacks.py, compute_mtd_metrics.py | 옛 bus 로그·공격 스크립트 도구. |
| attack_visualizer/, matlab/, ns3/, mavlink/ | 옛 시각화 도구. |
| reset_bus.sh | 옛 bus 초기화. |

## pipeline/ (실행 중 — 건드리지 않음)

01_collect_single_attacks → 02_collect_scenarios → 03_build_windows → 04_train_eval_cti → 05_measure_mtd_resources → 06_measure_mtd_effect → 07_train_mtd_policy → 08_closed_loop → 09_analyze_runs → 10_report. README.md에 단계 설명.

## 이름 규칙

- 단계 진입점은 `pipeline/NN_동사_목적어.py` 하나뿐이다. 예: `06_measure_mtd_effect.py`.
- `tools/`에는 보기·보고서만 둔다. 측정·학습·적합 코드는 두지 않는다.
- 한 개념은 한 곳에만 둔다. 상수와 경로는 `tifs/config.py`, 시나리오는 `tifs/scenarios.py`.
- 버전 꼬리표(`_v10`, `copy`, `_old`, `_mod`)를 파일 이름에 붙이지 않는다. 옛 판은 git과 `archive/`가 보관한다.
- 결과는 저장소 안에 쓰지 않는다. `~/tifs/results` 아래에 쓴다.
- 지울 때는 지우지 않고 `git mv`로 `archive/<원래 경로>`에 옮긴다.

## 실험 끝난 뒤 할 이름 변경 (지금은 보류)

지금 도는 실험과 큐 스크립트가 경로로 이 파일들을 부른다. 실험이 모두 끝난 뒤에 바꾼다.

| 지금 경로 | 바꿀 경로 | 이유 |
|---|---|---|
| cti/flow39_data.py, cti/flow39_models.py, cti/flow39_eval.py | cti/flow40_data.py, cti/flow40_models.py, cti/flow40_eval.py | 흐름은 이제 40개다. 이름이 틀린 수를 말한다. |
| mtd_internal/ | mtd_testbed/ | "internal"은 뜻이 흐리다. 테스트베드 구동기·측정 하니스다. |
| mtd/multi_mtd_ppo.py | mtd/train_policy_ppo_lagrangian.py | 무엇을 하는지(학습) 이름에 드러낸다. |
| tools/effect_analysis.py, effect_matrix_ci.py, fit_timing.py, fit_calibration.py, h_recon_v2.py, merge_member_costs.py, merge_ppo_reports.py, cti_path_eval.py, cti_wifi_calib.py, analyze_runs.py | analysis/<같은 이름> | tools/는 보기·보고서만. 분석·적합은 따로. (analyze_runs.py는 pipeline/09 대상도 같이 고친다.) |
| pipeline/10_report.py | pipeline/10_build_report.py | NN_동사_목적어 규칙. |
| tools/dashboard_template.html | archive/tools/dashboard_template.html | report_template.html로 대체됨. 큐 q446/q451이 `git add` 해서 보류. |
| mtd/rl_*_v08·v10~v12.py, seeker_agent_v09/v11.py, iptables_mtd_controller*.py, cti_status_reader.py, qos_monitor.py, old_ver/, config/, shared_state/, scripts/ | archive/mtd/… | 옛 시뮬레이터. 이것을 쓰는 tools(network_consistency, diag_training, reward_sweep, reward_decomposition), ew/, ml/와 함께 옮긴다. mtd/__init__.py는 깨진 import를 지운다. |
| cti/scenarios.py | (삭제 대신 archive) | shim. import를 tifs.scenarios로 바꾼 뒤. |
| infra_wsl/cti_pipeline.sh, cti_pipeline2.sh, launch_v10fix.sh | archive/infra_wsl/ | 일회성. cti_pipeline(2)는 archive로 간 cti/_superseded를 가리킨다. |
| 최상위 옛 파일(attack_orchestrator.py, experiment_orchestrator.py, ieee_mtd_visualization.py, run_monitors.py, monitors/, scenarios/, utils/, ml/) | archive/<같은 경로> | 옛 bus·seeker 시절. 쓰는 곳 확인 후. |
| 저장소 루트 infra_wsl/ (cti_pipeline3.sh, mtd_pipeline4.sh 중복) | L/infra_wsl/ 하나로 | 한 개념 한 곳. |
