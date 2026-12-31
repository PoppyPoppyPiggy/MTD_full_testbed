# PPO results, run e2e_20261217 (p = 0, 10-flow subset, 5 cross-fitted folds)

Source: `/home/user/tifs/e2e/e2e_20261217/results/ppo` (130 reports, third grid, started 06:48 KST 2026-12-18 after
the fixes of EVAL_CRITERIA §11.8-§11.9). Full tables: `results/ppo_grid_stats.md` / `.json` of the run, made by
`tools/ppo_grid_stats.py` (per-cell arms with trajectory-cluster bootstrap CI, paired exact McNemar + trajectory
Wilcoxon, A3 Fisher, seed median/IQR and feasible share, Holm over the main family).

Holm family = member, budget 0.5, {A1, A2, A3} x {best static, threshold, PPO without CTI} (9 tests). Holm was added
after the registration; it is the more conservative reading. Cells with a cluster-CI half-width above 0.05, or fewer
than 400 episodes / 20 trajectories, are marked "below precision" in the full table (§1.1).

## Key numbers (member = allow-listed Wi-Fi insider)

| cell | best static | threshold | PPO (no CTI) | CTI+PPO | CTI+PPO - static [95% cluster CI] | Holm p |
|---|---|---|---|---|---|---|
| b0.5 A1 (58 traj, 1160 ep) | 0.134 | 0.017 | 0.152 | 0.118 | -0.016 [-0.060, 0.023] | 0.036 (Wilcoxon 0.5) |
| b0.5 A2 | 0.713 | 1.000 | 0.649 | 0.566 | -0.147 [-0.270, -0.028] | 1.9e-22 |
| b0.5 A3 (6 traj, 120 ep) | 0.525 | 1.000 | 0.958 | 0.758 | +0.233 [-0.258, 0.708] | 5.1e-4 (Fisher) |
| b0.25 A1 (2 folds, 22 traj) | 0.268 | 0.211 | 0.200 (1 fold) | 0.168 | -0.100 [-0.191, -0.027] | secondary |
| b0.25 A2 | 0.761 | 0.766 | 0.586 (1 fold) | 0.595 | -0.166 [-0.325, -0.039] | secondary |
| b0.75 A1 | 0.017 | 0.017 | 0.132 | 0.048 | +0.031 [0.006, 0.060] | secondary |
| b0.75 A2 | 1.000 | 1.000 | 0.638 | 0.578 | -0.422 [-0.546, -0.303] | secondary |

CTI effect at b0.5 (CTI+PPO - PPO without CTI): A1 -0.034 [-0.080, 0.009] (Holm p 8.3e-5, Wilcoxon 0.21),
A2 -0.084 [-0.163, -0.009] (Holm p 4.7e-15, Wilcoxon 0.03).
Seeds (held-out greedy, A1): b0.5 CTI+PPO median 0.084, IQR [0.034, 0.163]; no CTI 0.165 [0.092, 0.206].
Feasible on validation: b0.25 8 % (CTI) / 2 % (no CTI) of seeds, b0.5 24 % / 36 %; folds without a selected policy:
b0.25 CTI f0, f1, f2; no CTI f0, f1, f3, f4. At b0.25 the two PPO arms share no fold with a selected policy
(CTI: f3, f4; no CTI: f2), so the CTI effect is not tested at that budget.
Outsider: best static A1 = 0.000 at every budget; A2 0.038-0.053; CTI+PPO is not better (A2 b0.25 +0.170
[0.091, 0.251]; b0.5 +0.035 [-0.020, 0.094]).

## Closed loop on the physical testbed (finished 13:31 KST 2026-12-18)

4 scenarios (SC2, SC4, SC6, SC7) x 3 repetitions (attack seeds 201-203, same seed for every arm) = 12 blocks,
Wi-Fi insider, flight context. Arms from fold 0 of member / budget 0.5 / p = 0: CTI+PPO (seed 2, selected-median
rule), best budget-feasible static (MAVLink port hop 0.75 + web port hop 0.5), threshold rule (MAVLink port hop 1.0,
on after 2 CTI-alert windows, latched). Every run valid; no run excluded.

| arm | objective reached | Wilson 95% CI | MTD actions per run (mean +- 95% CI) |
|---|---|---|---|
| no MTD | 12/12 | [0.76, 1.00] | 0 |
| CTI+PPO | 2/12 (SC4 r201, SC6 r201) | [0.05, 0.45] | 26.6 +- 5.1 |
| best static | 1/12 (SC6 r203) | [0.01, 0.35] | 10.6 +- 0.8 |
| threshold | 0/12 | [0.00, 0.24] | 7.9 +- 1.2 |

Cochran Q = 28.5, p = 2.8e-6. Exact McNemar, Holm within the 6 pairs: every MTD arm vs no MTD p_holm <= 0.008;
between MTD arms p_holm = 1.0 (discordant blocks 1-2). The testbed has no power to rank the three MTD arms; it
confirms that each budget-feasible policy stops the scripted (A1-like) campaigns, consistent with the simulator's A1
result (threshold 0.017, CTI+PPO 0.118, static 0.134 at b0.5).

## Manuscript paragraph (EN)

Across five cross-fitted folds with no usage price (p = 0), the benefit of CTI-guided PPO depended on the attacker
and on the budget. Against an adaptive insider that retries a blocked step (A2) at budget 0.5 (58 held-out
trajectories, 1,160 paired episodes), CTI+PPO lowered the breach rate from 0.713 for the best budget-feasible static
vector to 0.566 (difference -0.147, trajectory-cluster 95% CI [-0.270, -0.028]; exact McNemar, Holm-adjusted
p = 1.9 x 10^-22) and from 0.649 for PPO without CTI (-0.084 [-0.163, -0.009]; Holm p = 4.7 x 10^-15), while the
threshold rule failed completely (1.000). Under the tighter budget of 0.25, CTI+PPO also lowered breach against the
scripted insider (A1: 0.168 vs. 0.268, -0.100 [-0.191, -0.027]), although only two of five folds produced a
budget-feasible policy. Against the fixed-order insider with a budget of 0.5 or more, simple policies sufficed: at
0.5 the threshold rule reached 0.017 [0.000, 0.041] against 0.118 for CTI+PPO (Holm p = 3.8 x 10^-30), and at 0.75
and 1.0 the best static vector (MAVLink port hopping at full intensity) reached 0.017 against 0.048 (+0.031 [0.006,
0.060]). Against the best-response attacker (A3) at budget 0.5, the best static vector had the lower point estimate
(0.525 vs. 0.758; Fisher exact, Holm p = 5.1 x 10^-4), but A3 evaluates each policy on a single scenario (six
trajectories), and the cluster interval of the difference includes zero ([-0.258, 0.708]). Against an outsider, the
best static vector already held the scripted attacker at 0.000 and was not improved by PPO. Only 8-24% of CTI+PPO
seeds met the budget on validation at budgets 0.25 and 0.5, which limits the tight-budget result. On the physical
testbed (four scenarios x three attack seeds, the same seed for every arm), the deployed budget-feasible policies
all stopped most scripted campaigns: the objective was reached in 2 of 12 runs under CTI+PPO, 1 of 12 under the
best static vector, 0 of 12 under the threshold rule, and 12 of 12 without MTD (Cochran's Q = 28.5,
p = 2.8 x 10^-6; each MTD arm vs. none, Holm-adjusted exact McNemar p <= 0.008). With 12 blocks the three MTD arms
could not be told apart (Holm p = 1.0), and CTI+PPO issued more MTD actions per run (26.6 vs. 10.6 and 7.9).

## 원고 문단 (KO)

사용 가격이 없는 조건(p = 0)에서 5겹 교차 적합으로 평가한 결과, CTI 기반 PPO의 이점은 공격자 유형과 예산에 따라 달랐다. 예산 0.5에서 막힌 단계를 다시 시도하는 적응형 내부자(A2)를 상대로(보류 궤적 58개, 짝 에피소드 1,160개), CTI+PPO의 침해율은 0.566이었다. 이는 예산 내 최선 고정 벡터의 0.713보다 낮았다(차이 −0.147, 궤적 클러스터 95% CI [−0.270, −0.028], 정확 McNemar Holm 보정 p = 1.9 × 10⁻²²). CTI 없는 PPO의 0.649보다도 낮았다(−0.084 [−0.163, −0.009], Holm p = 4.7 × 10⁻¹⁵). 임계값 규칙은 이 공격자를 전혀 막지 못했다(1.000). 예산 0.25에서는 정해진 순서로 움직이는 내부자(A1)를 상대로도 CTI+PPO의 침해율이 더 낮았다(0.168 대 0.268, −0.100 [−0.191, −0.027]). 다만 이 예산에서 예산을 지키는 정책이 나온 겹은 5겹 중 2겹뿐이었다. 예산이 0.5 이상이고 공격자가 정해진 순서로 움직일 때는 단순한 정책으로 충분했다. 예산 0.5에서 임계값 규칙의 침해율은 0.017 [0.000, 0.041]로, CTI+PPO의 0.118보다 낮았다(Holm p = 3.8 × 10⁻³⁰). 예산 0.75와 1.0에서는 최선 고정 벡터(MAVLink 포트 호핑을 최대 강도로 켬)가 0.017로, CTI+PPO의 0.048보다 낮았다(+0.031 [0.006, 0.060]). 최선 대응 공격자(A3)를 상대로 한 예산 0.5에서는 최선 고정 벡터의 점추정이 더 낮았다(0.525 대 0.758, Fisher 정확 검정 Holm p = 5.1 × 10⁻⁴). 그러나 A3는 정책마다 시나리오 하나(궤적 6개)로 평가하고, 차이의 클러스터 구간이 0을 포함한다([−0.258, 0.708]). 외부자를 상대로는 최선 고정 벡터가 이미 정해진 순서의 공격을 0.000으로 막았고, PPO로 더 나아지지 않았다. 예산 0.25와 0.5에서 검증 단계에서 예산을 지킨 CTI+PPO 시드는 8–24%뿐이어서, 빠듯한 예산에서의 결과는 그만큼 제한적이다. 실제 테스트베드에서는 시나리오 4개와 공격 시드 3개로 평가했고, 모든 팔에 같은 시드를 썼다. 배포한 예산 내 정책은 모두 정해진 순서의 공격 대부분을 막았다. 공격 목표에 도달한 run은 CTI+PPO에서 12개 중 2개, 최선 고정 벡터에서 12개 중 1개, 임계값 규칙에서 12개 중 0개였고, MTD가 없을 때는 12개 모두였다(Cochran Q = 28.5, p = 2.8 × 10⁻⁶; 각 MTD 팔 대 무방어, Holm 보정 정확 McNemar p ≤ 0.008). 블록이 12개뿐이라 세 MTD 팔은 서로 구별되지 않았다(Holm p = 1.0). CTI+PPO는 run당 MTD 동작을 더 많이 실행했다(26.6회 대 10.6회, 7.9회).
