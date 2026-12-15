# 보상식 수정안: 상수마다 "구조로 제거 / 실측으로 결정 / 민감도로 무해함 증명" 중 하나를 적용

작성: 2026-12-15
- 코드: `mtd/rl_environment_v12.py`, `mtd/rl_train_v12.py`, `tools/reward_sweep.py`, `tools/reward_decomposition.py`
- 결과: `~/tifs/results/reward_decomposition.json`, `reward_sweep.json`, `internal_mtd_costs.json`
- 참고문헌 ID는 §6을 따릅니다.

## 1. 현재 보상식의 문제 (측정값)

원고 식 (§3.4.5)은 r = r_surv(+1) + r_def[−20, 3] − 0.05·C + B_mtd(0.15·CDI + 0.10·R)이고, 종단 보상은 −800 / +500입니다.

학습된 v11 정책(RL+CTI, seed 0)으로 평가 시드 100 에피소드를 돌려 항별 기여를 나누었습니다(`reward_decomposition.json`).

| 항 | 에피소드 평균 | \|return\| 대비 비중 |
|---|---|---|
| 종단 (+500 / −800) | +500.0 | 84.0 % |
| r_surv (+1/step) | +60.2 | 10.1 % |
| r_def | −15.2 | 3.5 % |
| B_mtd | **+14.1** | 2.4 % |
| −λ_C·C | **−0.19** | **0.03 %** |

결론은 세 가지입니다.
- **비용 항은 사실상 0입니다.** 원고가 주장하는 "비용 인지(cost-aware)" 트레이드오프는 보상에 존재하지 않습니다. λ_C를 10배로 바꿔도 비중은 0.3 %입니다.
- **B_mtd가 비용보다 75배 큽니다.** 그래서 보상은 MTD를 많이 할수록 늘어나도록 짜여 있습니다(+14.1 − 0.19). B_mtd는 목적(침해 없음)이 아니라 수단(CDI, 중복도)을 보상하므로 reward hacking 위험이 있는 항입니다(O9).
- **r_def(−5k / +3)는 potential 기반이 아닙니다.** "방어 성공 step마다 +3"을 반복해서 쌓을 수 있어서, 희소 목적(침해 방지)의 최적 정책을 바꿀 수 있습니다. Ng et al.의 정리(O1)가 보장하는 형태가 아닙니다.

## 2. 수정안: 구조를 바꿔 임의 상수를 없앰

| 요소 | 현재 | 수정안 | 근거 |
|---|---|---|---|
| 목적 | 가중합 하나 | **CMDP**: 침해 확률을 최소화하되 E[Σc_t] ≤ d를 만족 | O2(CMDP), O8(가중합 스칼라화의 함정) |
| 비용 가중 λ_C | 0.05 (근거 없음) | **학습되는 라그랑주 승수 λ** (PPO-Lagrangian) | O3, O4, O5 |
| 진행 보상 r_def | −5k / +3 | **potential 기반 shaping** F = γΦ(s′) − Φ(s), Φ = −phase/4 | O1: 최적 정책 불변이므로 스케일에 근거가 필요 없음 |
| B_mtd | +0.15·CDI + 0.10·R | **제거** (CDI와 R은 평가지표로만 사용) | 수단 보상은 reward hacking(O9). 위 측정값 |
| r_surv | +1/step | **제거**. 침해 지시자 하나가 생존을 대신함 | DEFENDED 종료와 상충하는 유인 |
| 종단 −800 / +500 | 비율 근거 없음 | 침해 −1 (CMDP에서는 단위만 의미가 있음) | CMDP에서 상대 가중을 λ가 결정 |
| 보상 스케일 0.01 | 임의 | 그대로 둠 / running 정규화 (최적 정책 불변, 학습 안정성만 관련) | O6, O7 |
| 예산 d | — | **운용 요구로 정함**: 임무당 허용 C2 단절 시간. failsafe 타이머 FS_GCS_TIMEOUT(ArduPilot 기본값)을 넘는 단절은 금지(행동 마스킹)하고, 누적 단절은 예산 d 안에서만 허용 | O10(ArduPilot 문서), 테스트베드 실측 |

이렇게 바꾸면 남는 "선택"은 **d 하나**입니다. d는 보상 가중치가 아니라 운용 요구 사항(얼마나 오래 링크가 끊겨도 되는가)이므로, 심사위원에게 근거로 제시할 수 있습니다.

## 3. 시뮬레이터 상수 (p_def와 행동 비용): 실측으로 결정

| 상수 | 원고 값 | 실측 결정 방법 | 데이터 출처 |
|---|---|---|---|
| p_base (MTD가 없을 때 방어 확률) | 0.25 | 무방어 DVD에서 공격 step 성공률의 여사건. 단일 공격 실측에서 파라미터 덤프 1384/1384, 주입 ACK, 서명 꺼짐이 확인되었으므로 ≈ 0 → `calibration=dvd0` | `cti_raw` 단일 공격 50 run |
| c_i (행동 비용) | 0.01–0.05 | 행동별 **C2 heartbeat 최대 공백(s)** / FS_GCS_TIMEOUT, 서비스 단절 시간 | `measure_internal_mtd.py` → `internal_mtd_costs.json` (네트워크 계층 행동도 같은 방식으로 측정) |
| α_i (행동 효과) | 0.05–0.45 | 해당 MTD가 켜진 상태에서 공격 step이 실제로 실패한 비율. 거부/디코이로 간 패킷, FC 실변화 없음으로 판정 | 실측 캠페인의 `packets_reach`, `real_effect` |
| γ_decay, W (MTD 효과 지속) | 0.7, 3 step | 공격자가 MTD 이후 엔드포인트를 **다시 찾기까지 걸린 시간** h의 분포. γ = 2^(−1/h), W ≈ h의 95퍼센타일 | 캠페인의 MTD 이후 재스캔 시각, `rediscovery_scan_s` |
| κ_ℓ (공격자 수준) | 1 − 0.08ℓ | 공격자 프로필(내부자/외부자, 단어 목록, 은밀성)별 성공률 차이 | 실측 캠페인의 truth_profile별 결과 |
| θ_i (활성 임계값) | 0.2–0.6 | 정책이 직접 강도를 정하므로 제거(연속 행동). 필요하면 실측 비용의 손익분기점 | — |

## 4. 민감도 실험 (구조를 바꾸지 않을 경우의 방어)

`tools/reward_sweep.py`에서 총 210개 학습 run을 돌렸습니다. 모든 설정을 보정(원고 p_base 0.25 / DVD 실측 0)과 교차했습니다.
- S1 원고식: λ_C ∈ {0.05, 0.5, 2} × 종단 스케일 {1, 0.1} × B_mtd on/off × r_surv on/off (3 seeds)
- S2 PBRS: λ_c × 침해 벌점 {100, 800} (3 seeds)
- S3 CMDP: 예산 d = {0.5, 1, 2} × Static 비용 (5 seeds)

질문은 두 가지입니다. (i) "RL이 Static/Heuristic보다 낫다"는 결론이 상수 선택에 따라 뒤집히는가? (ii) 비용-침해 Pareto 상의 어느 점이 선택되는가?

결과 (1500 episode 학습, 레벨별 30 episode 평가, `results/reward_sweep.json`; 비용 = episode 평균 행동 비용):

| 정책 / 보상 | 보정 | 침해율 | L4 침해율 | 비용 |
|---|---|---|---|---|
| No-MTD | paper / dvd0 | 0.213 / 0.173 | 0.90 / 0.57 | 0 |
| Static (항상 최대) | paper / dvd0 | 0.007 / 0.000 | 0.03 / 0.00 | 0.254 / 0.289 |
| Heuristic | paper / dvd0 | 0.160 / 0.227 | 0.67 / 0.63 | 0.06 / 0.00 |
| S1 원고식, 24개 상수 조합 전부 | paper / dvd0 | **0.000** (모든 조합) | 0.00 | **2.3–3.7** (Static의 9–14배) |
| S2 PBRS λ_c 0.05 / 0.5 / 2 | paper | 0 / 0 / 0.013 | 0 / 0 / 0.07 | 2.72 / 2.02 / 1.12 |
| S2 PBRS λ_c 0.05 / 0.5 / 2 | dvd0 | 0 / 0 / 0.007 | 0 / 0 / 0.03 | 3.02 / 1.48 / 0.81 |
| S3 CMDP d = 0.5 / 1 / 2 × Static | paper | 0.020 / 0.012 / 0.000 | 0.10 / 0.06 / 0.00 | 0.023 / 0.053 / 0.300 |
| S3 CMDP d = 0.5 / 1 / 2 × Static | dvd0 | 0.112 / 0.080 / 0.084 | 0.56 / 0.40 / 0.42 | 0.018 / 0.050 / 0.028 |

해석
1. **원고 보상식은 상수에 둔감하지만, 그 이유가 문제입니다.** λ_C를 40배 바꾸고 종단 보상을 1/10로 줄이고 B_mtd·r_surv를 빼도 침해율은 0, 비용은 2.3–3.7로 같습니다. 정책이 "모든 MTD를 강하게 계속 켬"으로 수렴하기 때문입니다. 그 결과 Static과 침해율은 같고 비용은 9–14배입니다. "RL이 Static보다 낫다"는 주장은 이 보상식으로는 성립하지 않습니다.
2. **PBRS는 λ_c가 실제로 비용을 움직입니다.** λ_c를 0.05에서 2로 올리면 비용이 약 1/3로 줄고 침해는 약간 늘어 trade-off가 보입니다. 침해 벌점 100과 800의 결과가 같은데, 이는 PBRS에서 벌점 스케일이 정책을 바꾸지 않는다는 이론(O1)과 일치합니다.
3. **CMDP만 Static보다 싼 점에 도달합니다.** paper 보정, d = 1×Static에서 침해 0.012, 비용 0.053으로 Static(0.007, 0.254)의 1/5 비용입니다. dvd0 보정에서는 같은 예산에서 침해가 0.08–0.11로 올라갑니다. 즉 보정 상수(p_base)가 결론을 바꾸므로, p_base·α·비용은 반드시 실측해야 합니다(§3, 그리고 `mtd_internal/measure_mtd_effect.py`).
4. λ가 4–25로 커진 것은 학습 중 비용 제약이 계속 걸렸다는 뜻입니다. 확률 정책으로 학습한 뒤 결정적 정책으로 평가하면 비용이 예산보다 낮게 나옵니다.

→ 결론: 보상 상수의 근거 문제는 상수를 고르는 방법으로는 풀리지 않습니다. (a) 목적을 CMDP로 바꾸고 남는 상수를 예산 d 하나로 줄이고, (b) 환경 상수(효과·비용)를 테스트베드에서 실측해 넣는 것이 수정안입니다. (b)는 동시 다중 MTD 학습 환경(`mtd/multi_mtd_ppo.py`)에 반영했습니다. 그 환경은 효과 행렬과 비용을 실측값으로만 쓰고, d는 "모든 메커니즘을 항상 켤 때 실측 비용"의 비율로 정의합니다.

## 5. 원고 반영 문구 (안)

- 보상: "We cast MTD selection as a CMDP (O2) and solve it with PPO-Lagrangian (O4, O5); the only design input is the C2-outage budget d, derived from the autopilot's GCS failsafe timeout (O10) and the measured outage of each action."
- shaping: "Kill-chain progress enters only as a potential-based shaping term, which provably leaves the optimal policy unchanged (O1)."
- 민감도: "Table X shows that conclusions are (in)sensitive to the remaining constants."

## 6. 참고문헌

출판사, arXiv, PMLR, NeurIPS, OpenAlex, ArduPilot 페이지에서 서지를 확인했습니다. "미확인"이라고 적은 항목은 본문에 인용하기 전에 원문을 직접 확인해야 합니다.

| ID | 문헌 | DOI / URL | 이 문서에서 쓰는 지점 |
|---|---|---|---|
| O1 | A. Y. Ng, D. Harada, S. Russell, "Policy Invariance Under Reward Transformations: Theory and Application to Reward Shaping," ICML 1999, pp. 278–287 | DBLP conf/icml/NgHR99 (DOI 없음) | potential 기반 shaping은 최적 정책을 바꾸지 않음 → r_def를 대체 |
| O2 | E. Altman, *Constrained Markov Decision Processes*, Chapman & Hall/CRC, 1999 | 10.1201/9781315140223 | CMDP 정식화, 라그랑주 쌍대 |
| O3 | J. Achiam, D. Held, A. Tamar, P. Abbeel, "Constrained Policy Optimization," ICML 2017, PMLR 70:22–31 | proceedings.mlr.press/v70/achiam17a | CMDP 정책 최적화 |
| O4 | A. Ray, J. Achiam, D. Amodei, "Benchmarking Safe Exploration in Deep RL," OpenAI tech. report, 2019 | cdn.openai.com/safexp-short.pdf | PPO-Lagrangian. 고정 벌점 튜닝 대신 제약값을 지정 |
| O5 | A. Stooke, J. Achiam, P. Abbeel, "Responsive Safety in RL by PID Lagrangian Methods," ICML 2020, PMLR 119:9133–9143 | proceedings.mlr.press/v119/stooke20a | 라그랑주 승수 진동 문제와 PID 갱신(구현 개선 후보) |
| O6 | L. Engstrom et al., "Implementation Matters in Deep Policy Gradients: A Case Study on PPO and TRPO," ICLR 2020 | arXiv:2005.12729 | 보상 스케일·정규화가 결과에 영향을 줌 → 스케일은 상수가 아니라 정규화로 처리 |
| O7 | P. Henderson et al., "Deep Reinforcement Learning That Matters," AAAI 2018 | 10.1609/aaai.v32i1.11694 | 다중 시드와 유의성 보고 |
| O8 | C. F. Hayes et al., "A practical guide to multi-objective reinforcement learning and planning," AAMAS J. 36(1):26, 2022 | 10.1007/s10458-022-09552-y | 고정 선형 가중합의 한계 → 가중치의 출처 문제 |
| O9 | J. Skalse, N. Howe, D. Krasheninnikov, D. Krueger, "Defining and Characterizing Reward Gaming," NeurIPS 2022 (arXiv 제목은 "…Reward Hacking") | NeurIPS 2022 proceedings | 대리 보상(B_mtd)을 최적화하면 실제 목적이 나빠질 수 있음 |
| O10 | ArduPilot, Copter "GCS Failsafe" 문서 | ardupilot.org/copter/docs/gcs-failsafe.html | FS_GCS_TIMEOUT 기본 5 s, FS_GCS_ENABLE 동작 → 예산 d와 단절 상한 |
| O11 | A. Huertas Celdrán et al., IEEE TIFS 19:5520–5529, 2024 | 10.1109/TIFS.2024.3402055 | 같은 저널의 선행 연구: 보상은 ±1(이상탐지기)이고, MTD 비용은 보상에 넣지 않고 측정만 보고 |
| O12 | T. Eghtesad, Y. Vorobeychik, A. Laszka, GameSec 2020, LNCS pp. 58–79 | arXiv:1911.11972 | 비용 = 다운타임 동안 잃는 효용. 값은 가정이며 측정하지 않음 |
| O13 | Y. Zhou et al., "A Cost-effective Shuffling Method against DDoS Attacks using MTD," ACM MTD '19 | 10.1145/3338468.3356824 | 비용 가중치(0.2/0.1/0.7)는 가정, 오버헤드는 별도 측정(셔플당 약 3.9 s) |
| O14 | W. Soussi et al., "MERLINS," IEEE NFV-SDN 2023, pp. 65–71 | 10.1109/NFV-SDN59219.2023.10329594 | 다목적 MDP가 스칼라화보다 우수 |
| O15 | K. Hammar, R. Stadler, "Intrusion Tolerance for Networked Systems through Two-Level Feedback Control," DSN 2024, pp. 338–352 | 10.1109/DSN58291.2024.00042 | 침입 대응에 CMDP(가용성 제약)를 적용한 가장 가까운 선례. 확률은 측정으로 추정 |
| O16 | K. Hammar, R. Stadler, "Intrusion Prevention through Optimal Stopping," IEEE TNSM 19(3), 2022 | 10.1109/TNSM.2022.3176781 | 관측 분포를 에뮬레이션 측정(21,000 step)으로 추정 → 실측 보정의 선례 |
| O17 | R. Gangupantulu et al., IEEE COINS 2022 | arXiv:2108.07124 | 반례: CVSS를 전이확률 0.9/0.6/0.3으로 바꾸는 휴리스틱. 이런 방식은 피해야 함 |

**확인된 공백**: MTD에 CMDP나 safe-RL을 적용한 동료 심사 논문은 찾지 못했습니다. 기존 MTD-RL 연구는 ±1 보상이나 가정한 비용 가중치를 씁니다(O11–O14). 따라서 "실측 비용 + 운용 예산 제약 + PPO-Lagrangian"은 그 자체로 기여로 주장할 수 있습니다.

미확인: DIVERGENCE(TNSM 2022)와 Cao et al.(IoT-J 2024)의 보상 정의는 원문을 열지 못해 확인하지 못했습니다.
