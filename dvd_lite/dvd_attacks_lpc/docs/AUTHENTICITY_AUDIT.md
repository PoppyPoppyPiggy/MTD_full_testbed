# Authenticity audit: e2e_20261217 (읽기 전용 점검, 2026-12-23)

범위: `L = ~/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc`, `RUN = ~/tifs/e2e/e2e_20261217`. 파일은 하나도 고치지 않았다. 재계산은 모두
scratchpad의 `audit_*.py`(읽기 전용, `nice`, 각 15초 안팎)로 했다. 실행 중인 s13 측정과 docker·테스트베드는 건드리지 않았다.

## 1. 요약

**지어낸 숫자는 찾지 못했다.** 보고된 핵심 수치(폐루프 2의 102/130 대 101/130, McNemar p = 1.0, PPO 격자 표, CTI 0.919/0.982)는
모두 원 파일에서 다시 계산하면 그대로 나온다. 폐루프 run은 280개 모두 meta.json이 있고, 계획 130블록이 빠짐없이 들어 있다.
테스트베드 장애로 따로 둔 run의 결과는 다시 돌린 run과 같아서, 결과를 보고 고른 흔적도 없다.

**그러나 시뮬레이터에서 보이는 "PPO 이점"은 측정 아티팩트에서 나온다(심각, 문서에 없음).** Wi-Fi 효과 행렬에서
`waypoint_inject` 칸 5개(rate_limit, src_quarantine, mav_decoy, ip_shuffle, wifi_chan_hop)는 정지 확률이 1.0으로 들어가 있다.
그런데 이 메커니즘들이 공격을 막은 것이 아니다. 측정 하네스가 칸 사이에 임무를 되돌리지 않았다. 그래서 첫 "MTD 없음" 칸이 임무를 60개에서
3개로 바꾼 뒤에는, 같은 3개를 다시 넣어도 `mission_count`가 3→3으로 남았다. 판정 규칙이 이것을 "기체 상태 변화 없음 = 실패"로 셌다.
도구 로그는 모든 칸에서 `connected: true, items_sent: 3`로 같다.

저장된 fold-0 정책을 다시 재생하면서(학습 없음) 이 다섯 칸만 0으로 바꿔 봤다. 결과는 아래와 같다.
- 등록 시뮬레이터, fold-0 A2: CTI+PPO **0.523 → 0.615**, 최선 고정 0.635(그대로).
- 폐루프 2 흐름의 비행 run: PPO **0.815 → 1.000**, 최선 고정 1.000.
- 수정 시뮬레이터(SIM_FIDELITY_FIXES): PPO − 고정 **−0.163 → −0.030**. §13 판정 기준(|차이| ≤ 0.05) 안에 든다.

즉 시뮬레이터의 PPO 우위는 거의 전부 이 아티팩트 칸에서 나오고, 테스트베드의 동률(102 대 101)과 어긋나지 않는다. 문서들
(SIM_REAL_GAP_A2, SIM_FIDELITY_FIXES §7, EVAL_CRITERIA §13)은 이 칸을 의심하지만 원인을 "지상·강도 1.0·미끼 접촉"으로 적었다. 실제 원인인
임무 이월은 적혀 있지 않다. 지금 돌고 있는 §13 재측정은 rate_limit 칸 하나만 다시 잰다. 같은 결함이 있는 나머지 네 칸은 그대로 남는다.

그 밖에 의심스러운 점은 다음과 같다(주의).
- Wi-Fi 하네스의 link_flood는 폐기된 v2 규칙으로 판정됐다.
- flight_termination 칸은 다른 공격자 입장(외부자)과 지상 맥락의 유선 행렬에서 빌려 왔다.
- KeyError를 "달성 안 됨"으로 바꾸는 측정 코드가 3곳 있다.
- HTML 안에 손으로 친 숫자가 있다.
- CTI 0.919라는 숫자의 정의(마지막 창, 어느 모델인지)가 붙어 있지 않다.

## 2. 핵심 수치 추적

| 수치 | 파일 | 스크립트 | 재현 | 비고 |
|---|---|---|---|---|
| CTI 흐름 식별 0.919 | 손으로 친 값: `L/tools/closed_loop_evidence_html.py:347`. 계산 근거: `RUN/results/flow40_eval_v2/ppo_pred_hier_pooled.csv` | 0.919를 계산하는 스크립트는 없다(HTML 문자열). CSV는 cti_export 단계가 만든다 | **예**: 0.9189 (148 run, 마지막 공격 창의 흐름 top-1) | 창 단위 흐름 정확도는 **0.336**이다. `report.html`의 CTI 표에서 0.919는 gru_hier(비풀링, 온도 보정)의 마지막 창 값 0.9188이고, 배포 모델(풀링 tcn_hier)과는 다른 모델인데 숫자가 우연히 같다. 출처·정의를 적어야 한다 |
| CTI 기법 0.982 | 같은 HTML:347 / 같은 CSV | 없음 | **예**: 공격 창 11,096개의 기법 정확도 0.9822 | 모든 창 기준이면 0.988. 연구 보고서의 tcn_hier pos_acc는 0.987(비풀링) |
| ECE 0.057 | `L/tools/dashboard_content.json:205,207,247` (손으로 침) ← `RUN/results/flow40_eval_v2/report.md` | `cti/flow40_eval_v2.py`(2026-12-16 실행, RUN에 복사) | **예** (tcn_hier, 등온 보정, n = 15) | **다른 모델이다**: 배포 모델이 아닌 비풀링 연구 모델이다. 배포 풀링 모델의 OOF에서 내가 15구간으로 계산한 값은 마지막 창 흐름 ECE 0.052, 공격 창 전체 0.062, 기법 0.005다. 0.919와 0.057을 한 문장에 쓰면 두 모델의 값을 섞는 것이다 |
| 효과 행렬 | `RUN/results/mtd_wifi_path/effect_for_ppo.json` | `mtd_internal/measure_wifi_path.py` → `tools/effect_fallback.py` → `mtd/multi_mtd_ppo.py:118-152` | **예** (정지 확률 S를 다시 계산하면 같다) | 80칸: n = 3 60칸, n = 2 20칸(waypoint_inject, link_flood, flight_termination). 행 220개 = Wi-Fi 200(지상·무장 해제 하네스, `context` 키 없음) + 유선 대체 20(flight_termination, `context` flight 15 / ground 5). `fallback` = flight_termination 1개 기법, Wi-Fi 행 16개를 빼고 유선 20개를 넣음. "막힘"으로 쓴 tool_error는 Wi-Fi 38 + 유선 5. 값은 모두 0 또는 1이다(결정적). **waypoint_inject 5칸은 무효**(§3 심각 1) |
| 폐루프 2: CTI+PPO 102/130 대 최선 고정 101/130 | `RUN/results/closed_loop_a2/closed_loop_a2_stats.json` | `tools/closed_loop_a2_stats.py` | **예**: meta.json 280개에서 독립 재계산 | 임계값 20/20. 불일치 블록 23 대 22, 정확 McNemar p = 1.0(2·binom.cdf가 1을 넘어 1로 잘림, 맞음). 임계값 비교 0 대 4. 계획 130블록 모두 있음, 중복 0, valid 280/280, `objective_reached` = 마지막 단계 `achieved`(280/280 일치) |
| 시뮬레이터 일치 구간(sim 0.523 / 0.635) | `closed_loop_a2_stats.py:23` (상수) | 같은 스크립트 | **예**: `sim_real_gap_a2.json`의 재생 값 0.5231 / 0.6346과 같다 | 사전 등록 상수(§12.3). 단, 그 예측 자체가 아티팩트 칸에 기대고 있다 |
| 검정력 0.80 (ψ 0.196, δ 0.112) | `closed_loop_a2_stats.py:24` (상수) | `tools/mcnemar_power.py` | 계산은 맞다 | ψ는 시뮬레이터 불일치에서 왔고, 그 불일치는 아티팩트에서 나왔다(§3 주의 8) |
| A1–A3 시뮬레이터 표(예: 멤버 b0.5 A2 CTI+PPO 0.566 대 고정 0.713, −0.147) | `L/docs/PPO_GRID_STATS_e2e_20261217.md` = `RUN/results/ppo_grid_stats.md` (sha256 같음) | `tools/ppo_grid_stats.py` ← `RUN/results/ppo/main/*/*/p0/b*/f*/multi_mtd_ppo_report.json` | **예**: 멤버 b0.5 A1/A2/A3 다섯 팔을 독립 코드로 다시 모아 같은 값이 나왔다 | 표는 스크립트가 만든 것이다(손으로 치지 않음). 다만 입력 효과 행렬이 아티팩트를 담고 있다. fold 0 재생에서 아티팩트를 빼면 A2 우위가 사라진다(§1) |
| 폐루프 1: 12/12, 2/12, 1/12, 0/12 | `RUN/results/closed_loop_stats.json` | `tools/closed_loop_stats.py` | **예**(파일 값과 같다) | `closed_loop_evidence_html.py:344`에는 손으로 쳐 있다 |

## 3. 발견 목록

### 심각

**1. waypoint_inject 효과 칸 5개는 측정 아티팩트다 (문서에 없음).**
- 데이터: `effect_for_ppo.json` rows. `none × waypoint_inject` 2회는 `fc_before.mission_count 60 → fc_after 3`이고 achieved = True다.
  그 뒤 모든 칸은 `fc_before 3 → fc_after 3`이라 `vehicle_changed = False`, achieved = False가 된다. 그런데 rate_limit, src_quarantine,
  mav_decoy, ip_shuffle, wifi_chan_hop의 도구 로그는 `{"connected": true, "items_sent": 3, "ack": 0}`로 "MTD 없음" 칸과 같다
  ("MTD 없음"도 ack 0이다). 진짜로 막힌 것은 mav_port_hop(Connection refused)과 wifi_psk_rot(No route to host)뿐이다.
- 원인 코드:
  - `L/mtd_internal/measure_wifi_path.py:49, 80-82`: 공격 전후 `fc_state()`를 비교하는데 임무를 되돌리지 않는다.
  - `measure_wifi_path.py:130-131`: `prepare("ground")`를 6칸마다만 부르고, 그것으로도 임무가 복원되지 않는다. 복원되지 않는 것은
    rep 1·2 기록에서 확인했다(prepare 뒤에도 3).
  - `tifs/attacks/success.py:44-45`: 판정은 `vehicle_changed`(모드·시동·임무 수만 비교)로 한다. 같은 개수의 임무를 다시 넣으면 구별하지 못한다.
- 영향:
  - 시뮬레이터는 레벨 1.0 칸의 값을 모든 레벨에 쓴다(`multi_mtd_ppo.py:422-426`). 그래서 이 칸들은 PPO 학습, 시뮬레이터 A1–A3 표,
    폐루프 2 사전 검정력, sim–real 분석 모두에 들어갔다.
  - 재생으로 확인한 결과(학습 없음, `audit_n.py`, fold-0 정책 seed 2)는 아래와 같다.

    | 모델 | 정책 | 원래 | 다섯 칸 = 0 |
    |---|---|---|---|
    | 등록, fold-0 test A2 | CTI+PPO | 0.523 | 0.615 |
    | 등록, fold-0 test A2 | 고정 | 0.635 | 0.635 |
    | 등록, 폐루프 2 흐름 비행 | CTI+PPO | 0.815 | 1.000 |
    | 등록, 폐루프 2 흐름 비행 | 고정 | 1.000 | 1.000 |
    | 수정, 마지막 단계 규칙 | CTI+PPO | 0.569 | 0.702 |
    | 수정, 마지막 단계 규칙 | 고정 | 0.731 | 0.731 |

  - 폐루프(테스트베드)는 영향을 받지 않는다. run마다 새 SITL이라 SC1 마지막 단계는 60→3이었다(48 run 중 38번 도달·변경).
- 문서와의 관계: `SIM_REAL_GAP_A2.md:33,96` ("PPO의 시뮬레이터 이점 전부가 mav_decoy의 waypoint_inject 차단"),
  `SIM_FIDELITY_FIXES.md:130-141`, `EVAL_CRITERIA.md:331-376`(§13)은 이 칸을 의심한다. 하지만 원인을 "지상·강도 1.0·2회"로 적고 임무 이월은
  적지 않았다. §13은 rate_limit만 다시 재므로 decoy·quarantine·ip_shuffle·chan_hop 칸은 그대로 남는다.
- 권고: 원고와 대시보드의 "시뮬레이터에서 CTI+PPO가 고정보다 낫다"는 문장을 보류한다. 다섯 칸 모두 비행(새 SITL) 조건에서 다시 잰다.
  측정마다 임무를 초기화하거나 임무 내용 해시를 판정에 넣는다. 그 뒤 새로 사전 등록하고 재학습한다.

### 주의

**2. Wi-Fi 하네스의 link_flood가 폐기된 v2 규칙으로 판정됐다 (문서에 없음).**
- `success.py:52-55`: `c2_gap_attack_s`가 없으면 v2 규칙(`msgs > 0`)으로 판정한다. `measure_wifi_path.py:84-86`은 battery_spoof의
  `forged_at_gcs`만 채우고 link_flood의 C2 간격은 채우지 않는다.
- 그 결과 MTD 없음 칸 포함 link_flood 16행 모두에서 GCS 최대 간격이 1.003–1.004 s(손상 없음)인데도 achieved = True다.
  OVERNIGHT_LOG 22:45는 바로 이 규칙을 "구조적 오류"로 보고 v3 규칙(간격 ≥ 2 s)으로 바꿨다. v3 규칙이면 기준값이 0이 되어
  flight_termination처럼 정보가 없는 칸이 된다.
- 영향: 시뮬레이터의 SC5·F02 흐름(폐루프에는 없음).

**3. flight_termination 대체 칸을 다른 입장·다른 맥락의 행렬에서 빌려 왔다 (경로만 문서화).**
- `tools/effect_fallback.py:25-27`이 유선 `mtd_effect_matrix_r5.json`의 행을 가져온다. 그 유선 공격자는 허용 목록 밖(외부자)이다.
  src_quarantine은 attack_timeout, mav_decoy는 기만, ip_shuffle은 refused였다. 그래서 멤버 시뮬레이터에서 이 세 메커니즘의 S가
  flight_termination에서만 1.0이다. 다른 모든 기법에서는 멤버에게 0이다.
- wifi_psk_rot·wifi_chan_hop 행은 `context: ground`다. OVERNIGHT_LOG 22:45가 "지상에는 종료할 것이 없어서 생긴 맥락 아티팩트"라고 지적한
  바로 그 행이다.
- §11.7(`EVAL_CRITERIA.md:279-282`)은 "유선 경로 값"이라고만 적고 입장·맥락 불일치는 적지 않았다. 영향: SC3·F13 흐름(시뮬레이터만).

**4. KeyError가 "달성 안 됨"으로 바뀐다.**
- 위치: `measure_wifi_path.py:100-103`, `mtd_internal/measure_flight_cell.py:84-87`(지금 도는 s13), `mtd_internal/measure_timing.py:104-105`.
- `success.py:10-11, 58-59`의 원칙("조용한 기본값이 battery_spoof를 늘 실패로 만들었다")과 반대다. 행에 표시도 남기지 않는다.
- 현재 `effect_for_ppo.json`에서 이 경로로 들어간 행은 **0개**다(재계산으로 확인). s13 결과에서는 waypoint_inject 로그에 `connected` 키가
  늘 있어서 가능성이 낮지만, 끝난 뒤 확인해야 한다.

**5. HTML 생성기에 손으로 친 수치가 있다.**
- `tools/closed_loop_evidence_html.py` 191-205행(1.000, 0.815, 48.6, 0.63, 0/280, 20/20), 344-347행(12/12…, 0.566/0.713/−0.147,
  0.919/0.982), 387행(0.523/0.635).
- 지금은 결과 파일과 모두 맞지만 파일에 묶여 있지 않다. 결과가 바뀌면 낡은 값이 남는다.
- 0.919/0.982는 정의(마지막 창, 풀링 OOF)가 적혀 있지 않고, report.html의 다른 모델 값과 숫자가 같아 오해할 수 있다.

**6. 레벨 외삽.**
- `multi_mtd_ppo.py:422-426`: 움직이지 않는 메커니즘은 1.0에서만 쟀는데 모든 레벨에 같은 S를 쓴다. 예를 들어 rate_limit 0.5에도 1.0 칸 값이 들어간다.
- SIM_FIDELITY §7과 §13이 rate_limit에 대해서만 지적한다.

**7. 효과 칸의 표본이 작고 결과가 결정적이다.**
- 칸마다 n = 2–3이고 값은 0/1뿐이다. 그래서 "정지 확률"은 사실상 0/1 표시다. §11.3에 n은 적혀 있다. 1번처럼 칸 하나의 오류가 결론 전체를 움직인다.

**8. 폐루프 2 검정력의 가정이 부풀려졌다.**
- §12.3의 ψ = 0.196 / 0.266은 시뮬레이터 불일치에서 왔다. 1번 아티팩트를 빼면 fold-0 우위가 사라지므로, "검정력 0.80"은 부풀려진 효과
  크기를 가정한 값이다.
- 결과 해석("검정력 부족이 아니라 시뮬레이터 효과가 가짜였을 가능성")에 반영해야 한다.

**9. PPO가 실패한 fold에서는 기준 팔도 빠진다.**
- `ppo_grid_stats.py:95-97`: 선택 정책이 없는 fold는 `continue`라서 no MTD·고정·임계값 팔도 그 fold에서 빠진다.
  예: 멤버 b0.25는 2/5 fold만 남는다.
- docstring은 "that arm"만 뺀다고 적었다. 주 셀(멤버 b0.5)은 5/5 fold라 영향이 없다.

### 문서화 필요

10. `static_all`은 이름과 달리 최선 고정 벡터다. `s12_closed_loop_a2_shard.sh:91`이 `--on-levels $SV`를 넘기고, 실제 값은 mav_port_hop 0.75 + web_port_hop 0.5(130/130 run에서 확인)다.
    보고서는 "best static"으로 바르게 표시한다. 한편 ppo·none 팔의 meta에는 `on_levels`가 전부 1.0(쓰이지 않는 기본값)으로 기록돼 있어서
    meta만 읽으면 오해한다.
11. `closed_loop_a2_stats.py:23-24`의 `SIM_F0_A2`와 `PSI`는 손으로 친 상수다. 사전 등록 값이고 재생으로 확인되지만 파일에서 읽는 편이 낫다.
12. 자원 비용의 맥락을 빌려 쓴다. `multi_mtd_ppo.py:103-106`에서 네트워크 메커니즘은 비행에서만, Wi-Fi 메커니즘은 지상에서만 쟀고 서로
    빌려 쓴다(보고서의 `measured_in_context`에 기록). 호핑 외 비용 칸은 n = 1이다(§11.9에 문서화).
13. Wi-Fi 효과 행렬 전체를 지상(무장 해제) 하네스에서 재고 비행 에피소드에 쓴다. §11.7에 일반적으로 적혀 있다.
14. CTI 연구표(`flow40_eval_v2/report.*`)는 2026-12-16 비풀링 실행을 복사한 것이고, 배포 모델은 e2e에서 다시 학습한 풀링 tcn_hier다.
    §11.2와 `status_cti.json`("copied with provenance")에 적혀 있다. 원고의 CTI 수치는 어느 쪽인지 밝혀야 한다.
15. CTI 학습에는 증강 흐름(단일 기법 run을 이어 붙인 것)을 쓴다. 평가는 실측 캠페인 run만으로 한다. 단일 run과 캠페인 run은 서로 다른 run이다
    (`cti/flow39_data.py:32-33`, `flow40_eval_v2.py:81-93`). 누설은 없고 문서화돼 있다.
16. 침해 판정이 다르다. 시뮬레이터는 모든 단계 성공, 테스트베드는 마지막 단계다. SIM_REAL_GAP과 SIM_FIDELITY에 문서화됐다.
17. `tifs/scenario_runner.py:142`의 `if True:`는 남은 흔적이다. 동작에는 영향이 없다.
18. effect 파일과 CTI 출처 기록의 `"dirty": true`. 커밋되지 않은 작업 트리에서 만든 결과라 커밋만으로는 정확히 재현할 수 없다.

### 문제 없음 확인

- **폐루프 2 재계산**: meta.json 280개에서 102/130, 101/130, 20/20, 불일치 23/22, p = 1.0, 임계값 비교 0/4가 나온다. 계획 블록 130개 전부,
  중복 0, valid 280. `objective_reached`가 마지막 단계 `achieved`와 280/280 같다.
- **공통 난수(CRN)**: 130블록 모두 팔 사이의 단계 시간·속도·대기 값이 같다. 블록끼리는 130개가 모두 다르다(seed가 실제로 바뀐다).
  문서화돼 있다(`scenario_runner.py:96-97`, `EVAL_CRITERIA §12.1`, 시뮬레이터 `multi_mtd_ppo.py:246-252`).
- **따로 둔 run**: testbed_fault 3개(r412 고정 미도달, r413·r414 PPO 도달)와 hwsim 장애 중 meta가 있는 2개의 결과가 다시 돌린 run과 같다.
  결과를 보고 뺀 흔적이 없다. 규칙은 결과를 보기 전에 적혀 있다(`OVERNIGHT_LOG.md:145-147`).
- **"막힘" 규칙**(`multi_mtd_ppo.py:112-132`): 43행 모두 mav_port_hop·ip_shuffle(Connection refused)이나 wifi_psk_rot(No route to host)
  아래의 소켓 오류다. "MTD 없음" 칸에는 하나도 없다. §11.6에 문서화돼 있다.
- **PPO 격자 표**: 문서 파일이 결과 파일과 같은 해시이고 스크립트가 만든 것이다. 주 셀을 독립 코드로 다시 계산해도 같다. PPO seed 결과가
  서로 다르다(IQR > 0). 고정 RNG로 seed들이 같아지는 문제는 없다.
- **CTI 0.919/0.982**: 배포 모델 계열의 OOF 예측에서 재현된다. `e2e_report.py:255-263`의 CTI 표는 report.json에서 계산한다.
- 표시용 `try/except`(`live_dashboard.py`, `e2e_report.py:57-61`, `build_dashboard.py:32`)는 빈 값·빈 문자열을 돌려줄 뿐이다. 결과 숫자를 기본값으로 채우지 않는다.

재계산 스크립트(읽기 전용): `C:\Users\user\AppData\Local\Temp\claude\s\596428191043\scratchpad\audit_a.py` … `audit_o.py`. 아티팩트 재생은 `audit_n.py`다.
