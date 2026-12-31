# 실험 감사 (EXPERIMENT_AUDIT)

작성: 2026-12-17. 읽기 전용 감사다. 실험은 돌리지 않았다.
대상: TIFS 수정본과 심사 답변(tools/dashboard_content.json, R1#1–7, R2#1–7)이 기대는 모든 주장.
수치는 결과 파일에서 직접 읽었다. Wilson 95% 구간은 `wilson(k, n)`(build_dashboard.py와 같은 식)으로 계산했다.

## 0. 판정 기준

- **충분**: 주 지표의 Wilson 95% 반폭(half-width, 구간 폭의 절반)이 ≤ 0.05.
  p = 0.5이면 n ≥ 381(Wald 근사 385)이 필요하다. 관측 p가 극단이면 더 작은 n도 된다(0/n이면 n ≥ 35, 상한 ≤ 0.05까지 요구하면 n ≥ 73).
  반복 단위가 독립이어야 한다. 같은 실측 궤적(trace)을 여러 번 재생한 에피소드는 독립 반복이 아니다.
- **부족**: 위 기준 미달. 테스트베드 n = 1–3은 "검증 확인(validation check)"으로만 쓰면 허용, 효과 크기 주장에는 부족.
- **무효**: 결함이 확인된 결과(validity board의 invalid).
- **미실행**: 사전 등록만 있고 결과가 없음.

## 1. 핵심 발견 (먼저 읽을 것)

1. **시뮬레이터 평가의 실제 반복 단위는 6개 비행 궤적이다.** v3c의 "비행 에피소드 120개"는 비행 test run 6개 × 재생 20회다(test 8개 = 비행 6 + 지상 2, 시나리오 4개). 20회 재생은 CTI 입력이 같고 시뮬레이터 난수만 다르다. 에피소드 단위 Wilson 구간(반폭 0.079)은 궤적 간 변동을 빼고 계산한 값이라 실제보다 좁다. 학습/검증/평가 분할은 `split_runs(seed=0)` 한 번뿐이다(multi_mtd_ppo.py:140–153, 169). 결과가 어떤 8개 run이 test에 들어갔는지에 달려 있다.
2. **"공통 난수(CRN, common random numbers)"는 부분적으로만 성립한다.** `evaluate()`는 에피소드마다 `env.rng`를 같은 값으로 다시 시드한다(multi_mtd_ppo.py:524). 그러나 이후 난수 소비 순서는 정책에 따라 다르다. 정지 판정 난수(370행)는 켜진 메커니즘 수만큼만 뽑고, 각 단계 첫 창의 기본 성공 난수(345행)는 그 뒤에 뽑힌다. 그래서 정책마다 같은 에피소드라도 같은 난수를 받지 않는다. reset 때 뽑는 위상·학습 여부·정찰 지연(314–319행)만 정렬된다. `mtd/attacker_env.py:67`처럼 에피소드별 난수 표를 미리 뽑아야 진짜 CRN이다. 확률적 정책 평가(669행)는 시드하지 않은 torch 전역 난수를 쓴다.
3. **효과 행렬 r5는 "5회 반복"이 아니다.** 파일의 rep 값은 0, 1, 2뿐이다(rep0 120행, rep1 120행, rep2 74행; plan_order는 600개). 유효(ok/attack_timeout) 반복은 칸당 2–3회다(104칸; n=3 68칸, n=2 36칸). 반복 간 결과가 다른 칸은 0개라는 말은 맞지만 근거는 2–3회다. dashboard_content.json R1#2의 "×5 reps"와 changes의 "120 cells x5 reps"는 고쳐야 한다.
4. **tool_error 행이 "차단"으로 계산된다.** ip_shuffle과 mav_port_hop의 MAVLink 기법 16칸은 유효 반복이 0개이고 tool_error 38행만 있다(achieved=False). 대시보드는 이 행을 뺀다(build_dashboard.py:139). 그러나 시뮬레이터의 `load_effect`(multi_mtd_ppo.py:110–122)는 status를 보지 않아 이 행을 "공격 실패 = 메커니즘이 막음"으로 넣는다. 그 결과 ip_shuffle의 정지 확률이 MAVLink 기법 8개에서 1.0이 된다. 타이밍 모델이 이 메커니즘을 대신하는 경우(외부자: ip_shuffle·포트 호핑, 멤버: 포트 호핑)에는 영향이 없다. 멤버 조건에서 ip_shuffle은 행렬 값을 그대로 쓴다(806행). 어떤 `--effect` 파일을 v3c에 썼는지 로그에 남지 않았다. 확인이 필요하다.
5. **결론이 가격 상수 p에 따라 뒤집힌다.** v3c 멤버, 예산 0.25: p = 0.05이면 PPO = 최선 고정 0.275(불일치 쌍 0:0). p = 0이면 PPO 0.125 vs 0.275(18:0, McNemar p = 7.6e-6). 예산 0.75: p = 0이면 0.19 vs 0.275(10:0, p = 0.002). 예산 0.5: p = 0이면 0.225 vs 0.275(10:4, p = 0.18). 즉 "PPO가 고정 정책보다 낫지 않다"는 결론은 p = 0.05에서만 성립한다. 민감도 보고가 필수다.
6. **배치 시드 선택은 동점이 많아 시드 번호로 결정된다.** 검증 침해율이 0.206으로 같은 시드가 많다. 정렬 키가 (침해율, 시드 번호)라서(multi_mtd_ppo.py:957, 961) 사실상 번호가 선택한다. 결정적이지만 문서화·기록이 없다.
7. **A3(최선 응답 공격자)는 설계상 n이 작다.** A3는 한 시나리오의 test run만 평가한다(988행). 현재 분할에서 시나리오당 test run은 2개, 에피소드 40개다(비행은 1–2개 궤적).

## 2. 주장별 감사표

표기: n = 판정에 쓴 수, 단위 = 반복 단위, 반폭 = Wilson 95% 반폭(또는 표시한 방법), 시드 = 학습 시드 수.

| # | 주장 (심사 항목) | 출처 파일 | n | 반복 단위 | 95% CI (반폭) | 학습 시드 | 무엇이 무작위인가 / 통제 | 민감도 분석 | 판정 | 필요한 것 |
|---|---|---|---|---|---|---|---|---|---|---|
| A1 | CTI 40개 흐름 최종 식별 0.89, ECE(보정 오차) 0.057 (R1#4). **연구용 모델(tcn_hier 등위 보정) 값이다. 폐루프에 배치한 pooled 모델은 마지막 공격 창 식별 0.919(창 단위 0.336), ECE 0.052(마지막 창) / 0.062(모든 공격 창)** (`docs/AUTHENTICITY_AUDIT.md`, 2026-12-23) | results/flow40_eval_v2/report.json `tcn_hier.iso` | 15 (5 fold × 3 seed), 실행 148회 | fold×seed (밑은 run) | final_acc 0.890±0.025 (fold×seed 평균 기준), run 단위 Wilson ≈ (0.83, 0.93), 반폭 ≈ 0.05 | 3 | fold 분할·보정/조기종료 분할(시드 고정: export_ppo_pred.py:66,69; flow40_eval_v2.py:87,91,101), 가중치 초기화(torch.manual_seed) | 보정 비율·모델 비교 있음(flow40_diag_alt.py `cal_frac`, `es_frac`) | 충분(경계) | fold×seed SD로 낸 CI는 fold 간 상관을 무시한다. run 단위 Wilson 또는 run 클러스터 부트스트랩으로 다시 보고. 시드 3 → 5. 창 단위 정확도 0.34는 따로 명시 |
| A2 | CTI 흐름별·단계별 정확도 | 같은 파일 `by_step` | 흐름당 run 2–7 | run | 흐름당 반폭 > 0.3 | 3 | 위와 같음 | 없음 | 부족 | 흐름별 표는 기술 통계로만. 결론에 쓰지 말 것 |
| A3 | 유선 실측 탐지율 0.688, 오경보 0.023 (R1#1) | results/cti_live_pooled/eval_wired_r90.json | 공격 창 288, 정상 창 214, **run 3** | 창(window) | 탐지 (0.632, 0.738) 반폭 0.053; 오경보 (0.010, 0.054) 반폭 0.022 | 1 | 없음(오프라인 추론) | 없음 | 부족 | 창은 run 3개에 묶여 있다. run 클러스터 부트스트랩, run ≥ 10(시나리오마다 ≥ 2) |
| A4 | Wi-Fi 경로 탐지 0.118 → 0.638 (R1#4, R2#6) | results/cti_live_pooled/eval_wifi_r92.json | 공격 창 152, 정상 창 124, **run 2(SC2, SC4)** | 창 | 탐지 (0.559, 0.710) 반폭 0.076; 오경보 0.089 (0.050, 0.152) 반폭 0.051 | 1 | 없음 | 없음 | 부족 | Wi-Fi no-MTD run ≥ 12(4 시나리오 × 3), run 클러스터 CI |
| A5 | 경보 규칙(c 0.5, K 2): 공격 전 오작동 0/8, 평균 지연 9.4 s | results/cti_live_pooled/wifi_calib_cti_live_pooled.json | test run 8 (val 8, 격자 30) | run | 0/8 → (0, 0.32) 반폭 0.16 | – | 없음. 규칙은 검증 run에서 고정(좋음) | 격자 30개(c, K) 있음 | 부족 | run ≥ 35(0건 관측 시 반폭 ≤ 0.05) 또는 "검증 확인"으로만 표기 |
| A6 | 타이밍 경쟁 모델 161/171 단계 일치 (R1#2) | results/mtd_timing/timing_model.json `validation_closed_loop` | 단계 171(ip_shuffle 94, mav_port_hop 69, web_port_hop 8) | 공격 단계(폐루프 run 안) | (0.896, 0.968) 반폭 0.036 | – | 측정 시 위상 U(0,P)·체류 U(5,20)(measure_timing.py:74,81), 계획 섞기(126–129, 시드 고정) | `a` 구간만 있음(address [0, 0.22], port [0.99, 1.0]) | 충분(전체 일치율) / 부족(보정) | 단계는 run에 묶임 → run 클러스터 CI. 보정 구간 0.75–0.99: 예측 0.87 vs 실측 0.69(n 26) — 과대 예측. 이 구간 n ≥ 100 |
| A7 | 타이밍 모델 적합 a(address 0.11, port 1.0) | 같은 파일 `fit` | 시도 12 / 12 | 타이밍 시도 | a 구간 [0, 0.22] / [0.99, 1.0] | – | 위와 같음 | 없음(시뮬레이터에 a 덮어쓰기 플래그 없음) | 부족 | 시도 ≥ 30, a 민감도(§EVAL_CRITERIA 5) |
| A8 | p_learn(정찰이 옮겨진 끝점을 배움): ip_shuffle 10/34, mav_port_hop 0/36, fullscan 11/12 | 같은 파일 `p_learn` | 34 / 36 / 12 | run | 10/34: (0.17, 0.46) 반폭 0.15; 0/36: 상한 0.096; 11/12: (0.65, 0.99) | – | 시뮬레이터에서 에피소드마다 Bernoulli(p)(multi_mtd_ppo.py:317) | 없음 | 부족 | ip_shuffle n ≥ 300(p≈0.3), 0/n 칸은 n ≥ 73. 최소한 CI 끝값으로 민감도 |
| A9 | 관찰 지연(PSK 보유자) 78/78 관찰, 중앙값 1.2 s, 최대 4.4 s (R1#6) | results/mtd_observe/observe_delay.json | 호핑 78회, **세션 1회** | 호핑 | 관찰 비율 (0.953, 1) 반폭 0.023 | – | GCS 재접속 주기 `probe_every_s` = 3.0이 지연을 결정 | 시뮬레이터에서 D = 1, 5, 10 s(v3b obs1/obs10, v3c obs5) | 충분(관찰 여부) / 부족(지연 분포) | D는 GCS 재접속 주기에 좌우된다. 재접속 주기 1/3/10 s × 세션 ≥ 3. 시뮬레이터에서 D를 고정값 대신 실측 분포에서 뽑는 옵션 필요 |
| A10 | 효과 행렬, 유선 외부자 (R1#2) | results/mtd_effect_matrix_r5.json | 칸당 유효 2–3회(104칸), 16칸은 유효 0회 | 효과 시도 | 0/3 → (0, 0.56) 반폭 0.28; 0/2 → 반폭 0.33 | – | 계획 순서 섞기(measure_mtd_effect.py:129, `--shuffle-seed 2026`); 메커니즘 내부 무작위 주소·포트(multi_mtd.py:141,153,185, **시드 없음**) | 강도 0.5/0.75는 rate_limit만 | 부족 (+ 기술 오류) | "×5 reps" 표현 정정. tool_error 행을 시뮬레이터에서 제외하거나 재측정. 결론을 정하는 칸은 n ≥ 16(0/n 상한 ≤ 0.2)–35(반폭 ≤ 0.05). 셀 값을 Beta 사후분포로 뽑는 민감도 |
| A11 | Wi-Fi 경로 효과(외부자 / 멤버 / 주소 위장); 멤버에게 ip_shuffle 무효 7/7 (R1#6) | results/mtd_wifi_path/wifi_path_v3*.json | **칸당 1** (48 + 8 + 56 + 48행) | 효과 시도 | 1회 → (0, 0.79) 반폭 0.40 | – | 위와 같음 | 없음 | 부족 | 결론을 정하는 칸(멤버: ip_shuffle, mav_port_hop, wifi_psk_rot, src_quarantine) n ≥ 16. 7/7은 서로 다른 기법 7개의 n=1 결과다. "칸당 7회"로 읽히지 않게 쓸 것 |
| A12 | 동기화 포트 호핑의 정상 GCS 비용: 유선 멤버 1/300, 미동기 300/300 (R1#7) | results/mtd_resource_costs_hop_member_raw.json | 프로브 300(호핑 칸 6 × 50) | 프로브 | 1/300 → (0.001, 0.019) 반폭 0.009 | – | 프로브 시각(150 s 창 안) | 강도 0.5/0.75/1.0 | 충분(조건부) | 칸마다 세션 1회라 프로브 간 상관 가능. 세션 ≥ 3 반복 권장 |
| A13 | Wi-Fi 멤버 GCS 접속: 호핑 없음 0/50, 동기 0/50, 미동기 50/50 | results/mtd_observe/member_hop_wifi_check.json | 조건당 50 | 프로브 | 0/50 → (0, 0.071) 반폭 0.036, 상한 0.071 | – | 없음 | 강도 1.0만 | 부족(상한 기준) | 상한 ≤ 0.05를 주장하려면 조건당 n ≥ 73. 강도 0.5/0.75 추가 |
| A14 | 자원 비용(CPU, C2 바이트, C2 공백, FC 쓰기) (R1#7) | results/mtd_resource_costs.json, _hop_member.json | 칸당 **1회**(27칸), 3회(2칸) | 60 s 측정 창 | 분산 추정 불가 | – | 측정 시점 부하 | 없음 | 부족 | 칸당 ≥ 5회, 중앙값과 IQR. 비행 마스크(C2 공백 ≥ 5 s 금지)는 1회 최대값으로 정해진다 → 반복 측정 필수 |
| A15 | PPO vs 최선 고정, 예산 스윕 v3c (R1#3, R2#4) | results/budget_sweep_v3c/{member,outsider}/price*/b*/multi_mtd_ppo_report.json | 비행 에피소드 120 = **비행 궤적 6 × 20 재생**; 시나리오 4 | 에피소드(실제 독립 단위는 궤적 6) | 0.275: (0.203, 0.361) 반폭 0.079; 0.017: 반폭 0.027 | 10 (price0.1, obs5는 진행 중 5–6) | 학습 run 추출(295), 위상·학습여부·정찰지연(314–319), 기본 성공(345), 정지(370), 재시도(202), 행동 샘플(454), 미니배치(499). 학습은 `env.rng.seed(s)`·`torch.manual_seed(s)`로 재현 가능. 평가는 부분 CRN(§1-2) | 가격 0 / 0.05 (0.1 진행 중), 관찰 지연 1/5/10 s, 예산 0.25–1.0 | 부족 | §1-1, 1-2, 1-5. 교차 적합(cross-fitting)으로 비행 궤적 20개 전부 test, 셀당 비행 에피소드 ≥ 400, 진짜 CRN, 궤적 클러스터 부트스트랩 |
| A16 | v3c 1차 결과 숫자: 멤버 p0.05 PPO 0.275 = 고정 0.275(예산 0.25–0.75), 예산 1.0 고정 0.0 vs PPO 0.275(0:33, p = 2.3e-10); 외부자 고정 0.0 vs PPO 0.017–0.033(0:2, 0:4) | 위와 같음 | 위와 같음 | 위와 같음 | 위와 같음 | 10 | 위와 같음 | 가격 0이면 결론 바뀜(§1-5) | 부족 | 예산 0.5/0.75/1.0 외부자 결과가 완전히 같다(예산이 묶이지 않음) — 독립 증거 3개로 세지 말 것 |
| A17 | v3b 멤버·외부자 칸 | results/budget_sweep_v3b/{member,outsider} | – | – | – | 10 | 시뮬레이터가 재활성화를 이동으로 셈(`--move-model apply`) | – | **무효** | v3c로 대체(OVERNIGHT_LOG 81–82행) |
| A18 | v3b 관찰 지연 1 s / 10 s 칸: 모든 정책 침해 1.0(1 s), PPO 0.81–0.84 vs 고정 0.44–0.78(10 s) (R1#6) | results/budget_sweep_v3b/member_obs1, member_obs10 | 비행 120 = 궤적 6 × 20 | 에피소드 | 1.0: 하한 0.969; 0.825: 반폭 0.068 | 10 | 위와 같음 | D = 1, 5, 10 | 부족(1 s는 극단값이라 경계적으로 충분) | A15와 같은 재설계. D 격자를 실측 분포(0.5–4.4 s) 쪽으로 촘촘히 |
| A19 | CTI의 가치: PPO(CTI 있음) vs PPO(CTI 없음, `--obs-mask cti`) (R1#3) | 사전 등록 OVERNIGHT_LOG 86–92행, 출력 예정 results/attacker_levels_v1 | 0 | – | – | – | – | – | **미실행** | 같은 분할·같은 CRN·같은 시드 목록으로 두 팔을 학습, 짝 비교 |
| A20 | 공격자 수준 A1/A2/A3 × 4개 팔 (R1#6) | 같은 등록, results/attacker_levels_v1 | 0 | – | – | – | A2 재시도 난수(202행) | `--retries` 플래그 있음 | **미실행** | A3는 시나리오 하나의 test run만 써서 n이 작다(§1-7). A3는 교차 적합 후 시나리오당 비행 궤적 5개 × 재생 ≥ 80 |
| A21 | 예전 공격자 비교(attacker_compare*.json) | results/attacker_compare, _h120 | – | – | – | – | 예전 정지 모델(타이밍·입장·관찰 지연 없음) | h 120 | 탐색용 | 논문 근거로 쓰지 말 것(OVERNIGHT_LOG 89행) |
| A22 | 폐루프 방어(테스트베드) (R1#1) | data/mtd_closed_loop/*/meta.json | 정책×시나리오 칸당 1–4: 유선 비행 r90대 PPO 0/6, static_all 0/3, threshold 2/6, none 6/6; Wi-Fi 멤버 비행 r9x PPO 7/16, static_all 4/12, threshold 4/12, none 8/8; r141–143(진행 중) 칸당 1–2 | 폐루프 run | 7/16: (0.231, 0.668) 반폭 0.22; 0/6: 상한 0.39 | 정책은 각 스윕의 선택 시드 1개 | 공격 단계 지속 U(15,30)·속도 ×U(0.5,1.5)·체류 U(5,20)(scenario_runner.py:79,80,133; closed_loop `--seed`+7로 시드), 주소·포트 선택(multi_mtd.py:141,153,185, 시드 없음), 네트워크 타이밍 | 없음 | 부족 → 검증 확인으로만 | r96의 PPO는 v3c 이전 시뮬레이터의 정책이다. 정책 버전별로 따로 세야 한다. r97–101 방어 팔, r121/131은 무효 |
| A23 | 정찰 시간 h = 85.6 s | results/recon_versions/h_recon_v2.json (`--rediscover-from`) | 실측 run(파일 안 n 확인 필요) | run | 미계산 | – | 없음 | h 43 / 86 / 120의 예전 실행 | 부족 | p5–p95 범위로 민감도 |
| A24 | C2 공백 < FS_GCS_TIMEOUT 5 s 강제 마스크 (R1#7) | mtd_resource_costs*.json `c2_gap_s`, tifs/config.py:53 | 칸당 1 | 60 s 창 | – | – | – | 없음 | 부족 | 반복 측정. DVD 기본 FS_GCS_ENABLE=0이라는 감사 지적도 함께 서술 |
| A25 | 보상/가격 설계(CMDP, 가격 p = 0.05) (R1#5) | budget_sweep_v3c price0 / price0.05 / price0.1 | 위 A15와 같음 | – | – | 10 / 5–6 | – | p ∈ {0, 0.05, 0.1} | 부족 | p 격자 확대와 뒤집힘 보고(§1-5) |

## 3. 우연에 기대는 코드 지점

경로는 `dvd_lite/dvd_attacks_lpc/` 기준. "시드"는 재현 가능 여부, "CRN"은 팔(arm) 사이 정렬 여부다.

### 3.1 시뮬레이터·학습 (mtd/multi_mtd_ppo.py)

| 행 | 무엇 | 시드 | 팔 사이 정렬 | 메모 |
|---|---|---|---|---|
| 142, 149 | 학습/test 분할의 run 섞기 | seed 0 고정(169행) | 모든 팔 같음 | 분할이 하나뿐. 결과가 이 분할에 의존 |
| 826 | 검증 run 분할 `split_runs(..., seed=1)` | 고정 | 같음 | 위와 같음 |
| 161 | `TraceEnv.rng` 생성 | seed 0 | – | |
| 295 | 학습 에피소드의 run 무작위 추출 | `env.rng.seed(s)`(925) | – | 학습 데이터 순서 |
| 314 | 메커니즘별 이동 위상 u ~ U(0,1) | 에피소드 재시드 | 정렬됨(reset 첫 난수) | 타이밍 모델 |
| 317 | 정찰이 이동 끝점을 배웠는가 ~ Bernoulli(p_learn) | 재시드 | 정렬됨 | |
| 319 | 전체 스캔 추가 정찰 시간, 실측 27개 표본에서 추출 | 재시드 | 정렬됨 | |
| 345 | 기법 기본 성공 ~ Bernoulli(base) | 재시드 | **정렬 안 됨** | 앞선 정지 난수 수가 정책마다 다름 |
| 370 | 메커니즘 정지 판정 | 재시드 | **정렬 안 됨** | 켜진 메커니즘에서만 소비 |
| 377 | until_end 종료 시 정지 판정 | 재시드 | **정렬 안 됨** | |
| 202 | A2 재시도 성공 판정 | 재시드 | **정렬 안 됨** | |
| 434 | `torch.manual_seed(seed)` | 시드 = 0..seeds-1 | – | 시드 목록을 지정하는 플래그 없음 |
| 454 | 학습 중 행동 샘플 | torch 시드 | – | |
| 499 | PPO 미니배치 순서 `torch.randperm` | torch 시드 | – | |
| 476–485 | dual_det_every 측정 시 rng 상태 저장/복원 | – | – | 학습 난수 흐름을 보존(좋음) |
| 520, 524 | 평가 재시드 `seed*100003 + ri*1009 + rep` | 123 고정 | 부분 CRN | 진짜 CRN은 난수 표가 필요 |
| 669 | 확률적 정책 평가의 행동 샘플 | **시드 없음(torch 전역)** | 정렬 안 됨 | `breach_stochastic` 보고값이 재현 불가 |
| 688–689 | 짝 비교 부트스트랩 | seed 0 | – | 에피소드 단위 부트스트랩(궤적 클러스터 아님) |
| 881–884 | 넓은 고정 탐색의 무작위 벡터 | seed 0 | – | `--static-check search`만 |

동점 처리(무작위는 아니지만 임의적인 결정):

| 행 | 무엇 | 현재 규칙 | 기록 여부 |
|---|---|---|---|
| 590, 897 | 최선 고정 탐색에서 같은 침해율 후보 | 먼저 나온 (메커니즘 순서, 낮은 강도) 후보 유지 | 없음 |
| 957, 961 | 배치 시드 선택 | (선택 침해율, 시드 번호) 정렬, 짝수면 아래 중앙값 | 규칙 문자열만. 동점 수 기록 없음 |
| 623, 625 | 결정적 디코딩 argmax | numpy argmax → 첫 번째 강도 | 없음 |
| 641 | 예산 투영에서 초과 자원 선택 | argmax → 첫 번째 | 없음 |
| 987 | A3 최선 응답 시나리오 | `max(sorted(...))` → 이름순 첫 번째 | 없음 |

### 3.2 다른 시뮬레이터·하네스

| 파일:행 | 무엇 | 시드 |
|---|---|---|
| mtd/attacker_env.py:67 | 에피소드별 난수 표(MAX_ATTEMPTS × SLOTS) | 진짜 CRN. v3c 경로에서는 안 씀 |
| mtd/attacker_env.py:98, 101 | 에피소드 시드 | 고정 |
| mtd/closed_loop.py:144 | `rng = random.Random(a.seed)` | 정의만 됨(사용처 확인 필요) |
| mtd/closed_loop.py:202 | 공격자 난수 `Random(seed + 7)` | `--seed` 기본 0. 큐가 rep마다 다른 seed를 주는지 확인 필요 |
| mtd/closed_loop.py:258, 274–276 | CTI 최상위 클래스 `max(pt, key=pt.get)` | 동점 시 dict 순서 |
| tifs/scenario_runner.py:79 | 단계 지속 시간 U(15, 30) s | 폐루프 seed |
| tifs/scenario_runner.py:80 | 공격 속도 × U(0.5, 1.5) | 폐루프 seed |
| tifs/scenario_runner.py:133 | 단계 사이 체류 U(5, 20) s | 폐루프 seed |
| mtd_internal/multi_mtd.py:141 | ip_shuffle 새 주소 10.13.0.100–199 | **시드 없음** |
| mtd_internal/multi_mtd.py:153 | ip_shuffle Wi-Fi 별칭 192.168.13.150–199 | **시드 없음**(별칭 주소 결함의 무대) |
| mtd_internal/multi_mtd.py:185 | 비동기 포트 호핑 포트 20000–60000 | **시드 없음**(HOP_SCHEDULE 꺼졌을 때만) |
| tifs/hop.py:33 | 호핑 키 32바이트 | 의도된 비밀 난수(정상) |
| mtd_internal/dvd_internal_mtd.py:76, 117, 129 | 끝점·PSK·채널 선택 | **시드 없음** |
| mtd_internal/dvd_internal_mtd.py:149–150 | 안전 파라미터 비율 | 시드 있음 |
| mtd_internal/measure_mtd_effect.py:129 | 측정 블록 순서 섞기 | `--shuffle-seed`(2026) |
| mtd_internal/measure_timing.py:74 | 이동 위상 U(0, P) | `--seed` |
| mtd_internal/measure_timing.py:81 | 체류 U(5, 20) | `--seed` |
| mtd_internal/measure_timing.py:126–129 | 계획 순서 섞기 | `--seed` |
| mtd_internal/measure_countermoves.py:47, 122, 125 | 빈 포트 선택, 계획 섞기 | `--seed` |
| mtd_internal/measure_recon_versions.py:109 | 계획 섞기 | `--seed` |
| scenarios/dvd_scenario_runner.py:199, 201 | 공격 순서 섞기, 지속 시간 선택 | **시드 없음**(구버전 러너) |

### 3.3 CTI 데이터·학습

| 파일:행 | 무엇 | 시드 |
|---|---|---|
| cti/collect_flows.py:120, 131 | 수집 순서 섞기, run별 난수 | `--seed` |
| cti/collect_campaigns.py:65, 73 | 같음 | `--seed` |
| cti/collect_dvd_dataset.py:79 | 수집 순서 섞기 | `--seed` |
| cti/export_ppo_pred.py:66, 69 | 보정 run / 조기종료 run 추출 | 100+f, 200+10f+seed |
| cti/flow40_eval_v2.py:87, 91, 101 | 같음 + 가중치 초기화 | 고정 |
| cti/train_live_cti.py:47, 50 | 보정 / 조기종료 run 추출 | 고정 |
| cti/flow39_models.py:120, 136–137 | 미니배치 섞기, 초기화 | seed |
| cti/flow39_eval.py:221, 227, 261 | 평가 창 표본 추출 | seed |
| cti/augment_flows.py:63–110, cti/flow39_data.py:43–82 | 증강 흐름 합성(무작위 조각·길이) | seed. 현재 주 결과는 실측 run만 씀 |
| tools/effect_analysis.py:380, 395 | 효과 부트스트랩 | seed |

## 4. 요약 판정

- 충분: A1(경계), A6(전체 일치율), A9(관찰 여부), A12(조건부).
- 부족: A2–A5, A7, A8, A10, A11, A13–A16, A18, A22–A25.
- 무효: A17(v3b 멤버·외부자). validity board의 다른 invalid 항목도 그대로 무효.
- 미실행: A19(CTI 가치), A20(공격자 수준).

## 5. 실행 계획 (우선순위)

계산량 단위: 시드-셀(PPO 시드 1개를 셀 1개에서 학습·평가) ≈ 4.7분(v3c hist 파일 시각 간격 4.3–4.9분). 머신 코어 32개, v3c는 프로세스 약 20개를 동시에 돌렸다. 테스트베드 효과 시도 1회 ≈ 105 s(r5 벽시계), 폐루프 run 1회 ≈ 3분(q450 로그).

1. **R1#3 — PPO vs 고정 vs CTI 가치 (최우선).**
   코드: 교차 적합 분할, 진짜 CRN 난수 표, tool_error 제외(EVAL_CRITERIA §2, §8의 누락 플래그). 약 0.5일.
   실행: 멤버·외부자 × 예산 4 × 가격 0.05 = 8셀, 5 fold × 10 시드 × 2 팔(CTI 있음/없음) = 800 시드-셀 ≈ 63 코어-시간 ≈ 병렬 20개로 3.2시간.
   공격자 수준(A1–A3)은 평가만 추가(시드-셀당 수 분 이내).
2. **R1#2 — 상수와 확률의 근거.**
   효과 행렬: 등록된 5회를 채운다(빠진 286회 ≈ 8.4시간 테스트베드). 결론을 정하는 칸(멤버: ip_shuffle, mav_port_hop, web_port_hop, wifi_psk_rot, src_quarantine × 멤버 경로 기법 7개 ≈ 35칸)은 n = 16까지(칸당 약 13.5회 추가, ≈ 470회 ≈ 14시간).
   자원 비용 칸당 5회(33칸 × 4회 추가 × 60–150 s ≈ 3–5시간).
   시뮬레이터 민감도(Morris + 한 번에 하나씩): EVAL_CRITERIA §5. 평가만 하는 Morris 260점 ≈ 4–8 코어-시간, 재학습 OAT ≈ 30 코어-시간.
3. **R1#6 — 공격자 현실성.** 관찰 지연: GCS 재접속 주기 1/3/10 s × 세션 3회 ≈ 1.5시간 테스트베드. 시뮬레이터는 실측 지연 분포에서 뽑는 옵션으로 다시 평가(1번의 멤버 셀 재사용, 평가만). A1–A3은 1번에 포함.
4. **R2#4 — 통계.** 위 1–3의 결과를 EVAL_CRITERIA의 보고 형식(궤적 클러스터 CI, 시드 중앙값·IQR, McNemar, 뒤집힘 표)으로 낸다. 추가 계산 없음. 대시보드의 "×5 reps" 문구 정정.
5. R1#4 / R2#6 — CTI 실측 평가 run 확대: 유선 no-MTD run 7회 추가(≥ 10), Wi-Fi no-MTD run 10회 추가(≥ 12), 각 ≈ 3–5분 → 약 1.5시간.
6. R1#1 — 폐루프: 검증 확인으로 선언(EVAL_CRITERIA §3). 정책 4개 × 시나리오 4 × 3회 = 48 run ≈ 2.4시간. none vs 방어 팔의 차이 주장은 팔당 12 run(Fisher 검정력 0.80, 1.0 vs 0.5 가정)에서만.
7. R1#7 — Wi-Fi 멤버 GCS 접속 칸당 73 프로브, 강도 0.5/0.75 추가(≈ 30분).

> 2026-12-17 17:10 KST 정정: finding 4의 조치(tool_error 전부 제외)는 지나쳤다. 기존 tool_error 48행은 모두 MTD가 켜진 칸의 소켓 거절·경로 없음이라 메커니즘의 효과다. EVAL_CRITERIA §11.6의 규칙으로 고쳤다.
