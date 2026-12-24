# REPO_MAP — dvd_attacks_lpc 지도

기준일 2026-12-23. 옛 파일은 `archive/`로 옮겼다(목록은 archive/README.md).
결과 파일은 이 폴더에 없다. 결과는 `~/tifs/results`에 쌓인다(경로는 tifs/config.py).

## 최상위

| 항목 | 내용 |
|---|---|
| tifs/ | 공용 패키지. 경로·상수·시나리오·특징·테스트베드 I/O. 실험 코드는 모두 여기를 쓴다. |
| cti/ | CTI 데이터 수집, 창(window) 특징, 분류기 학습·평가, 실시간 CTI. |
| mtd/ | MTD 정책 학습(PPO-Lagrangian)과 폐루프. |
| mtd_internal/ | 테스트베드 MTD 구동기와 측정 하니스(비용, 효과, 지연, Wi-Fi). |
| pipeline/ | 단계별 진입점 01~10. 각 파일은 실제 스크립트를 부르는 얇은 래퍼. |
| tools/ | 보기·보고서·분석 도구. 대시보드, live 페이지, 그림, 통계. |
| tests/ | pytest. 테스트베드 없이 돈다. test_harness_failures.py와 test_measurement_inputs.py는 "실패나 빠진 측정이 숫자가 되지 않는다"를 확인한다. |
| docs/ | 설계·감사·로그 문서. OVERNIGHT_LOG.md는 여러 작업자가 끝에 덧붙인다. |
| infra_wsl/ | WSL 쪽 실행 스크립트. 테스트베드 기동, 큐 파이프라인(일회성 포함). |
| notebooks/ | tifs_analysis.ipynb. tools/make_notebook.py가 만든다. 직접 고치지 않는다. |
| modules/ | 공격 셸 스크립트. attacks/(저속 공격), attacks_wiki/(DVD 위키 기반). |
| rl/, mavlink/, tools/mavlink/ | 서브모듈 자리. 지금 코드는 쓰지 않는다. 체크아웃한 PC의 상태를 건드리지 않으려고 옮기지 않았다. |
| README.md, requirements.txt | 안내 문서와 의존성. |
| archive/ | 옮긴 옛 코드·결과. 지운 것 없음. |

## tifs/ (실행 중 — 건드리지 않음)

| 파일 | 내용 |
|---|---|
| config.py | 경로·주소·상수의 단일 출처. |
| scenarios.py, taxonomy.py, flow_graph.py | 고정 시나리오, 기법·전술 단계, 40개 공격 흐름. |
| features.py | 1초 창 특징(오프라인·실시간 공용). |
| scenario_runner.py | 시나리오 단계 실행과 "기법 성공" 정의. |
| testbed.py, probes.py, netprobe.py, wifi_attacker.py | 테스트베드 I/O, 측정 프로브, C2 지연 프로브, Wi-Fi 공격자. |
| run_record.py | 실행 기록(meta.json) 읽기: 첫 시도 시각, 모든 시도 구간, 무효 사유. |
| hop.py | 멤버 동기 포트 호핑. |
| provenance.py, ci.py | 재현 기록, 신뢰구간. |
| attacker/profiles.py | 공격자 A1/A2/A3 모델. |
| attacks/success.py | 공격 성공 판정. |
| metrics/ | C2 네트워크 지표, 임무 회복력. |
| plotting/ | IEEE 그림 스타일, 주석. |

## mtd/

| 파일 | 내용 |
|---|---|
| multi_mtd_ppo.py | 실행 중. 자원 제약 다중 메커니즘 정책, PPO-Lagrangian, 트레이스 재생 환경(TraceEnv). |
| closed_loop.py | 실행 중. 실시간 CTI → 정책 → 동시 MTD 폐루프. |
| attacker_env.py | 실행 중. TraceEnv + 공격자 프로필. |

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
