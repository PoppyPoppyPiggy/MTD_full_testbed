# 학습 로직 효율 분석 (rl_train_v10 + rl_environment_v10)

분석일 2026-12-15. 대상: `mtd/rl_train_v10.py`, `mtd/rl_environment_v10.py`, `mtd/seeker_agent_v09.py`
(환경이 실제로 import 하는 seeker 는 v09: `rl_environment_v10.py:46`).
재현: `python3 tools/diag_training.py` (CPU 약 1분). 아래 수치는 모두 이 스크립트의 실측값입니다.

요약: 계산 속도는 병목이 아닙니다(단일 환경 3,787 step/s). 효율이 낮은 원인은 **표본 효율과 학습 신호**입니다.
PPO 비율 계산이 첫 epoch 부터 틀려 있고, 보상이 MTD를 하지 말라는 방향으로 폭주하며, 에피소드가 매번 같은 시드로 돌아갑니다.

## 우선순위 1 — 학습을 사실상 무효화하는 결함

| # | 위치 | 문제 | 실측 |
|---|---|---|---|
| 1 | `rl_train_v10.py:197`, `:213`, `:301`, `:1073-1079`, `:340` | 평균에 tanh, 표본에 또 tanh(이중 squash). 버퍼에는 squash **된** 행동을 저장하는데 update 에서는 그것을 squash **전** 값으로 보고 log-prob 를 다시 계산 | 첫 epoch(정책 불변)에서 ratio 평균 **2.28**, 중앙값 1.55 (정상 1.0). 76% 가 clip 범위[0.8,1.2] 밖 → 첫 업데이트부터 clip 된 엉뚱한 기울기 |
| 2 | `rl_train_v10.py:380`, `:384-385` | approx KL = mean(old−new) 가 음수(−0.59)로 나와 `mean_kl > target_kl` 조기 종료가 한 번도 걸리지 않음. 그래서 틀린 ratio 로 10 epoch 를 다 돈다 | KL −0.589 vs target 0.01 |
| 3 | `seeker_agent_v09.py:793` + `rl_environment_v10.py:1221`, `:1252` | shuffle 이 있을 때마다 `scanner.total_scan_time *= (1+0.2·intensity)` → 지수 증가. 환경은 `scanned_targets/ATTACK_SURFACE` 를 clip 없이 보상에 사용 | scanned_targets **6.1×10¹¹** (공격면 50,200), 한 step 보상 **−1.46×10⁸** |
| 4 | 같은 원인 | 위 때문에 보상 지형이 "MTD를 하지 마라"로 뒤집힘 | 고정 행동 sweep(20 ep): a=−1(무 MTD) 평균 +1,988 / a=0 −5,823 / a=+0.5 −1.26×10⁶ / a=+1 −2.5×10⁷. 그런데 침해율은 a≤−0.5 에서 0.15~0.20, a≥0 에서 0.00 → 보상이 가장 높은 쪽이 방어는 가장 나쁨 |
| 5 | `rl_environment_v10.py:917-924`, `seeker_agent_v09.py:538` | reset 마다 같은 `self.seed`로 MTD rng 와 seeker 를 재생성하고, seeker 가 전역 `random.seed(seed)` 를 호출 | 3번 reset 의 mission_duration 이 모두 2698.83 s. 에피소드 다양성은 행동이 달라서 생기는 차이뿐 |
| 6 | `rl_train_v10.py:1118` | 평가 레벨을 전역 `random.randint` 로 뽑는데, 이 상태가 #5 때문에 seeker 생성 시 재시드됨 | 10개 평가 에피소드 레벨 `[3,3,4,0,0,0,0,0,0,0]` → best.pt 선택이 L0 위주 평가로 결정 |

## 우선순위 2 — 표본 효율과 분산

| # | 위치 | 문제 | 실측/근거 |
|---|---|---|---|
| 7 | `rl_train_v10.py:994`, `:112-113` | 버퍼가 64개만 차면 업데이트. 에피소드 평균 길이가 19~60 step 이라 1~4 에피소드(≈20~80 transition)마다 10 epoch 업데이트 | 무작위 정책 평균 에피소드 19.1 step. 일반적인 PPO rollout(2,048 step 이상)의 1/30 수준이라 분산이 크고 같은 소표본에 과적합 |
| 8 | `rl_train_v10.py:1079`, `:1099` | 시간 제한(truncated)을 종료로 취급하고 next_value=0 → 시간 제한 지점 가치가 0으로 편향 | 보상이 step 당 +50 수준이라 편향이 큼 |
| 9 | `rl_train_v10.py:306-371` | 관측·보상 정규화 없음. 보상 스케일 ~50/step 에 #3 의 꼬리(−10⁸) → value MSE 가 학습을 지배 | |
| 10 | `rl_environment_v10.py:1196-1231` | step 보상의 대부분이 행동과 무관한 상수항 | a=0, L2: base_survival 10.0 + time_eff 9.91 + scan_supp 11.74 + DES 16.43 vs cost 0.27 → 비용 항이 전체의 약 0.5% |
| 11 | `rl_environment_v10.py:1229-1231`, `:1035-1040` | DEFENDED 로 끝나면 +30 한 번을 받지만 이후 매 step +50 흐름이 끊김 → 빨리 막을수록 손해(종료 회피 유인) | |
| 12 | `rl_environment_v10.py:723` | p_def 를 [0.20, 0.80]로 clip | a≥0 에서 99~100% step 이 0.80 상한에 걸림 → 행동을 더 올려도 결과가 변하지 않아 기울기 소실 |

## 우선순위 3 — 재현성·정합성

| # | 위치 | 문제 |
|---|---|---|
| 13 | `rl_train_v10.py:1228`, `:976` | `--seed` 를 받기만 하고 torch/numpy/random 어디에도 적용하지 않음(커리큘럼 rng 는 42 고정) |
| 14 | `rl_train_v10.py:1006`, `:1116` | 50 에피소드마다 10 에피소드 평가 → 학습 계산의 약 20% 가 평가. 표본 10개로 best.pt 를 고르니 노이즈가 큼 |
| 15 | `rl_environment_v10.py:347-377`, `:284`, `:379` | `update_mtd_schedule` 안에 `__init__` 본문이 통째로 복사됨(정의되지 않은 `seed` 참조, 호출되면 NameError). `_intensity_to_interval` 이 두 번 정의되어 뒤의 것이 덮어씀 |
| 16 | `rl_environment_v10.py:524-561` | shuffle 만 시간 간격(`_should_execute_now`)으로 실행되고 port_hop·decoy·blacklist 는 θ만 넘으면 매 step 실행 → 같은 "intensity" 가 행동마다 다른 의미 |
| 17 | `rl_environment_v10.py:809`, `:906` | 관측 공간을 [0,1]로 선언했지만 last_action 5차원은 [−1,1] 원값 |
| 18 | `rl_environment_v10.py:46` | `seeker_agent_v10.py` 가 있는데 v09 를 import |

## 고치는 순서(제안)

1. 행동 저장: squash 전 값 u 를 저장하고 log-prob 는 u 기준으로 계산(또는 Beta 분포로 교체). 평균의 tanh 제거. KL 은 `((ratio−1) − log ratio).mean()` 로.
2. `seeker_agent_v09.py:793` 를 가산 지연(예: `+= intensity·Δ`)으로 바꾸고, 환경의 scan 비율을 `min(1, ·)` 로 clip.
3. reset 마다 새 시드(episode index 기반). seeker 가 전역 `random` 대신 자기 `self.rng` 만 쓰게.
4. rollout 2,048 step 이상 + minibatch 64~256, truncation 은 V(s_T) 로 bootstrap, 관측 running-mean 정규화, 보상 스케일링.
5. 보상: 행동과 무관한 상수항(base_survival, time_eff, scan_supp)을 제거하거나 potential-based 차분으로 바꾸고, DEFENDED 종료 보상을 남은 step 가치 이상으로.
6. p_def clip 을 넓히거나 sigmoid 로 매끄럽게.
7. 평가: 레벨별 고정 시드 세트(예: 레벨당 20)로, `--seed` 를 모든 rng 에 적용.

1~3 만 고쳐도 같은 에피소드 수에서 학습 신호의 질이 크게 바뀝니다. 다만 그러면 논문의 기존 수치(DES·BR)는 다시 산출해야 합니다.
