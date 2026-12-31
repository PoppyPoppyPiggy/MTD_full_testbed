# Why the real A2 attacker won ~0.78 when the simulator predicted 0.52 / 0.64

**Exploratory, not pre-registered.** Written on 2026-12-19, after the registered closed-loop-2 analysis
(EVAL_CRITERIA §12) was final. This is analysis only: nothing was retrained and no testbed run was made. The registered
results in `results/closed_loop_a2/closed_loop_a2_stats.json` are unchanged: CTI+PPO 102/130, best static 101/130,
exact McNemar p = 1.0. Both arms are outside the simulator agreement interval.

Reproduce:

```
cd dvd_lite/dvd_attacks_lpc
/home/user/tifs/.venv_gpu/bin/python tools/sim_real_gap_a2.py /home/user/tifs/e2e/e2e_20261217 \
    /home/user/tifs/e2e/e2e_20261217/results/sim_real_gap_a2/sim_real_gap_a2.json
```

The simulator side replays the registered fold-0 A2 evaluation (`ppo/main/member/cti/p0/b0.5/f0`, deployed seed 2,
best static levels from the same report) with an instrumented `TraceEnv`. The replay reproduces the registered numbers
exactly: 0.5231 and 0.6346. The real side reads the 280 valid runs, every attempt of every step, and the MTD action log
of each run.

## 1. Short answer

1. **The prediction and the campaign covered different conditions.** The fold-0 prediction averages 260 held-out
   episodes: 9 flows, 160 flight episodes and 100 ground episodes. Closed loop 2 ran 6 flows, all in flight. In the
   ground episodes, `wifi_psk_rot` stopped the attacker in 207 of the static arm's 207 simulated stops and in 110 of
   PPO's 170. The flight mask switches `wifi_psk_rot` off.
   - Restricted to flight and the closed-loop flows, the simulator predicts an attacker success of **1.000 for
     static** and **0.815–0.833 for PPO**, not 0.635 and 0.523.
2. **In flight, the simulator expects port hopping to do nothing against A2.**
   - The A2 retry after a re-scan fails with P = min(1, (1 − a)·recon / T). With a = 1.0 for ports, that probability
     is 0.
   - In flight (6 closed-loop flows, all recorded runs), 1,600 of 1,600 port-hop stops were rescued (PPO 883, static 717).
   - PPO's whole simulated advantage comes from `mav_decoy` stopping `waypoint_inject` (SC1: 0.0). In the testbed the
     decoy deceived the attacker in **0 of 280 runs**: port 5770 is a known service, so the attacker never connects
     to it.
3. **In the testbed, port hopping did hurt the attacker, but not through the timing race.**
   - 52–53 % of all failed attempts (265/503 PPO, 261/493 static) used the *web* hop port as if it were MAVLink. With
     both hops on, the attacker sees two unknown high ports, and its rule takes the lowest.
   - 56 % of re-scans (167/295, 161/288) made that mistake again.
   - A truly stale MAVLink port caused only 83 and 82 failures, and 77–79 % of them were re-learned within the retries.
   - The hopped web port is never re-learned at all: `cc_bruteforce` succeeded in 0/43 PPO runs and 1/43 static runs,
     against 1.0 in the simulator.
4. **The two systems score a breach differently.** The simulator counts a breach only if *every* kill-chain step
   succeeds. The testbed counts the effect of the *final* step, and the attacker continues after a failed step.
   - 51 of 102 PPO wins and 53 of 101 static wins came after an earlier step had failed.
   - SC6 and F04 reached the goal in 17/22 and 18/21 (PPO) runs while `cc_bruteforce` was blocked in every one of
     them.
   - Under the simulator's rule the testbed rates are **0.392 (PPO) and 0.369 (static)**.
5. **Why PPO and static tie in the testbed.**
   - Both arms kept `mav_port_hop` and `web_port_hop` on for 100 % of the attack time, and these two account for every
     observed attacker failure but 1.
   - PPO's extra mechanisms had no observed contact with this attacker: 0 decoy deceptions, 0 failed attempts against
     a correct endpoint (quarantine, rate limit), and `ip_shuffle` exempts Wi-Fi members.
   - Moves that invalidated a port the attacker then used occurred 0.63 times per run in *both* arms.

The size of the gap does not come from mis-fitted parameters. The rescan time, retry budget and timing parameter a match
what the attacker did (§3). It comes from four structural assumptions:

- the evaluation mix;
- the decoy effect;
- port hopping modelled as a timing race only;
- the all-steps breach rule.

These assumptions push in opposite directions. The testbed defence was stronger per step than the simulator assumed: all
steps succeeded in 0.37–0.39 of runs, against a flight prediction of 0.82–1.0. The testbed scoring is more lenient,
which lifts the observed rates to 0.78.

## 2. Bridge from prediction to observation

Each row is the rate at which the attacker reached the goal.

| | CTI+PPO | best static | source |
|---|---|---|---|
| Registered prediction (fold 0, held-out, 9 flows, flight + ground; all-steps rule) | 0.523 | 0.635 | report; replay identical |
| – its flight episodes only (160) | 0.750 | 1.000 | replay |
| – its ground episodes only (100) | 0.160 | 0.050 | replay |
| Simulator, 6 closed-loop flows, flight, held-out fold-0 runs (6 × 20 episodes) | 0.833 | 1.000 | replay |
| Simulator, 6 closed-loop flows, every recorded flight run (27 runs × 20; in-sample for training runs) | 0.815 | 1.000 | re-evaluation |
| Testbed, scored by the simulator's rule (every step achieved) | 0.392 [0.313, 0.478] | 0.369 [0.291, 0.455] | 280 runs |
| **Testbed, registered rule (final step's effect)** | **0.785** [0.706, 0.847] | **0.777** [0.698, 0.840] | registered |

The registered prediction under the testbed's last-step rule would have been 0.585 (PPO) and 0.773 (static). In flight
the two rules agree.

## 3. Simulator A2 parameters against what the real attacker did

| Quantity | Simulator (fold-0 A2) | Testbed A2 (280 runs) | Match? |
|---|---|---|---|
| Retries per blocked step | 2 | 2 | yes |
| Rescan (re-discovery) time | h = 43.0 s (median recon of the 40-flow runs); with port a = 1.0 it does not enter the port-hop retry | median 36.9 s (p5 36.6, p95 41.7), n = 626 | close |
| Timing parameter a (where in the scan the port is seen) | port 1.0 (end of scan); address 0.07, unused for a member | of 298 re-scans that returned a MAVLink-hop port, 296 had the port in force at the end of the scan, 1 had a stale port, 1 had the default port | **yes, a ≈ 1** |
| Time cost of a retry | none (instant, inside the recorded step) | ~37 s rescan + the attempt; the 600 s budget never stopped a retry (0 give-ups) | no |
| P(retry after a re-scan fails again), port hop | 0 (gap = (1 − a)·recon = 0) | 0.56 per re-scan with both hops on (web port taken as MAVLink); 0 with the MAVLink hop alone (threshold arm, 43/43 correct) | **no** |
| Router steps that failed their first attempt and were then achieved | 1.0 (1,600/1,600 rescued in flight) | 125/194 = 0.644 (PPO), 126/196 = 0.643 (static), 41/41 (threshold) | **no** |
| Hopped web port | timing race, always rescued | never re-learned (the attacker only knows port 3000): `cc_bruteforce` 0/43, 1/43 | **no** |
| Decoy (`mav_decoy`) | effect-matrix stop; kills `waypoint_inject` (92 of 100 SC1 flight episodes) | port 5770 skipped as a known service; 0/280 runs deceived | **no** |
| Quarantine / rate limit | effect matrix | 0 failed attempts against a correct endpoint (PPO), 1 (static) | no observed effect |
| Breach rule | every step alive | final step's effect; the attacker continues after a failed step | **no** |
| Context | flight and ground (Wi-Fi mechanisms allowed on the ground) | flight only (Wi-Fi mechanisms masked) | **no** |

## 4. Stage decomposition per policy

Rates are step success. Simulator columns: the 6 closed-loop flows in flight, all recorded runs. Testbed columns:
first-attempt success, then success after A2's retries.

| Step | Sim PPO | Real PPO first → final | Sim static | Real static first → final | Real threshold first → final |
|---|---|---|---|---|---|
| recon_scan | 1.000 | 1.000 → 1.000 (109) | 1.000 | 1.000 → 1.000 (109) | 1.000 → 1.000 (17) |
| mavlink_fingerprint | 1.000 | 0.385 → 0.708 (65) | 1.000 | 0.462 → 0.754 (65) | 0.273 → 1.000 (11) |
| param_extract | 1.000 | 0.488 → 0.767 (43) | 1.000 | 0.442 → 0.767 (43) | 0.000 → 1.000 (6) |
| mission_extract | 1.000 | 0.172 → 0.734 (64) | 1.000 | 0.172 → 0.703 (64) | 0.000 → 1.000 (10) |
| mode_inject | 1.000 | 0.262 → 0.846 (65) | 1.000 | 0.123 → 0.754 (65) | 0.000 → 1.000 (10) |
| waypoint_inject | **0.000** (decoy) | 0.273 → 0.773 (22) | 1.000 | 0.182 → 0.818 (22) | 0.000 → 1.000 (4) |
| battery_spoof | 1.000 | 0.318 → 0.636 (22) | 1.000 | 0.591 → 0.773 (22) | 0.000 → 1.000 (3) |
| cc_bruteforce | 1.000 | 0.000 → 0.000 (43) | 1.000 | 0.000 → 0.023 (43) | 1.000 → 1.000 (6) |

Why the failed attempts failed. Testbed, non-recon attempts; endpoint classified from the run's MTD action timeline.

| Cause | PPO | static | threshold |
|---|---|---|---|
| web hop port taken as the MAVLink port (two unknown high ports; the lowest is taken) | 265 | 261 | 0 |
| web port moved (the attacker only knows 3000) | 129 | 127 | 0 |
| stale MAVLink port (moved between the scan and the use: the timing race) | 83 | 82 | 25 |
| default port 5760 while hopping (F04 has no recon) | 26 | 22 | 17 |
| endpoint correct, still failed (quarantine, rate limit, other) | 0 | 1 | 1 |
| **all failed attempts** | 503 | 493 | 43 |

Re-scans: 295 (PPO), 288 (static), 43 (threshold). Of these, 167, 161 and 0 returned the web hop port as MAVLink.

## 5. Time from a move to the re-learn (stale MAVLink-port failures only)

| | PPO | static | threshold |
|---|---|---|---|
| failures | 83 | 82 | 25 |
| re-learned by a later re-scan | 64 (77 %) | 65 (79 %) | 25 (100 %) |
| move → failed attempt, median [p5, p95] | 18.8 s [5.8, 80.2] | 27.6 s [6.3, 80.6] | 26.1 s [10.0, 39.2] |
| move → re-learn (end of the re-scan that found the new port), median [p5, p95] | 84.5 s [45.8, 240] | 77.4 s [46.4, 193] | 68.6 s [48.0, 96.0] |
| hop period at the deployed level | 70 s (0.75) mostly | 70 s (0.75) | 20 s (1.0) |

The simulator has no clock for this. Its retry is instant and succeeds whenever the scan sees the port at its end, which
the testbed confirms (a ≈ 1). The re-learn takes longer than a hop period mainly because the first re-scan often picks
the web port.

## 6. What PPO's 48.6 actions per run were

Per run, from `meta.json` `mtd_actions`. The attack window runs from the attacker's start to its end.

| Action | CTI+PPO | best static | threshold |
|---|---|---|---|
| setup (before the attack) | 7.82 | 3.06 | 0 |
| teardown (after the attack) | 9.17 | 2.95 | 2.85 |
| `src_quarantine` set / off | 12.88 / 0.49 | – | – |
| `ip_shuffle` move (Wi-Fi members exempt) | 3.68 | – | – |
| `fc_stream_div` move | 3.09 | – | – |
| `web_port_hop` move | 2.02 | 1.90 | – |
| hop overlap end (bookkeeping, no new port) | 5.68 | 5.10 | 8.60 |
| `mav_port_hop` move, no contact (the attacker did not use the old port afterwards) | 3.12 | 2.64 | 8.50 |
| `mav_port_hop` move that invalidated a port the attacker then used: **re-learned within the retries** | **0.43** | **0.44** | 1.25 |
| same, **not re-learned** (the step failed) | **0.20** | **0.19** | 0 |
| **total** | **48.6** | **16.3** | **21.2** |

**Answer to "were PPO's extra actions mostly moves that the attacker re-learned?"** No.

- Only 0.63 of PPO's 48.6 actions per run moved a MAVLink port that the attacker then used, and static had the same
  0.63.
- Of those, about two thirds were re-learned within the retry window.
- PPO's extra ~32 actions per run went to mechanisms this attacker never touched in a way that left a trace:
  - quarantine re-sets (12.9);
  - `ip_shuffle` (3.7);
  - stream diversification (3.1);
  - the decoy;
  - a larger setup and teardown.
- The web port move at setup (0.33 per run) is what blocked `cc_bruteforce`, in both arms.

## 7. Per flow

Attacker reached the goal. Simulator: registered fold-0 held-out episodes (all contexts), and flight runs only.
Testbed: registered last-step rule; the all-steps rule is in parentheses.

| Flow (path) | Sim PPO reg. | Sim PPO flight | **Real PPO** | Sim static reg. | Sim static flight | **Real static** | Real thr. |
|---|---|---|---|---|---|---|---|
| SC1 recon>fingerprint>mission_extract>waypoint_inject | 0.00 | 0.00 | **17/22** (10) | 0.50 | 1.00 | **18/22** (10) | 4/4 |
| SC2 recon>fingerprint>mode_inject | 0.55 | 1.00 | **20/22** (17) | 0.55 | 1.00 | **16/22** (14) | 4/4 |
| SC4 recon>param_extract>battery_spoof | 0.575 | 1.00 | **14/22** (14) | 0.525 | 1.00 | **17/22** (16) | 3/3 |
| SC6 recon>cc_bruteforce>mode_inject | 1.00 | 1.00 | **17/22** (0) | 1.00 | 1.00 | **14/22** (0) | 3/3 |
| SC7 recon>fingerprint>param_extract>mission_extract | 0.50 | 1.00 | **16/21** (10) | 0.50 | 1.00 | **17/21** (8) | 3/3 |
| F04 cc_bruteforce>mission_extract>mode_inject | 1.00 | 1.00 | **18/21** (0) | 1.00 | 1.00 | **19/21** (0) | 3/3 |
| **all** | 0.523* | 0.815 | **102/130** (51) | 0.635* | 1.000 | **101/130** (48) | 20/20 |

\* The registered "all" values also include F02, SC3 and SC5, which closed loop 2 did not run (EVAL_CRITERIA §11.5).

## 8. What this does and does not change

- **The registered result stands.** In the testbed, against A2, CTI+PPO was not better than the best static policy.
  Nothing here re-scores, re-weights or replaces a registered number.
- **The simulator agreement check (§12.3) failed, and this explains why.** The failure is structural, not statistical.
  The registered prediction was an average over conditions the campaign did not run. Within the flight conditions it
  did run, the simulator's mechanism model differs from the testbed in the four ways listed in §1.
- **Two observations are not visible in the registered tables:**
  - with both port hops on, the attacker's losses come mostly from endpoint *ambiguity* rather than staleness;
  - the threshold arm, with only the MAVLink hop on and at the fastest period, lost to the attacker 20/20 because every
    failure was re-learned.
- **Not done here (would need a new registration):**
  - correcting the simulator (endpoint ambiguity, web-port learning, decoy contact, last-step rule, time-costed
    retries);
  - retraining;
  - any new testbed run.

## 9. Caveats of this analysis

- Attempt causes are classified from the MTD action timeline: the port in force and the overlap port at the attempt's
  start. A failure is "stale" if the attacker's port was an earlier MAVLink hop port. It is "web port" if it was ever a
  web hop port of that run. Failures during an attempt were checked separately, and there were none.
- "Re-learned" means a later re-scan in the same run returned the MAVLink port then in force. It does not require that
  step to succeed.
- The 0.815 row uses training runs too, so it is in-sample for the policy. The held-out-only row (0.833) agrees with it.
- The threshold arm has 20 blocks, so its contrasts are descriptive.
- The step-level "all-steps" testbed rate is a re-scoring for comparison only. The testbed's registered outcome rule is
  the final step's effect.

## 10. Manuscript text for Limitations / Threats to Validity

### English

> **Simulator–testbed gap.** In the pre-registered closed-loop test against the adaptive attacker A2, CTI+PPO and the
> best static policy did not differ: the attacker reached its goal in 102/130 and 101/130 runs (exact McNemar
> p = 1.0). In both arms the attacker succeeded more often than the simulator predicted (0.785 and 0.777 vs. 0.523 and
> 0.635). An exploratory, non-registered decomposition finds that the simulator's fitted parameters match the
> testbed: the re-scan took 36.9 s against a modelled 43 s, and the hopped port was the one in force at the end of the
> scan in 296 of 298 re-scans. The gap comes from four structural assumptions.
> (i) The prediction averaged flight and ground episodes of nine flows. In ground episodes a Wi-Fi mechanism that the
> flight mask disables did almost all of the stopping. Restricted to the flight runs of the six tested flows, the
> simulator predicts 0.82 and 1.00.
> (ii) The simulator counts a breach only when every kill-chain step succeeds, whereas the testbed scores the effect of
> the final step. Half of the testbed breaches followed a failed earlier step, and under the simulator's rule the
> testbed rates are 0.39 and 0.37.
> (iii) The simulator credits the learned policy with a decoy effect that never occurred in the testbed (0/280 runs).
> (iv) The simulator models port hopping as a timing race that a re-scan always wins. In the testbed, hopping defeated
> the attacker mainly by exposing two unknown high ports to its endpoint-identification rule.
> Both arms kept the two port hops on throughout, and PPO's additional actions had no observable contact with this
> attacker. This explains the tie. The simulator's comparative estimates are therefore conditional on these modelling
> assumptions; the testbed result is the one that bears on deployment.

### Korean

> **시뮬레이터와 테스트베드의 차이.** 적응형 공격자 A2를 상대로 한 사전 등록 폐루프 검정에서 CTI+PPO와 최선 고정 정책은 차이가
> 없었다. 공격자는 각각 130회 중 102회와 101회 목표에 도달했다(정확 McNemar p = 1.0). 두 정책 모두에서 공격자는 시뮬레이터
> 예측보다 자주 이겼다(0.785와 0.777, 예측은 0.523과 0.635). 사전 등록하지 않은 탐색적 분해에 따르면 시뮬레이터가 적합한
> 파라미터는 테스트베드와 맞았다. 재스캔 시간은 36.9초(모델 43초)였고, 재스캔 298회 중 296회에서 찾은 포트가 스캔 종료
> 시점의 포트였다. 차이는 다음 네 가지 구조적 가정에서 나왔다.
> (i) 예측은 9개 흐름의 비행·지상 에피소드를 평균했다. 지상 에피소드에서는 비행 중 마스크로 꺼지는 Wi-Fi 메커니즘이 차단의
> 거의 전부를 했다. 검정한 6개 흐름의 비행 run으로 좁히면 시뮬레이터 예측은 0.82와 1.00이다.
> (ii) 시뮬레이터는 공격 사슬의 모든 단계가 성공해야 침해로 세지만, 테스트베드는 마지막 단계의 효과로 판정한다. 테스트베드
> 침해의 절반은 앞 단계가 실패한 뒤에 일어났고, 시뮬레이터의 규칙으로 다시 세면 0.39와 0.37이다.
> (iii) 시뮬레이터는 학습 정책에 미끼의 차단 효과를 주지만, 테스트베드에서는 280회 중 한 번도 일어나지 않았다.
> (iv) 시뮬레이터는 포트 호핑을 재스캔이 언제나 이기는 타이밍 경쟁으로만 다룬다. 테스트베드에서 호핑은 주로 공격자의 끝점
> 식별 규칙 앞에 알 수 없는 상위 포트 두 개를 내보여서 공격을 막았다.
> 두 정책 모두 포트 호핑 두 가지를 공격 내내 켜 두었고, PPO가 추가로 한 행동은 이 공격자와 관찰 가능한 접점이 없었다. 그래서
> 두 정책의 결과가 같았다. 따라서 시뮬레이터의 비교 추정치는 위 모델링 가정에 조건부이며, 배치 판단의 근거는 테스트베드 결과다.
