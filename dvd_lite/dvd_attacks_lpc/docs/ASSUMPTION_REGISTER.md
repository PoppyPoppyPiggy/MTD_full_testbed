# 가정 등록부 (ASSUMPTION_REGISTER)

작성: 2026-12-26 16:4x KST. 소유자 요청("저거 오류나 이상한 가정 수정")에 따라, 재학습(§40)·§41·§42 결과를 보기 **전에** 커밋한다.
결과를 바꿀 수 있는 가정마다 다음을 적는다: 무엇을 어디서 가정하나(파일:줄), 근거(측정 / 문헌 / 없음), 결과를 바꾸나, 고치는 방법(측정 / 인용 / 조건으로 훑기 / 한계로 적기).
근거 없는 가정은 측정하거나 인용해서 고친다. 결과를 보고 고르지 않는다.

경로 약어: A = wt_d35/dvd_lite/dvd_attacks_lpc (시뮬레이터, PR 4 head), B = wt_flow39/dvd_lite/dvd_attacks_lpc (테스트베드 하니스, 이 브랜치).

## 요약 표

| # | 가정 | 근거 | 결과를 바꾸나 | 조치 | 상태 |
|---|---|---|---|---|---|
| 1 | 공격자는 가장 낮은 MAVLink 포트를 고른다 | 없음(구현 기본값) | 예: §37b의 PPO 이점이 여기에 기댄다 | 조건으로 훑기(lowest/random/highest): 테스트베드 §37c, 시뮬 §42 | §37c 진행 중 |
| 2 | 시뮬에 디코이 × 포트 이동 상호작용이 없다 | — | 예: PPO 예측 0.755 → 0.490 | 측정(§39d)으로 고침, §37b로 검증 | 고침 |
| 3 | constant 기준선은 좌표 상승 하나로 찾는다 | — | 예: 국소해 | 다중 출발점(§39e)으로 고침 | 고침 |
| 4 | 세 자원에 정규화 예산 0.5 하나 | 없음 | 예: 실행 가능 집합을 정한다 | 자원별 물리 예산(§40, 소유자 결정) | 등록 중 |
| 5 | ACL(src_quarantine)의 정상 사용자 비용 = 0 | 측정(아래) | 허용 목록 안에서는 아니다 | 측정으로 확인. 허용 목록 밖 정상 호스트는 한계로 적음 | 확인됨 |
| 6 | 멤버 비율 0.5 | 없음(설계) | 예일 수 있다 | 조건으로 훑기(0/0.25/0.5/0.75, §42) | §42 등록 |
| 7 | 보류 궤적 구성 | 측정된 run 집합 | 대비를 희석한다(부호는 그대로) | 보조 지표 등록("도달 가능한 흐름"만) | 등록 |
| 8 | 침해 규칙 all_steps(시뮬) vs 마지막 단계(테스트베드) | 불일치 | 예: PPO +0.08 | 테스트베드 규칙 last_step으로 바꿈(사전 규칙) | 고침 |
| 9 | 비용 행의 측정 순서 드리프트 | 측정 | C2 추가량은 예, CPU는 작게 | 앞뒤 기준선 보간으로 다시 계산(§40 표) | 고침(§40 표) |
| 10 | 지문 오인 q, 정찰 종류 | 측정(§39b) | 예일 수 있다 | 정찰 종류를 조건으로 훑기(§42) | §42 등록 |
| 11 | CTI: 외부자는 OOF, 멤버는 배포 모델 | 측정 | 예일 수 있다 | CTI/noCTI를 조건으로 훑기, 차이를 보고 | §42 등록 |
| 12 | 포아송 이동, 1 s 창, 끝 보상, GAE λ | 문헌/측정/설계 | 학습에만 | 두 팔(등록 λ 0.95, §35a λ 1.0)을 그대로 둠 | 한계로 적음 |
| 13 | 에피소드 600 s, 재시도 2번 | 문서(ATTACKER_PROFILES.md) | 작다(재시도 5에서 팔마다 ≤ 0.04) | §42에서 2/5로 훑기 | 확인됨 |
| 14 | 기타(이동 주기 대응, ρ 상한, 멤버 면제 행) | 아래 | 아래 | 아래 | 아래 |

## 항목별

### 1. 가장 낮은 MAVLink 포트 규칙
- 어디: B cti/attack_lib.py:117–123(지문 포트를 오름차순으로 모음), B tifs/testbed.py:241–243(`ports[0]`), B tools/endpoint_rule_fix.py(Wi-Fi도 같은 규칙).
- 근거: 없음. 코드 주석은 호스트 순서만 다룬다.
- 실제 도구: MAVProxy와 pymavlink는 연결할 끝점을 사람이 정한다(`--master tcp:host:port`). SITL 기본은 TCP 5760이다(ArduPilot MAVProxy 시작 옵션 문서, DroneKit SITL 문서). nmap 표준 배포에 MAVLink 서비스 스크립트는 찾지 못했다. 즉 여러 MAVLink 포트 중 하나를 고르는 도구 기본값은 없다. 고르는 것은 운영자다.
- 결과를 바꾸나: 예. §37b에서 PPO 멤버 run 30개 중 디코이에 접촉한 15개는 1개만 도달했고, 접촉하지 않은 15개는 12개가 도달했다. §39d에서는 포트 이동이 켜지면 99/99 디코이 접촉이다.
- 조치: 하나로 고르지 않고 조건으로 훑는다. 테스트베드는 §37c(random, highest), 시뮬은 §42(lowest/random/highest)다. 시뮬의 규칙별 P_dec는 포트 목록에서 계산한다: lowest는 §39d 측정값 0.96, highest는 포트 이동이 켜지면 0(이동 포트 ≥ 20000 > 5770)이고 꺼지면 1(5770 > 5760), random은 첫 시도에서 1/(보인 MAVLink 포트 수)이고 실패하면 다음 포트로 간다(§37c 규칙과 같음). 이 계산은 §37c 결과로 검증한다.

### 2. 디코이 × 포트 이동
- 어디: A mtd/multi_mtd_ppo.py:510–514(`decoy_model`, 기본 independent).
- 조치: B tools/plearn_patch.py decoy_hop 항(§39d 측정 p_dec 0.96, s_dec 1.0). §37b 검증 통과(PPO 0.490, CI [0.27, 0.60]).

### 3. constant 국소해
- 어디: A mtd/rate_policy.py:555–640(best_constant_rate, 한 출발점).
- 조치: B tools/const_multistart.py(§39e). 이후 모든 비교의 constant 기준선은 다중 출발점 해다.

### 4. 예산
- 어디: A multi_mtd_ppo.py:302(scale = 최대 사용의 합), --budgets 0.5.
- 근거: 없음(docs/BUDGET_BASIS.md 6절).
- 조치: §40 자원별 물리 예산(소유자 결정, 2026-12-26 16:36 KST, §37/§38을 본 뒤). 정규화 0.5는 이전 등록 조건으로 계속 보고한다.

### 5. ACL 정상 사용자 비용
- 어디: B tifs/config.py:45, 57–63(ALLOW_LIST에 FC, GCS, SIM, GCS/CC Wi-Fi 주소; TIFS_EXTRA_ALLOW), B mtd_internal/multi_mtd.py:359–377(허용 주소는 RETURN 뒤 DROP), B tools/build_inputs_e.py:57–76(멤버 면제 행).
- 측정: ACL(src_quarantine 1.0)이 강제로 켜진 폐루프 run의 멤버 탐침(GCS, 3 s마다 MAVLink TCP와 웹):
  - ACL만 팔: §37 35 run 8,234 탐침 실패 0, §37b 35 run 8,281 탐침 실패 0. 합 0/16,515(95% 상한 ≈ 0.00018).
  - 비교: PPO 팔 §37b 25/8,277(0.003, 이동 때문), §37 34/8,321.
  - 자원 행(s26_ec): src_quarantine 0.5·1.0 각 5행, 탐침 12개씩, 실패 0.
- 결과를 바꾸나: 허용 목록 안의 정상 사용자에게는 아니다. 비용 0은 측정으로 확인된다.
- 한계: 허용 목록에 없는 정상 호스트(새 GCS, 교체한 노트북)는 막힌다. 이것은 "정상 사용자를 미리 안다"는 가정이고, 논문에 적는다. 이 경우의 거짓 차단율은 허용 목록 관리 정책에 달려 있어 재지 않는다.

### 6. 멤버 비율
- 어디: A multi_mtd_ppo.py:1483–1486(`--attack-surface-mix`), 학습 run 추첨 :630–640, 보류 가중 :995–1005.
- 근거: 없음. 0.5는 설계값이다.
- 조치: §42에서 0/0.25/0.5/0.75로 훑는다. 주 결과는 등록 0.5로 둔다.

### 7. 보류 궤적 구성
- 어디: A multi_mtd_ppo.py:252–274(split_runs: 흐름별로 나누고 유형은 무시), :237–249(complete_runs).
- 측정(runs/s31/fix1/pred_s31.csv): 멤버 29 run / 10 흐름, 외부자 148 run / 50 흐름.
  - 멤버 흐름 중 link_flood로 끝나는 것은 2개(6 run)다. 비행 중 Wi-Fi 멤버의 link_flood는 MTD 없이도 0/6이다(build_inputs_e.py:259–262, §30b SC5). §37b에서 none과 constant의 멤버 실패 6건이 모두 link_flood였다.
  - 즉 "절반"이 아니라 21%(6/29 run)다. 모든 팔에서 도달 상한이 0.8이 된다.
- 결과를 바꾸나: 팔 사이 대비를 희석한다. 대비의 부호는 바꾸지 않는다.
- 조치: 주 지표는 그대로 둔다(비교 가능성). 보조 지표를 등록한다: MTD 없이 도달 가능한 흐름(no-MTD 도달 > 0)만 쓴 멤버 침해와 R. §40·§41·§42에 같이 보고한다.
- 주의: 학습/보류 분할이 유형을 무시하므로, 멤버 흐름이 10개뿐이라 보류에 멤버 흐름이 적게 들어갈 수 있다. 보류의 유형별 run 수를 함께 보고한다.

### 8. 침해 규칙과 R 창
- 어디: A multi_mtd_ppo.py:328, 1452(breach_rule 기본 all_steps), :786–790; R :946–968(공격 시작부터 끝까지 Q 평균, 침해하면 마지막 단계 첫 창부터 Q = 0). 지평은 궤적 길이(:646). 테스트베드: B mtd/closed_loop_rate.py:58(WINDOW_S 600), 목표 도달 = 마지막 단계의 실제 효과(scenario_runner.objective_reached).
- 근거: 시뮬 기본값과 테스트베드 규칙이 다르다.
- 결과를 바꾸나: §37b 정책으로 last_step을 쓴 시뮬 민감도를 돌리고 있다(runs/audit/sim_reweight_last_step.json). 차이가 작으면 한계로 적고, 크면 재학습을 last_step으로 한다. 이 판정 규칙은 결과 전에 정한다: 팔별 시뮬 멤버 도달 차이가 0.05 넘으면 last_step으로 바꾼다.
- 결과(2026-12-26 16:5x KST, runs/audit/sim_reweight_last_step.json, §39d 패치, §37b 정책, 30블록 가중):

| 팔 | all_steps | last_step | 차이 | §37b CI |
|---|---|---|---|---|
| ACL만 | 0.785 | 0.785 | 0.000 | [0.63, 0.93] |
| constant | 0.754 | 0.755 | +0.001 | [0.63, 0.93] |
| PPO | 0.490 | 0.570 | +0.080 | [0.27, 0.60] |

- 판정: PPO 차이 0.080 > 0.05다. 규칙대로 §40 재학습과 그 뒤 시뮬 평가는 `--breach-rule last_step`(테스트베드와 같은 규칙)으로 한다. 두 값 모두 §37b CI 안이라서 §39d 검증 판정은 바뀌지 않는다.
- 이유(해석): PPO는 앞 단계를 막는 일이 많다. all_steps는 앞 단계 실패를 곧 침해 없음으로 세지만, 테스트베드는 마지막 단계의 효과만 본다(앞 단계가 실패해도 다음 단계로 간다).

### 9. 비용 행의 측정 순서 드리프트
- 어디: s26_ec 행(runs/s38/inputs/resources_e_sessref.json). 회전 5번, 각 회전은 기준 행 하나 뒤에 메커니즘 13개를 거의 같은 순서로 잰다(src_quarantine가 늘 마지막, 기준 뒤 약 25분).
- 측정(앞 기준 vs 앞뒤 기준 선형 보간, scratchpad drift 분석):
  - 비행 기준 C2가 회전마다 늘었다(13,936 → 14,797 B/s). 기준 CPU는 회전 4에서 0.06 → 0.089 core로 뛰었다.
  - 그래서 정적·포트 메커니즘의 C2 추가량 95–209 B/s(앞 기준)는 보간하면 1–135 B/s로 준다. 대부분 드리프트다.
  - CPU 추가량은 대개 0.01 core 안에서 바뀐다(예: rate_limit 0.5: 0.0048 → 0.0168, mav_decoy 0.5: 0.0037 → 0.0173).
  - 지상 Wi-Fi 메커니즘은 거의 안 바뀐다.
- 결과를 바꾸나: 정규화 예산에서는 C2 척도를 바꿔서 예. 물리 예산(§40)에서는 C2가 묶이지 않아 작다.
- 조치: §40 표는 s26_ec 행의 추가량을 앞뒤 기준 보간으로 계산한다(마지막 회전은 뒤 기준이 없어 앞 기준). 이 규칙은 결과 전에 고정한다. ip_shuffle 행은 §39c(섞어서 잼)를 쓴다.

### 10. 지문 오인 q와 정찰 종류
- 어디: A multi_mtd_ppo.py:325–330(ambiguity, 기본 없음), A tifs/attack_surface.py:178–192(member_active·outsider_active: fingerprint, 포트 1–65536 → fullscan).
- 근거: 측정. 멤버 q = 0.0625(§39b), plearn_patch ambiguity.
- 조치: §42에서 정찰 종류(fullscan / fingerprint)를 훑는다.

### 11. CTI
- 어디: B tools/build_pred_s30.py:6–14, 60–69, 146(외부자 = 5겹 OOF, 멤버 = 배포 cti_live_pooled를 인과적으로), A multi_mtd_ppo.py:291–297(관측 = pt_/ps_/pn_ + 1 + M), :1384–1386(--obs-mask cti = noCTI).
- 근거: 측정. 다만 두 유형의 CTI가 다른 예측기에서 온다. OOF는 배포보다 낙관적일 수 있다.
- 조치: §42에서 CTI/noCTI를 훑는다. 외부자 OOF와 배포 예측의 차이(B tools/compare_pred_s31.py)를 표로 보고한다. 테스트베드 폐루프에는 noCTI 팔이 없다(B closed_loop_rate.py:405). 한계로 적는다.

### 12. 이동 시점, 결정 주기, 보상
- 어디: A rate_policy.py:8–14, 130(포아송, FlipIt: van Dijk et al., J. Cryptology 2013), A multi_mtd_ppo.py:1509–1513(tick 1창), :1394–1398(R를 끝에 한 번), :1469–1473(GAE λ 기본 0.95; 도움말이 끝 보상에는 1.0이 맞다고 적음).
- 근거: 이동은 문헌, 1 s 창은 테스트베드 창, 끝 보상은 설계다.
- 조치: 등록 팔(λ 0.95)과 §35a 팔(λ 1.0, 이 브랜치의 수정)을 둘 다 계속 돌린다. 학습 방법의 차이라서 평가 결과의 가정이 아니다. 한계로 적는다.

### 13. 에피소드 600 s와 재시도 2번
- 어디: B tifs/scenario_runner.py:70(A2_TIME_BUDGET_S 600, docs/ATTACKER_PROFILES.md), :84–131(재시도 2번, 이동이 의심되면 다시 정찰), 단계 길이 U(15, 30) s, 대기 U(5, 20) s(:102, 128). A multi_mtd_ppo.py:310, 1383(retries 2).
- 근거: 문서(ATTACKER_PROFILES.md). 더 끈질긴 공격자가 현실적일 수 있다(소유자 의견: 재시도는 계속하면 된다).
- 조치: 재시도 5번 시뮬 민감도(runs/audit/sim_reweight_retries5.json, §39d 패치, §37b 정책, 30블록 가중). §42에 재시도 2/5를 조건으로 넣는다.
- 결과: 멤버 도달 none 0.785 → 0.799, constant 0.754 → 0.793, PPO 0.490 → 0.524. 팔마다 0.04 이하로 바뀌고 순서는 같다. 주 조건은 재시도 2번(문서 근거)으로 둔다.

### 14. 기타
- 이동 주기 대응 period(l) = 220 − 200·l(B tifs/config.py:80–82): 근거 없음("design choice, reported"). 율 행동(rate)은 ρ를 직접 고르므로 이 대응은 비용 행을 잰 주기(20/70/120 s)를 정할 때만 쓴다. 결과에는 측정된 주기 범위만 영향을 준다. 한계로 적는다.
- ρ 상한 0.05(20 s, A multi_mtd_ppo.py:1495–1497): 측정된 가장 빠른 주기다. 그 밖으로 외삽하지 않는다.
- 멤버에 대한 rate_limit·src_quarantine·mav_decoy 효과 행은 no-MTD 값을 복사한다(B build_inputs_e.py:57–76): 멤버가 허용 목록에 있어서다. 디코이는 §39d로 고쳤다(포트 이동과 함께일 때).
- 실행 가능 허용 오차 tol 0.02(A multi_mtd_ppo.py:927): 근거 없음. §40에서 물리 예산에 같은 상대 오차 2%를 쓰되, 결과 표에 실현 사용량을 함께 적는다.
- 관측 지연: 측정 표본(78 hop, 중앙값 1.2 s)에서 에피소드마다 뽑는다. 근거 있음.

## 출처
- ArduPilot MAVProxy, Startup Options: https://ardupilot.org/mavproxy/docs/getting_started/starting.html
- DroneKit-Python, SITL setup: https://dronekit-python.readthedocs.io/en/latest/develop/sitl_setup.html
- NASA SWEHB, Resource Usage Measurement: https://swehb.nasa.gov/spaces/SWEHBVD/pages/102695805/9.14+Resource+Usage+Measurement
- ITU-R M.2233 (2011), UAS C2 link examples at 99.8 % availability: https://www.itu.int/dms_pub/itu-r/opb/rep/R-REP-M.2233-2011-PDF-E.pdf
- UK CAA, OSO 6 C3 link characteristics (RLP parameters): https://regulatorylibrary.caa.co.uk/2019-947/Content/Article%2011/OSO%206%20%E2%80%93%20C3%20link%20characteristics.htm
