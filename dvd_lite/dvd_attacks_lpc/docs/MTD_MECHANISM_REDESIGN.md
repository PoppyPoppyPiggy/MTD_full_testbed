# MTD mechanism redesign: access control and moving separated (registered 2026-12-24, before any new result)

Why: §20/§22 showed the best fixed policy is ip_shuffle at its maximum rate. The code audit below shows that this "move" mostly works as an allow-list block, and that legitimate clients are exempt, so its legitimate cost is about 0. The person (2026-12-24): "ip 변경이 mtd 핵심이 아니잖아 그거 판단해서 해". Code basis: mtd_internal/multi_mtd.py `_apply`, at PR 4 head.

## 1. Audit: what each mechanism really does

| mechanism | what moves or blocks | allow-list exempt? | old endpoint | established sessions | vs allow-listed member |
|---|---|---|---|---|---|
| ip_shuffle (registered) | **REJECT on the published IP for every non-member** (block), plus a fresh alias that no legitimate client uses (move) | yes. Members keep the published IP, so the legitimate cost is about 0 | alias deleted at once, no overlap | sessions to the old alias are lost | no effect (7/7 achieved) |
| mav_port_hop, web_port_hop | port remap, key-derived (tifs/hop.py) | **no**: every client follows the key | kept HOP_OVERLAP_S = 3.2 s | kept | raced (observe delay vs overlap) |
| mav_decoy | non-members redirected to a fake autopilot | yes (inherent: members know the real endpoint) | n/a | n/a | no effect |
| rate_limit | per-source rate cap (hardening) | yes | n/a | n/a | no effect |
| src_quarantine | **pure allow-list ACL**, both directions | yes (that is the mechanism) | n/a | n/a | no effect |
| fc_stream_div | stream rates | n/a | n/a | n/a | no-op in closed loop 2: excluded |
| wifi_psk_rot, wifi_chan_hop | link credentials / channel | no | n/a | link drops | ground only |

Findings:
- **The 0 cost comes from exceptions.** ip_shuffle, mav_decoy, rate_limit and src_quarantine are all priced at about 0 for legitimate users, because the allow-list exempts them. For src_quarantine, decoy and rate_limit that is their design. For ip_shuffle it is not: a real address-moving defence makes its legitimate clients follow the address. In RHM/OF-RHM (Jafarian, Al-Shaer, Duan, HotSDN 2012) clients use names translated to the current virtual IP; in MT6D (Dunlop et al., MILCOM 2011) both ends derive the address from a shared key. Either way, the clients pay a re-resolve or reconnect per move. These references are to be checked with a citation tool before they go into the paper.
- **Block and move are mixed in only one mechanism.** ip_shuffle's published-IP REJECT is the same kind of action as src_quarantine, restricted to the service ports. It is the reason ip_shuffle "wins".
- **Overlap differs.** The port hops keep the old port for 3.2 s and keep established sessions. ip_shuffle drops the old alias at once.
- **Member immunity is shared.** No allow-list-based mechanism can act on an allow-listed member. Against a member, only key-synchronised moves (the port hops, a keyed IP move) and the link mechanisms act.

## 2. Decisions

- **D1. Access control is its own mechanism.** The allow-list block lives only in src_quarantine, which already exists and is choosable. The keyed ip_shuffle carries no block.
- **D2. ip_shuffle stays in the action space as a keyed move.** Address randomisation is a standard MTD (RHM, MT6D), so removing it would be a choice made to help PPO, which is not allowed. It is redesigned MT6D-style, as the port hops already are:
  - The address is NET3.(100 + HMAC(key, "ip_shuffle", P, slot) mod 100), with key-holding clients (the GCS) computing it themselves. There is no DNS in the testbed, and DNS would give the address to a member who can query it.
  - The old alias is kept for HOP_OVERLAP_S, and established sessions are kept.
  - No allow-list exemption.
  - Its effect and cost come from new rows (§4). In the sim it is selected with `--ip-shuffle-design keyed --mech-rows ip_shuffle=ip_shuffle_move`. The legacy rows stay for reproduction.
- **D3. The ACL as a common posture.** Every result is also reported with the allow-list on in every arm (`--force-on src_quarantine@1.0`, cost charged to all arms). That shows how much is left for MTD once a static ACL is in place.
- **D4. Threat model consequences, stated in advance.**
  - Against an outsider that a static ACL fully stops, MTD has nothing left to do. The paper must say so instead of crediting MTD.
  - The setting where MTD can matter is an attacker inside the ACL who lacks the MTD key: a Wi-Fi PSK member.
  - Against such a member who observes traffic, an endpoint move works only while the old endpoint is gone before the observer catches up. That means overlap < observe delay, but the legitimate reconnect needs overlap ≥ 3.11 s (measured max), and the observe delay is a median of 1.9 s. A passive member is therefore expected to defeat all endpoint moves, so all arms should tie in that setting.

## 3. Comparisons (sim only; no closed loop)

The §20 command is used throughout: A2, R primary, budgets 0.25 and 0.5, seeds 0–9, val 20 %, `--exclude fc_stream_div`, `--const-rate-search fine`.

| id | threat | mechanisms | role |
|---|---|---|---|
| E1 | outsider_active | keyed ip_shuffle; ACL choosable (src_quarantine) | **primary** |
| E2 | outsider_active | E1 + `--force-on src_quarantine@1.0` | required secondary (what is left after an ACL) |
| E3 | member_passive (+ observe-delay samples) | keyed ip_shuffle, member raced | required secondary |
| E4 | outsider_active | E1 without ip_shuffle (`--exclude ip_shuffle`) | ablation |
| E5 | outsider_active | legacy ip_shuffle rows (registered design) | reproduction |

Decision rule: the same as §20 (RATE_RETRAIN_PLAN §5) on E1 at budget 0.5. PPO beats both the fine constant rate and the fine myopic rule only if all of these hold:
- the Holm-adjusted lower CI bound of ΔR is above 0;
- ΔR ≥ 0.01;
- PPO is feasible on the test runs;
- the breach upper CI is at most +0.02.

E2–E5 are reported with the same statistics and make no claim of their own.

Predictions written now:
- **E1:** if src_quarantine's legitimate cost stays at about 0, the ACL dominates and the tie returns. If so, the result is reported as such.
- **E2:** close to a tie at breach ≈ 0 against the outsider.
- **E3:** breach ≈ 0.9 for every arm.

## 4. Measurements (WSL thread; rows named so they map 1:1 to the sim)

| id | rows (effect: mech, tech, achieved, context; resources: mech, level, context, RESOURCES, c2_gap_s) | n |
|---|---|---|
| M1 | `ip_shuffle_move@{0.5,0.75,1.0}` resources: the GCS follows the keyed address. legit_unavail = C2-down time / run time; c2_gap_s = the max gap of any move; cpu and bytes as for the other rows | ≥ 30 moves per level |
| M2 | effect rows `none`, `ip_shuffle_block@1.0` (published-IP REJECT, no move), `ip_shuffle_move@{levels}` (keyed move, no block), `ip_shuffle@{levels}` (legacy block+move), against outsider A2, on the techniques ip_shuffle is credited with | 3 each |
| M3 | attacker relearn of a moved address: duration of the /24 alias sweep for the service ports, and the probability that the sweep finds the current alias before the next move (the timing model's p_learn for "address", per recon kind) | 10 |
| M4 | src_quarantine's legitimate cost when a legitimate source is not on the list (e.g. a second GCS or a failover address): **assumption until measured**. Without it, E1's ACL cost is 0 by construction, and the report must say so | — |

If `ip_shuffle_block` matches src_quarantine on those techniques (same achieved counts), no new slot is needed and D1 holds as written. If it does not match, the block-only rows are reported next to src_quarantine, and the action space is not changed after the results are seen.

## 5. Code (PR 4)

- `--mech-rows slot=variant`: effect and resource rows of a measured variant are used for a slot, and the slot's own rows are dropped.
- `--ip-shuffle-design legacy|keyed`. keyed: no member exemption in the timing race, and the run is refused without `--mech-rows ip_shuffle=…`.
- `--force-on mech@level`: a floor every arm has, including URS's projection; in rate mode only static mechanisms can be forced.
- The missing-effect check refuses any keyed-variant cell that has not been measured.

## 6. All mechanisms together, not ip_shuffle alone (person, 2026-12-24: "모든 MTD 기술 적용이지 ip 만으로 모든게 이뤄저서는 안되는거")

- **Coverage.** `tools/mechanism_coverage.py EFFECT.json OUT.json [--mech-rows ...]` produces a table of which mechanism stops which technique (stop per level and context, plus the no-MTD rate). It is published with every result. Endpoint moves also act through the timing race, and that is marked in the table.
- **Contribution of each mechanism**, at budget 0.5 under E1:
  - *leave-one-out*: `--exclude m` for each m in {ip_shuffle, mav_port_hop, web_port_hop, rate_limit, src_quarantine, mav_decoy};
  - *only-one*: `--only m`.
  - The fine constant-intensity policy is the yardstick: `--seeds 0` runs the baselines only and takes minutes.
  - PPO is also trained with ip_shuffle left out (E4).
  - Reported: ΔR and Δbreach against all-mechanisms.
- **Rule written now:** if one mechanism alone reaches the all-mechanisms R within 0.01, the paper says that a single mechanism suffices under this threat model. It is not hidden.
- **Excluded or restricted:**
  - fc_stream_div is excluded from every arm. It was never applied in closed loop 2 (572 moves, none acknowledged). It is reported as "implemented but not realised".
  - wifi_psk_rot and wifi_chan_hop are masked in flight by the safety rule (C2 link loss). They act only in ground windows, and results are reported per context.

## 7. Continuous intensity for every mechanism (person: "선택이 아닌 강도 조정 동적")

- **The action** is, at every decision epoch, an intensity for **all** mechanisms at once. There is no choice of which mechanisms to use and no on/off action.
- **The moving mechanisms** (ip_shuffle keyed, mav_port_hop, web_port_hop) take ρ = u·ρmax on a Poisson schedule.
- **Every other mechanism** takes u ∈ [0, 1]. It is realised by time-sharing between the two measured levels a ≤ u ≤ b: each window uses b with probability (u − a)/(b − a), drawn from common random numbers. Effect and cost are therefore mixtures of measured settings. The flag is `--static-intensity continuous`, the default; `levels` reproduces §20.
- **What u means physically** (the PC implements the new meanings behind a flag; levels 0.5, 0.75 and 1.0 are measured):
  - rate_limit: the cap, conn/s = 10(1.5 − u) and pps = 400(1.5 − u).
  - mav_decoy: the probability u that a non-member MAVLink connection is redirected to the decoy (iptables statistic).
  - src_quarantine: the probability u that a non-member NEW connection is dropped; 1.0 is the full ACL.
  - wifi_*: the rotation or hop rate (ground only).
- **The policy network** has a Gaussian head for every mechanism (no categorical head in continuous mode). PPO-Lagrangian runs over SMDP decision epochs as before.
- **Baselines use the same action space:**
  - Fine constant intensity: rates by bisection and golden section, and static intensities tuned by the measured levels plus a golden section.
  - Closed-form myopic rates on top of the constant baseline's tuned static intensities. The closed form sets **only the movers' rates** from the CTI belief; it does not choose static intensities from CTI. This is stated as a limit of that baseline in the paper. Its μ is reported with its trace; ties go to the higher μ, so a reported μ = 1000 means the movers add nothing at any price, not a search ceiling.
  - URS over the measured levels.
- **The CTI link:**
  - The observation carries the CTI's current-technique (pt_), stage (ps_) and next-technique (pn_) posteriors.
  - PPO learns the map from belief to intensities.
  - The closed-form rule uses the explicit map relevance_i = Σ_t b_t · stop_i(t), through the coverage table.
  - CTI's contribution is measured as PPO minus the same PPO trained and evaluated with `--obs-mask cti` (CTI inputs replaced). The same paired-R statistics are used, and it is reported as a secondary comparison.

## 8. Runs (sim), sized to about 3 h

| run | flags beyond the §20 command (`--static-intensity continuous` default) | seeds |
|---|---|---|
| E1 | `--ip-shuffle-design keyed --mech-rows ip_shuffle=ip_shuffle_move` | 0–9, budgets 0.25 and 0.5 |
| E1-noCTI | E1 + `--obs-mask cti` | 0–9, budget 0.5 |
| E2 | E1 + `--force-on src_quarantine@1.0` | 0–9, budget 0.5 |
| E3 | E1 with `--attack-surface member_passive --observe-delay-samples OD` | 0–9, budget 0.5 |
| E4 | E1 + `--exclude ip_shuffle` | 0–9, budget 0.5 |
| C-loo, C-one | E1 + `--exclude m` / `--only m`, `--seeds 0` (baselines only) | — |

Each (run, budget, seed) is its own `--seed-list s` process. The merge then uses `--from-seed-dirs`. The primary decision is E1 at budget 0.5, under the §3 rule.

## 9. Threat-model change after the pilot (2026-12-25, registered before any result of it)

**Why (pilot, topports, exploratory):** at budget 0.5 the constant baseline and the closed form both put src_quarantine at 1.0 and every mover at 0, giving R = 1.0 and breach 0. Against an outsider that is not on the allow-list, a source ACL with zero legitimate cost (M4) defeats the whole threat model. This is the same structural shortcut §1 removed from ip_shuffle. It is not MTD, so a policy comparison under it carries no information. This change is made **after** the pilot and is labelled as such.

**Attacker types**
- `outsider_active` (unchanged): wired or joined segment, active full scan, not allow-listed.
- `member_active` (new, `tifs/attack_surface.py`): a PSK holder after the DVD Wifi Analysis & Cracking step, scanning actively over Wi-Fi. It is allow-listed, so the ACL and the allow-list exemptions don't stop it. Its timing comes from the timing file fields `recon_extra_fullscan_wifi_s.samples` (extra time of the Wi-Fi full scan over the recorded recon, s) and `p_learn.fullscan_wifi.<mover>.p`. The run refuses if either field is missing.
- Spoofing an allow-listed source is left out: TCP needs the replies, so it needs an on-path position the DVD scenarios don't have.

**Effect rows:** tagged `"standing": "outsider" | "member"`. `--effect-standing` keeps one standing plus untagged rows. Mixed tags without a choice are refused, and so is a standing that differs from the profile's.

**Arms:** the ACL is forced on in every arm (`--force-on src_quarantine@1.0`). The comparison is intensity control on top of it.

**Gates before the mixed population (d) is coded**
- G1: the movers stop an active-scanning Wi-Fi member (smoke test, n=2 per mover, at 1.0).
- G2: CTI tells an outsider window from a member window offline, per window.
If either gate fails, (d) cannot show a difference and is not run.

**(d), if both gates pass**
- A per-episode CRN draw of the type, hidden from the policy.
- Mix ratio (assumption): 0.5 for the main run, 0.25 and 0.75 for sensitivity. Results are reported per type.

**Predictions (registered now)**
- P1, outsider alone with the ACL forced: every arm ties at R ≈ 1 (the ACL stops it). Reported, not a test.
- P2, member alone: only the movers and the Wi-Fi mechanisms act. PPO beats the fine constant rate only if CTI's stage signal varies during the member's attack. Given §22 (CTI nearly constant during the attacks the movers stop), the expected result is a tie, |ΔR| < 0.01.
- P3, mix: a gain over the constant rate is possible only if CTI separates the types (G2). Mover cost then goes to member episodes. Expected ΔR ≤ +0.02, and a tie is not excluded. The decision rule is that of §20.

**Gates passed (PC, 2026-12-25).**
- G1: against an active Wi-Fi member, mav_port_hop@1.0 does not stop it (4/4 breach). web_port_hop@1.0 does: 1/2 breach, through a possible rule-swap gap that the PC is checking. Keyed ip_shuffle lets 1/6 through.
- G2: the wired-only CTI is blind to members (AUC 0.5). The pooled wired + Wi-Fi CTI separates outsider from member at AUC 1.0, 0.93 and 0.80 at 10, 30 and 60 s.
- The mix therefore uses the pooled CTI trace (PRED with column `attacker_type`). E-E main stays on cti_live, as registered.

**Code (PR 4)**
- `--attack-surface-mix outsider_active:0.5,member_active:0.5`.
- Each type has its own effect rows (its standing), its own timing race, and its own relearn times (`relearn_s` / `relearn_s_member`).
- The member's measured Wi-Fi full-scan duration (`recon_s_wifi_member.samples`) replaces recorded recon + extra.
- Untyped traces: the type is a CRN draw per episode.
- Typed traces (`attacker_type`): training draws the type from the weights. Evaluation replays each held-out run `round(reps · w_t N / n_t)` times, so each type's share of episodes matches its weight.
- The type never enters the observation. Reports carry `by_type` and `type_ep`.
- Limitation: the trajectory-cluster bootstrap resamples runs, so the type share varies across resamples. That makes the intervals somewhat wider; it does not bias them.
