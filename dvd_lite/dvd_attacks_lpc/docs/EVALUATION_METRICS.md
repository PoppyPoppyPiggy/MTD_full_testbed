# Reward formulation, resilience metrics and network metrics (revision)

Code: `mtd/multi_mtd_ppo.py` (reward / constraints), `tifs/metrics/resilience.py`, `tifs/metrics/network.py`.
Notebook: `notebooks/tifs_analysis.ipynb` → `~/tifs/results/tifs_analysis.html` (static, no server).
Reference status: **V** = checked against the primary source; **P** = the work exists, but the exact equation or
section number was only seen in a secondary source (check against the PDF before citing the equation); **U** = not confirmed.

## 1. Reward: from a weighted sum to a constrained MDP

**First submission.** r_t = −w_b·breach − λ_c·cost_t + w_d·p_def,t (+ survival / MTD bonus terms).
A constant-action sweep (`tools/reward_sweep.py`, `results/reward_sweep.json`, notebook §6) showed that this
reward ranks always-maximum MTD as optimal. Breach was 0 at every setting, but cost was 2.3–3.7, i.e. 9–14× the
cost of Static (breach 0.007, cost 0.254). The weights, not the attack, decided the policy.

**Revision.** The resource trade-off is stated as a constrained MDP [Altman 1999, V]:

```
max_π  E[ −1{scenario objective reached} ]                          (sparse terminal reward, r_T = −breach)
s.t.   E[ (1/T) Σ_t u_k(a_t) ] ≤ B_k        k ∈ {CC CPU, C2 bytes, legit unavailability, FC param writes}
       c2_gap(a_t) < FS_GCS_TIMEOUT = 5 s   in flight (hard: action mask)        [ArduPilot GCS failsafe, V]
a_t = (l_1..l_9), l_i ∈ {0, 0.5, 0.75, 1}  (all mechanisms at once; product of categoricals)
```

u_k(m, l) are measured per mechanism and level (step 05), minus the no-MTD reference, and expressed as fractions
of the all-at-maximum use. Budgets B_k ∈ {0.1, 0.25, 0.5} are reported as a grid, not tuned.

Solved by PPO-Lagrangian [Ray, Achiam & Amodei 2019, V (tech. report); Stooke, Achiam & Abbeel 2020, V; Tessler
et al. 2019 (RCPO), V; CPO: Achiam et al. 2017, V]:

```
L(π, λ) = J_R(π) − Σ_k λ_k (J_Ck(π) − B_k)
A_t     = A^R_t − Σ_k λ_k A^Ck_t                   (one GAE critic per cost)
λ_k     ← max(0, λ_k + η (Ĵ_Ck − B_k)/B_k)         (dual ascent, η = 0.5, budget-normalised)
```

At the optimum λ_k is the **shadow price** of resource k: the marginal breach reduction bought by one more unit
of budget k [Boyd & Vandenberghe 2004, §5.6 "Perturbation and sensitivity analysis", V. The sub-section numbers
(local sensitivity §5.6.3, price interpretation §5.4.4) are P]. λ_k = 0 means budget k is slack.

Potential-based shaping [Ng, Harada & Russell 1999, V] was evaluated as the alternative (sweep family S2). It
keeps the optimal policy of the base reward unchanged, so it cannot fix a base reward that values cost wrongly.
That is why the revision uses constraints instead.

## 2. Resilience metrics (the paper's contribution)

Performance curve per 1 s window, all measured, no weights:

* Q_c2(t) = continuity × delivery. Continuity is 1 while the last FC heartbeat on the C2 link is ≤ 1.5 s old,
  falling linearly to 0 at FS_GCS_TIMEOUT. Delivery is received / (received + lost) FC packets.
* Q_int(t) = 1 until the end of the first step whose ground truth shows that the real vehicle state changed, then 0.
* Q(t) = Q_c2 · Q_int.

| metric | formula | source |
|---|---|---|
| loss area | Σ_{t_a}^{t_end} (1 − Q(t))·Δt | resilience triangle, Bruneau et al. 2003, Earthquake Spectra 19(4):733–752, doi:10.1193/1.1623497. Citation V. The formula R = ∫[100 − Q(t)]dt is P: it was confirmed in Bruneau & Reinhorn 2007, which attributes it to the 2003 paper. |
| R_norm | Σ Q(t)Δt / Σ TQ(t)Δt, with TQ = 1 | Ouyang, Dueñas-Osorio & Min 2012, Structural Safety 36–37:23–31, doi:10.1016/j.strusafe.2011.12.004. Citation V, ratio form P. |
| R_hrm | (Q(t_end) − Q_d)/(Q_0 − Q_d) | Henry & Ramirez-Marquez 2012, RESS 99:114–122, doi:10.1016/j.ress.2011.09.002. Citation V, notation P. |
| t_detect, t_respond, t_recover, q_min | closed-loop log; recovery means ≥ 95 % of Q_0 for 5 s | definitions after Hosseini, Barker & Ramirez-Marquez 2016, RESS 145:47–61 (review, V) |

Framing: cyber resiliency as the ability to *anticipate, withstand, recover, adapt* [NIST SP 800-160 Vol. 2
Rev. 1, 2021, doi:10.6028/NIST.SP.800-160v2r1, V]; Linkov & Kott 2019 (book doi:10.1007/978-3-319-77492-3, V).
MTD-for-UAV work reports recovery time and mitigation rate (Zhou et al. 2025, arXiv:2506.07392, V; journal and DOI U).
For UAV-swarm resilience metrics: Hu et al. 2025 (Drones 9(8):589, V) and Phadke & Medrano 2022 (Drones 6:340, V).
For MTD effectiveness metrics: Hong & Kim 2016 (TDSC 13(2):163–177, V) and MTTC from Leversage & Byres 2008 (V).
No peer-reviewed paper was found that applies a performance-curve resilience metric to MTD on UAVs, which is the gap we claim.

## 3. Network performance of the C2 link

Measured on the CC radio egress (wlan1). Transit is relative: capture time − FC time_boot_ms, so the clock
offset cancels. The reference stream is ATTITUDE on the dominant FC channel.

| metric | definition | source |
|---|---|---|
| jitter | J = J + (\|D\| − J)/16, D = ΔT between consecutive packets | RFC 3550 §6.4.1 / App. A.8, V |
| IPDV | D_i = T_i − T_{i−1} | RFC 3393, V |
| PDV | T_i − min T (within a clock segment); p50 / p95 / p99 | RFC 5481 (recommends high percentiles), V |
| loss | MAVLink sequence gaps per channel counter | one-way loss concept, RFC 7680, V |
| heartbeat gap | FC HEARTBEAT inter-arrival; count of gaps ≥ 5 s | ArduPilot FS_GCS_TIMEOUT, V |
| tail reporting | p95 / p99 alongside medians | Dean & Barroso 2013, CACM 56(2):74–80, V |

Caveats found while building this:
* The SITL clock steps relative to the host about 1–3 times per run. These steps are detected (|ΔT| > 0.3 s and persistent)
  and excluded, and their count is reported as `fc_clock_steps`.
* The router forwards more than one FC channel, and ArduPilot keeps one sequence counter per channel. A naive
  sequence-gap count produced a false ~20–40 % "loss". With per-counter tracking the measured loss is ~0 %.
* The CC → GCS radio hop is not in these captures. The GCS-side heartbeat gap comes from `tifs/probes.py` (steps 05 and 06).
* Do not quote 3GPP TS 22.125 C2 latency or reliability numbers until Table 7.2-1 has been read in the spec. Only
  the message interval and size were confirmed; the 1 s / 99.9 % figures found belong to the video table.

First measurement on 43 single-attack runs (median): jitter ≈ 1.3 ms, PDV p95 ≈ 6 ms, heartbeat gap max 1.0 s, loss ≈ 0 %.
link_flood raised the bridge throughput p95 to ~800 kbit/s and jitter p95 from ~1.6 to ~2.3 ms.
