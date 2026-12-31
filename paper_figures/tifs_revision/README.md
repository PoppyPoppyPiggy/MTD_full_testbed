# TIFS 개정 그림 (T-IFS-25285-2026)

`./build.sh` 한 번으로 모든 개정 그림을 원본에서 다시 만든다. 문구를 바꾸려면 `scripts/edit_fig*.py`의 문자열만 고치고 다시 실행한다.

- `original/` 투고본 그림 그대로
- `revised/` 원고에 넣을 개정 그림
- `marked/` 응답서용. 바뀐 곳을 빨간 점선과 번호로 표시
- `results_preview/` Fig. 7–10 레이아웃 미리보기. **합성 수치, 워터마크 있음. 원고에 넣지 않는다**

## 구조도: 원본 PNG 위에서 수정 (배치·색·글꼴 유지)

| 그림 | 번호 | 원본 | 개정 | 관련 의견 |
|---|---|---|---|---|
| Fig. 1 | ①–⑦ | (기존 1차 수정, edit_fig1_base.py) | Calibrating, Ops+CTI 관측, 온라인 CTI 루프, Deployed CTI Agent 화살표, PPO 오타 | R1 #1, #3, R2 #1 |
| Fig. 1 | ⑤ | BR, MTTC, Measured Cost | BR, RMST, Measured Cost | R1 #7 |
| Fig. 1 | ⑧ | Phase 1 항목 3개 | Fig. 2와 같은 문구 (DVD 시나리오, Attack Effects & Observations) | R2 #4 |
| Fig. 1 | ⑨ | Execute Attacks / Update MTD Policy Parameter (기울임) | Execute DVD Attack Scenarios / Update Policy & Lagrange Multipliers (서체 통일) | R1 #5 |
| Fig. 1 | ⑩ | MTD Policies | Multi-MTD Action Vector | 다중 MTD |
| Fig. 1 | ⑪ | UAS simlulator Process | UAS Simulator Process | 오타 |
| Fig. 1 | ⑫ | Log (QoS, System, etc) | Wired + Wi-Fi Capture & Telemetry Logs (v2: Wi-Fi 공격 경로와 텔레메트리를 함께 관측) | R2 #4 |
| Fig. 1 | ⑬ | 실험 규모 없음 | Phase 1 2번 항목 뒤 (40 flows, 148 runs) (v2) | R2 #5 |
| Fig. 1 | ⑭ | Training & Calibrating CTI Classifier, 출력 CTI Prob. & Confidence | Training & Calibrating Hierarchical TCN, 출력 (Stage, Next Technique) 추가 (v2) | R1 #1 |
| Fig. 1 | ⑮ | Initialize MTD Policy / Derive MTD Policy Decision | Init. PPO-Lagrangian MTD Policy / Pick MTD Combo & Intensity in Budget (v2: 자원 예산 제약) | R1 #3, #5 |
| Fig. 1 | ⑯ | Multi-MTD Action Vector만 | 아래에 (9 MTD Mechanisms) (v2: 9종 동시 벡터) | R1 #2, #3 |
| Fig. 1 | ⑰ | Security Impact Assessment | Attack Outcome & Ops-Impact Assessment (v2: 정상 운용 영향 측정) | R1 #6, #7 |
| Fig. 2 | ① | Select Tactics for Attack Scenarios | Select DVD Attack Scenarios by ATT&CK Tactic | R2 #4 |
| Fig. 2 | ② | C2, Execution, Privilege Escalation 포함 | SC1–SC7에 실제로 쓰이는 전술만 (Recon, Discovery, Credential Access, Collection, Exfiltration, Impact) | R2 #5 |
| Fig. 2 | ③ | Step2. ... UAS Simulator(UASs) | Step 2. Scenario-based Attack Testing on DVD Testbed (UASs) | R2 #4 |
| Fig. 2 | ④ | Flight Controls, MAVPROXY, SERAIL, WIFI | ArduPilot SITL, MAVProxy, SERIAL, Wi-Fi | R2 #4, 오타 |
| Fig. 2 | ⑤ | 공격자 없음 | Attacker Container (SC1–SC7, L0–L4)와 C2 링크로 가는 공격 경로 | R2 #4, #5 |
| Fig. 2 | ⑥ | Logging All Effectiveness, 로그 5종 | Logging Attack Effects and Defender Observations, pcap과 FC 실상태(정답 라벨) 추가 | R2 #6 |
| Fig. 3 | ① | Timestamped attack Start/End per Scenario | Timestamped Stage Labels (Attacker Log, FC State) | R2 #6 |
| Fig. 3 | ② | Gound-truth 오타, 전처리, 증강 | 1초 창 특징, run 단위 분할(GroupKFold), 학습 fold에만 증강 | R1 #1 (누수 방지) |
| Fig. 3 | ③ | KNN/XGBoost/RF, Model Ensemble, F1·P·R | 2단 분류기(기법 → 시나리오·다음 단계), 보정(온도 스케일링), macro-F1, ECE | R1 #1 |
| Fig. 3 | ④ | F1-score >= 0.7 | Best on Held-out Runs? (지키지 못한 0.7 규칙 삭제) | R1 #1 |
| Fig. 4 | ①–③ | CTI Meta Data, State Processor, Defender/Attacker Straategy 등 | π_t·u_t와 운용 지표로 만든 관측 o_t, 다중 MTD 9종, DVD 시나리오, 실측 효과·자원 비용 | R1 #2, #3, #7 |
| Fig. 4 | ④ | Execute Attacks, Attacker's Intensity, Find Attack Surface | Execute DVD Attack Scenarios, 수준·시나리오 선택, Wi-Fi/MAVLink/Web 단계 실행 | R2 #5 |
| Fig. 4 | ⑤ | Reward R_t, State S_t, MTD Action MA_t, Actor-Critic PPO | Reward r_t·Cost c_t, Observation o_t, MTD Action Vector a_t, PPO-Lagrangian | R1 #3, #5 |
| Fig. 4 | ⑥ | Retune MTD strategy Weights | Update Lagrange Multipliers (λ_k) for Resource Budgets | R1 #5 |
| Fig. 4 | ⑦ | Compute MTD Metrics, Operational Cost | Compute BR, RMST, Measured Resource Cost | R1 #7 |
| Fig. 4 | ⑧ | Intialize | Initialize | 오타 |
| Fig. 6 | ① | Deploying Enhanced MTD Policy / Deployment configuration | Deploying CTI Agent and MTD Policy / Online Loop (1 s) | R1 #3 |
| Fig. 6 | ② | Make a Feedback, Feed Back Data, UAS simulator | Making Feedback, DVD 시나리오, 피드백 = BR·RMST·실측 비용 | R1 #7 |
| Fig. 6 | ③ | D, R, S 민감도, 방어 성공률, QoS·비용 | 모델·예산·비용 민감도, 시나리오·수준별 BR과 RMST, 자원 트레이드오프(C2 공백, CC CPU, 대역, 에너지) | R1 #4, #6, #7 |

## Fig. 5: 새 정식화로 다시 그림 (`scripts/fig5_state_model.py`, PDF 벡터)

원본은 진행·방어·유지 확률의 합이 1을 넘었고(R1 #4), S5 뒤 재시작 화살표가 흡수 상태와 모순됐다. 개정판은 채택한 정식화를 그대로 그린다.

- 각 단계 S_i에서 나가는 세 갈래: 전진 g_i, 방어 d_i, 유지 1−d_i−g_i (합 1)
- d_i는 noisy-OR, h_i는 MTD의 진행 차단, p_i^(ℓ)는 DVD 실측 성공률
- S4·S5는 흡수 상태, BR = Π g_i/(g_i+d_i)
- 행동은 9종 메커니즘 동시 벡터 a_t ∈ {0, 0.5, 0.75, 1}^9
- 방어자는 S_i가 아니라 o_t = [x_ops, π̂_t, u_t]를 본다

## Fig. 7–10: 그리는 코드만 준비 (`scripts/plot_results_v11.py`)

수치는 v11 재실험이 끝난 뒤 넣는다. 지금 `results_preview/`는 합성 수치라 원고에 쓰면 안 된다.

| 그림 | 원본 | 개정 |
|---|---|---|
| Fig. 7 | 보상·DES 단일 실행, 색 점선의 의미 없음 | (a) 학습 중 BR과 목표 δ, (b) 자원 비용, (c) 라그랑주 승수. 10 시드 평균과 95% CI, 커리큘럼 구간 이름 표시 |
| Fig. 8 | 7개 선이 겹친 강도 곡선 | (a) 메커니즘 × 에피소드 히트맵, (b) 최종 정책의 메커니즘별 강도를 CTI 추정 단계별로 (언제 무엇을 움직이나) |
| Fig. 9 | 4 전략 × 6 지표, CI 없음, DES·CDI 포함 | 5 전략(RL w/o CTI 추가) × L0–L4, BR·RMST·비용·CER, 95% CI, 흑백 인쇄용 해칭 |
| Fig. 10 | 기준 대비 % 막대 | (a) 예산을 바꾼 BR–비용 파레토, (b) CTI macro-F1을 낮출 때 BR 변화 (핵심 주장) |

모든 결과 그림은 같은 전략에 같은 색을 쓰고, 제목은 그림 안에 두지 않는다(IEEE 캡션 사용). 입력 CSV 형식은 스크립트 첫머리에 있다.

## Fig. 1 v2 (⑫–⑰, `scripts/edit_fig1_v2.py`)

`revised/fig_1_revised.png` 위에 한 번 더 편집해 `revised/fig_1_revised_v2.png`와 `marked/fig_1_revised_v2_marked.png`를 만든다. 번호는 기존 ①–⑪ 뒤에 이어 붙였다. 새 문구는 그림의 상자 글씨와 같은 굵은 43 px(화살표 라벨은 50 px, 가로 0.72–0.80배)이다.

글자 크기: 3985 px 그림을 IEEE 두 단 폭(7.16 in)에 넣으면 상자 글씨가 약 5.6 pt, 화살표 라벨이 약 6.5 pt이다. 이는 원본 그림 자체의 크기이고 8 pt에 못 미친다. 8 pt를 맞추려면 글씨를 약 1.4배로 키워야 하는데, 지금 상자 안에 그만한 여백이 없어 PNG 편집으로는 할 수 없고 다시 그려야 한다.
