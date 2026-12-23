# PPO 혼합 행동과 이벤트 기반 결정 시점 (2026-12-23)

코드: `mtd/hybrid_ppo.py`. CLI `--action-space hybrid [--decision event|tick] [--tick-s] [--confirm] [--p-conf] [--p-min] [--p-max] [--move-cost] [--actuation-extra-s]`. 테스트: `tests/test_hybrid_ppo.py`.
CMDP(PPO-Lagrangian), 보상, 자원 제약, CTI 관측은 그대로다. 바뀌는 것은 정책이 **무엇을, 언제** 고를 수 있는가다. 아직 학습하지 않았다. 재학습은 효과 행렬 재측정과 사람의 승인 뒤에 한다.

## 1. 문제
지금 행동은 매 1초 창마다 메커니즘별 강도 하나다. 강도는 출처 없는 식 T = 220 − 200·l로 주기만 정한다. 정책은 "얼마나 자주"만 고를 수 있고 "언제"는 고를 수 없다. 실제 폐루프에서 PPO와 고정 정책은 같은 행동(두 hop 상시 on, 런당 이동 0.63회)을 했다 (docs/SIM_REAL_GAP_A2.md).

## 2. 행동 (H-PPO, Fan et al., IJCAI 2019, arXiv:1903.01344)
- 타이밍 모델이 다루는 이동형 메커니즘(ip_shuffle, mav_port_hop, web_port_hop)은 이산 모드와 연속 주기를 함께 고른다.
  - 모드: off / keep / set. set은 주기 P를 적용하고 **지금** 재무작위화한다.
  - 주기: P ∈ [p_min, p_max]. set일 때만 쓴다.
- 나머지 메커니즘은 강도 categorical 그대로다.
- 신경망: 이산 actor와 연속 actor(가우시안, sigmoid로 P에 사상)가 trunk와 상태가치 critic을 공유한다. 각자의 clipped surrogate를 같은 Lagrangian advantage로 업데이트한다. 저장하는 값은 squash 전 z다.
- 비용: 측정된 세 수준(120/70/20 s)을 지나는, 이동률 1/P에 대한 선형식이다. 명시적 이동 한 번의 비용은 이 직선의 이동당 한계 비용이고, `--move-cost`로 바꿀 수 있다. p_min < 20 s는 외삽이며, 빠른 hop 측정이 끝날 때까지 설정값으로 둔다.
- 실행 근거: `tifs/hop.py`는 포트를 HMAC(key, mech|P|slot)로 만든다. 그래서 주기를 바꾸면 포트도 바뀐다. 기본값 `period_change_moves`는 이를 따른다. "지금 이동"을 실제로 구현하려면 epoch 카운터를 추가해야 한다(테스트베드 쪽 작업, 아직 안 함).

## 3. 결정 시점 (SMDP; MTD 시점을 SMDP로 푼 Li & Zheng, arXiv:1905.13293)
- event 모드에서는 CTI의 가장 그럴듯한 단계 또는 다음 기법이 지난 결정 때와 달라지고, 그 상태가 `confirm` 창 동안 확률 ≥ `p_conf`로 유지되면 결정한다. `tick_s` 창이 지나도 결정한다. 그 사이에는 모두 keep이다.
- 확인 조건을 두는 이유: CTI 흐름 정확도는 창별 0.336, 마지막 공격 창 0.919다. argmax 변화만으로 결정하면 잡음에 반응한다.
- GAE는 결정이 지속된 창 수 τ만큼 γ^τ로 할인한다.
- tick 모드에서 tick_s = 1이면 지금처럼 매초 결정한다.

## 4. 한계 (설계로 넘을 수 없음)
- 결정에서 효과까지 ≥ 1.4 s가 걸리고, 재스캔 후 재시도는 0.16 s 만에 온다. 이동으로 재시도를 막을 수 없다 (테스트 `test_a_move_cannot_stop_the_retry_after_a_rescan`).
- 이동이 효과를 내는 경우는 하나뿐이다. 마지막 스캔 이후, 다음 사용 전에 움직여 그 지식을 낡게 만드는 것이다. 예: 정찰이 끝난 뒤 단계 사이 대기 U(5,20) s 안에 이동 (`test_move_now_after_recon_makes_the_first_attempt_stale`). 이동할 때마다 공격자는 전 포트 재스캔(실측 36.8 s)을 해야 한다.
- 수동 관찰 공격자는 관찰 지연 1.2 s(중앙값)로 따라온다. overlap 3 s보다 짧으므로 포트 이동이 거의 무력하다 (ATTACK_SURFACE_MODEL.md).

## 5. 비교군
- 기존: 최적 고정, 임계값, URS.
- 추가: FlipIt 무작위 위상 주기 전략 (van Dijk, Juels, Oprea, Rivest, J. Cryptology 26, 2013, 정리 4). 이동형 메커니즘마다 주기 격자(p_min..p_max, 기하 6점)와 off 중에서 좌표 탐색으로 고르고, 정적 메커니즘은 최적 고정 벡터로 둔다. 학습 런에서 고르고 held-out에서 보고한다. paired 비교와 공격자 수준 표에 포함된다.
