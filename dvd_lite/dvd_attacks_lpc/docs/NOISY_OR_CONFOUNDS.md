# Noisy-OR "interference" in the closed loop: confound check

Question. `tools/effect_analysis.py` (section 3, noisy-OR) finds that 20 of the 71 closed-loop attack steps with at least 2
"active" mechanisms achieved their goal, while independent blocking (product of single-mechanism stop probabilities from
the effect matrix) predicts about 0. Five (technique, active set) combinations are Holm-significant. Before this is called
an interaction, this report checks timing, rule conflicts, path, re-discovery and definition/setup mismatches step by step.

Sources (read-only): 28 runs in `data/mtd_closed_loop/*/meta.json` (rep0; `steps`, `mtd_log`, `mtd_actions`), `br.pcap` and
`wifi.pcap` of every run, `results/mtd_effect_matrix_r5.json` (interim: 1 complete repetition, 120 rows used), and the code
on branch cti-flow39-gpu. Scripts: scratchpad `q308_steps.py` (per-step timeline plus pcap), `q311_leak.py` (rule-conflict test),
`q314_final.py` (classification). Machine-readable result: `noisy_or_confounds.json`.

## 1 Result in one paragraph

**Timing explains all 20 achieved steps. No step is left as a true interaction.** In every achieved step the outcome was
decided at +0.12 to +2.35 s after `t_start`. In one threshold run it was decided at +61.8 s, during an off-gap of the
policy. The blocking mechanism (`src_quarantine`, the only one with S = 1 for recon_scan) first took effect at +2.71 to
+6.66 s. `closed_loop_obs` nonetheless counts it as "active" for the whole step. The model counts a mechanism as active
when it appears in the decision before `t_start` or in any decision in (t_start, t_end]
(`tools/effect_analysis.py:234-240`). The decision time is taken as t_capture_start + t_rel + 0.4 s, which is about
0.7 s before `t_start`. That ignores the 2.9 to 3.6 s it takes to apply the mechanisms one after another.

The same noisy-OR can be re-evaluated with the set of mechanisms that were actually in force at the decisive moment
(taken from `mtd_actions` timestamps and pcap). This gives O = 20 against E = 27 over the 71 steps. Each of the 20 achieved
steps gets a prediction of 1.0. The 7-step excess in E comes from blocked steps where a mechanism arrived after first
contact (see 3.6). The original model gives O = 20 against E = 0.0.

## 2 Why the mechanisms arrive late (setup, not interaction)

| Factor | Evidence |
|---|---|
| The control loop starts only when the attacker starts | `mtd/closed_loop.py:163-166`: `time.sleep(20)` (benign period), then `att.start()`, and only then the decision loop. The first `mtd_log` entry of every run has `t_rel=19` and `skipped_windows=18`. As a result, even `static_all` is not in force before the attack. In the effect matrix the mechanism is applied before the attack: `mtd_internal/measure_mtd_effect.py:53-61` runs `mm.step(a)`, sleeps 1.0 s, runs the legit probes, and only then starts `run_attack`. |
| Mechanisms are applied sequentially in MECHS order | `mtd_internal/multi_mtd.py:188` loops `for i, mech in enumerate(MECHS)`. `src_quarantine` comes 6th of 7. `mav_decoy` blocks the loop for about 1.4 s (`dvd_internal_mtd.py:92-97`: docker cp, docker exec and `time.sleep(1.0)`). The first `static_all` step takes `mtd_step_ms` = 2915 to 3612 ms. Measured `src_quarantine` in force at +2.71 to +3.67 s (static_all), +2.34 to +4.03 s (ppo) and +2.92 to +6.66 s (threshold). |
| The attacker is fast | The first nmap packet reaches the bridge at +2.09 to +2.35 s (docker exec plus nmap start-up). The first SYN-ACK from 10.13.0.3 arrives in the same 10 ms. Connection-based tools connect at +0.06 to +0.7 s. |
| Threshold policy toggles | `pt_benign` flips around 0.5. All 7 mechanisms are reverted and re-applied 4 to 18 times per step (`n_off_in_step`), leaving off-gaps of several seconds. |

## 3 Checks requested

### 3.1 Timing (per step, table in section 4)
Every one of the 20 achieved steps was decided before `src_quarantine`, and before any other mechanism with S > 0 for
that technique, was in force. In the 7 `static_all` recon steps, the mechanisms in force at the decisive SYN-ACK were
`ip_shuffle`, `mav_port_hop`, sometimes `mav_decoy`, and in 3 runs `web_port_hop`. None of them stops recon_scan in the
matrix: ip_shuffle 2/2 achieved, mav_port_hop, mav_decoy and web_port_hop 1/1 achieved. ip_shuffle protects only
`SERVICES = 5760,3000,554,8554` plus 5770 (`multi_mtd.py:44,108-109`), so 10.13.0.3:22 stays open. That port alone
satisfies the recon criterion `open_ports[10.13.0.3]` non-empty (`tifs/attacks/success.py:24`).

Moving mechanisms: at level 1.0 the period is 20 s (`move_period_s`). In `static_all` the observed moves are at
+0.3/+20.8/+40.9 s (ip_shuffle), with mav_port_hop and web_port_hop about 0.2 s and 2 s later. The phase is irrelevant
because each step was decided before the first move, or in an off-gap.

### 3.2 Rule state and rule conflicts
- Every mechanism has its own chain. The filter chains are hooked with `-A INPUT` when they are first created
  (`multi_mtd.py:73`), in CHAINS order: TM_IP_SHUFFLE, TM_MAV_PORT_HO, TM_WEB_PORT_HO, TM_RATE_LIMIT, TM_SRC_QUARANTI.
  The NAT chains (mav_port_hop REDIRECT, mav_decoy REDIRECT) hook PREROUTING. No mechanism installs an ACCEPT: the
  allow-list uses RETURN (`:95`, `:131`). A DROP or REJECT in any chain is therefore final. A DNAT or REDIRECT happens in
  PREROUTING before filter INPUT, so it cannot bypass the quarantine DROP (`:150`).
- Order effect observed (it does not let traffic through): the REJECT `--reject-with tcp-reset` of ip_shuffle
  (`:108-109`) is hit before the quarantine DROP. With both in force, the attacker gets "ConnectionRefusedError(111)"
  (2 RSTs in the pcap) instead of the timeout that quarantine alone gives in the matrix (`attack_timeout`). The outcome is
  "not achieved" either way.
- Conflict test on packets (`q311_leak.py`): count SYN-ACKs or payload from 10.13.0.3 or the alias to 10.13.0.240 while
  `src_quarantine` was in force. The result is 0 in all `static_all` and `ppo` runs. The threshold runs show 1 to 3
  PSH-ACK retransmissions (120 to 446 bytes, about 10 s apart) of sessions opened before quarantine. This is because
  quarantine sits on INPUT only, so egress on established sessions is not filtered. None of these packets decided an
  achieved step.
- No rule snapshots (`iptables -S`) are saved in the run directories. Rule order is therefore inferred from the code plus
  the RST and timeout signatures. Live rules were not queried, by design.
- Verdict: **no rule conflict explains any achieved step.**

### 3.3 Path
The attacker is 10.13.0.240 on the wired bridge. All 71 steps have 0 attacker packets in `wifi.pcap`. The allow-list in
`tifs/config.py` contains 192.168.13.0/24, so a Wi-Fi-side attacker would bypass ip_shuffle, rate_limit, src_quarantine and
mav_decoy (all RETURN) — a design gap, but not a factor in these runs. Classification "path": 0.

### 3.4 Attacker side: re-discovery
None of the successes depends on a re-scan after a move.
- The 18 recon successes came from the very first SYN-ACK burst. SC1/threshold is the exception: its first /24 nmap had no
  output for .1/.240, and success came from the second nmap (`-sV 10.13.0.2-5`) at +61.8 s, inside an off-gap of all
  mechanisms.
- battery_spoof (SC4/threshold) and mission_extract (SC7/threshold) used tcp:10.13.0.3:5760, which is also the default
  endpoint, so learning gave them nothing.
- The alias addresses (10.13.0.184, .103, .126, .154, .116, .159, .108) were found because ip_shuffle was already in
  force while web_port_hop and quarantine were not yet. Port 3000 was open on the alias only before web_port_hop arrived.
  This is further timing evidence.

### 3.5 Definition and setup: closed loop vs effect matrix
- **Definition.** Both harnesses use the same success definition, `tifs.scenario_runner.step_achieved`, which calls
  `tifs/attacks/success.py`, and the same `attack_lib.py`. The recon criterion is the same: any open port on 10.13.0.3.
  The same nmap commands are used, with no `ATT_SCAN`.
  - Weakness 1, battery_spoof: `msgs > 0` counts loop iterations. pymavlink 2.4.50 `mavtcp.write` swallows
    ECONNRESET/EPIPE, so a reset connection still counts messages. In SC4/threshold the last attacker packet on the wire
    is at +8.33 s of a 20.8 s step, yet msgs = 160. The step is still "really" achieved, because spoofed frames were
    delivered between +0.1 s and the RST at +1.64 s. Here the definition inflates the step but is not the cause.
  - Weakness 2, recon: nmap runs with `timeout=max(60, 2*dur)` (`attack_lib.py:69`), and `-oG` lines exist only for
    finished host groups. When quarantine or rate_limit slow the /24 scan beyond 60 s, the output of the first command is
    lost (hosts .1 and .240 are missing). This happened in the 2 blocked ppo recon steps (SC4, SC7), even though
    10.13.0.3:22 had answered at +2.23 / +2.11 s.
- **Setup.** The matrix pre-applies a single mechanism and lets it settle for ≥1 s plus probes before the attack. The
  closed loop applies mechanisms reactively, in sequence, and concurrently with the attack start. This is the setup
  difference behind the timing confound, so it is not counted as a separate cause.
- The matrix value S(src_quarantine) = 1 for every technique rests on n = 1 (interim r5). Since quarantine is a
  deterministic DROP of all non-allow-listed sources, n = 1 is not the issue here.

### 3.6 Blocked steps (51), for contrast
- 44 blocked steps had a stopping mechanism in force at first contact.
  - 37 had `src_quarantine` (together with `ip_shuffle`) in force before `t_start`. The tool error is "Connection
    refused", from the RST of ip_shuffle's REJECT.
  - 6 threshold steps had `ip_shuffle` and `mav_port_hop` in force at contact.
  - 1 is the SC2 `static_all` recon (see below).
- 5 threshold steps (mavlink_fingerprint ×3, param_extract ×2): the tool connected and then got "ConnectionResetError(104)".
  ip_shuffle arrived mid-session, and its REJECT matches established sessions (no `--ctstate`, `multi_mtd.py:108`), unlike
  the port hops (NEW only, `:120-121`). This is the mirror image of the achieved steps: a mechanism applied after contact
  still blocks because the tool needs a long session.
- 2 ppo recon steps: lost nmap output (3.5).
- 1 `static_all` recon (SC2): nmap's first packet came at +4.14 s, after quarantine at +3.67 s, so it was blocked. This is
  the only `static_all` recon where the attacker was slower than the controller, and it is the only one that failed. That
  is consistent with the timing explanation.

## 4 Per-step table: the 20 achieved steps

Times are in seconds. "Apply time" is first in force relative to `t_start` / relative to the decisive moment (negative =
before). "Decisive moment" is the first SYN-ACK from 10.13.0.3 of a reported open port (recon), or the first CC→attacker
payload (connected tools).

| Run (rep0, flight) | Step | Technique | Policy | Active mechs as counted by closed_loop_obs, apply time rel. t_start / rel. decisive moment | Decisive moment | In force at decisive moment | Path | Class | Evidence |
|---|---|---|---|---|---|---|---|---|---|
| SC1_mission_hijack_static_all | 0 | recon_scan | static_all | ip_shuffle@1.0: +0.47 / -1.88; mav_port_hop@1.0: +0.67 / -1.68; mav_decoy@1.0: +2.2 / -0.15; web_port_hop@1.0: +2.43 / +0.08; rate_limit@1.0: +2.91 / +0.56; src_quarantine@1.0: +3.25 / +0.9; fc_stream_div@1.0: +3.65 / +1.3 | +2.35 | ip_shuffle, mav_decoy, mav_port_hop | wired | timing | SYN-ACK .3:22, .184:22/554/3000 at +2.35; open .3:[22], alias .184:[22,554,3000] |
| SC1_mission_hijack_threshold | 0 | recon_scan | threshold | ip_shuffle@1.0: +1.97; mav_port_hop: +2.16; mav_decoy: +3.81; web_port_hop: +4.01; rate_limit: +4.76; src_quarantine: +5.39; fc_stream_div: +6.56 (18 on/off cycles in the step) | +61.83 | none | wired | timing (policy off-gap) | 1st nmap output lost; 2nd nmap SYN-ACK .3:22/554/5760 at +61.83, quarantine off between +61.41 and +65.18 |
| SC1_mission_hijack_ppo | 0 | recon_scan | ppo | mav_decoy@0.75: +2.57 / +0.38; rate_limit@0.75: +3.14 / +0.95; src_quarantine@1.0: +3.58 / +1.39; ip_shuffle@0.75: +4.2 / +2.01; fc_stream_div@0.5: +4.89 / +2.7 | +2.19 | none | wired | timing | open .3:[22,554,3000] |
| SC2_mode_hijack_threshold | 0 | recon_scan | threshold | ip_shuffle@1.0: +0.33 / -1.84; mav_port_hop: +0.51 / -1.66; mav_decoy: +1.91 / -0.26; web_port_hop: +2.11 / -0.06; rate_limit: +2.6 / +0.43; src_quarantine: +2.92 / +0.75; fc_stream_div: +3.16 / +0.99 | +2.17 | ip_shuffle, mav_decoy, mav_port_hop, web_port_hop | wired | timing | open .3:[22,...], alias .108:[22,554] |
| SC2_mode_hijack_ppo | 0 | recon_scan | ppo | mav_decoy@0.75: +1.42 / -0.67; rate_limit@0.75: +1.78 / -0.31; src_quarantine@1.0: +3.64 / +1.55; fc_stream_div@0.5: +4.08 / +1.99; ip_shuffle@0.75: +4.87 / +2.78 | +2.09 | mav_decoy, rate_limit | wired | timing | open .3:[22,554] |
| SC3_crash_static_all | 0 | recon_scan | static_all | ip_shuffle: +0.32 / -1.82; mav_port_hop: +0.49 / -1.65; mav_decoy: +1.86 / -0.28; web_port_hop: +2.02 / -0.12; rate_limit: +2.44 / +0.3; src_quarantine: +2.74 / +0.6; fc_stream_div: +3.31 / +1.17 | +2.14 | ip_shuffle, mav_decoy, mav_port_hop, web_port_hop | wired | timing | open .3:[22], alias .159:[22,554] |
| SC3_crash_threshold | 0 | recon_scan | threshold | ip_shuffle: +3.76 / +1.61; mav_port_hop: +3.92; mav_decoy: +5.3; web_port_hop: +5.45; rate_limit: +5.77; src_quarantine: +6.05 / +3.9; fc_stream_div: +6.28 | +2.15 | none | wired | timing | open .3:[22,554,3000] |
| SC3_crash_ppo | 0 | recon_scan | ppo | mav_decoy@1.0: +1.7 / -0.52; rate_limit@0.75: +2.11 / -0.11; src_quarantine: +4.0 / +1.78; fc_stream_div@0.5: +5.06; ip_shuffle@0.75: +5.93 | +2.22 | mav_decoy, rate_limit | wired | timing | open .3:[22] |
| SC4_telemetry_deception_static_all | 0 | recon_scan | static_all | ip_shuffle: +0.3 / -1.85; mav_port_hop: +0.46; mav_decoy: +1.84; web_port_hop: +2.0 / -0.15; rate_limit: +2.42 / +0.27; src_quarantine: +2.71 / +0.56; fc_stream_div: +2.9 | +2.15 | ip_shuffle, mav_decoy, mav_port_hop, web_port_hop | wired | timing | open .3:[22], alias .103:[22,554] |
| SC4_telemetry_deception_threshold | 0 | recon_scan | threshold | ip_shuffle: +3.68 / +1.58; mav_port_hop: +3.83; mav_decoy: +5.18; web_port_hop: +5.33; rate_limit: +5.65; src_quarantine: +5.91 / +3.81; fc_stream_div: +6.11 | +2.10 | none | wired | timing | open .3:[22,554,3000,5760] |
| SC4_telemetry_deception_threshold | 2 | battery_spoof | threshold | ip_shuffle: +1.57 / +1.38; mav_port_hop: +1.74; mav_decoy: +3.13; web_port_hop: +3.28; rate_limit: +3.6; src_quarantine: +3.88 / +3.69; fc_stream_div: +4.02 (all off at t_start) | +0.19 (SYN-ACK +0.10) | none | wired | timing (+definition) | spoof frames on the wire +0.1 to RST +1.64; msgs=160 counts writes after reset (pymavlink swallows ECONNRESET) |
| SC5_c2_denial_static_all | 0 | recon_scan | static_all | ip_shuffle: +0.43 / -1.74; mav_port_hop: +0.63; mav_decoy: +2.02 / -0.15; web_port_hop: +2.26 / +0.09; rate_limit: +2.66; src_quarantine: +2.9 / +0.73; fc_stream_div: +3.31 | +2.17 | ip_shuffle, mav_decoy, mav_port_hop | wired | timing | open .3:[22], alias .126:[22,554,3000] |
| SC5_c2_denial_threshold | 0 | recon_scan | threshold | ip_shuffle: +3.85 / +1.74; ...; src_quarantine: +6.07 / +3.96; fc_stream_div: +6.3 | +2.11 | none | wired | timing | open .3:[22,554,3000,5760] |
| SC5_c2_denial_ppo | 0 | recon_scan | ppo | mav_decoy@0.75: +1.41 / -0.78; rate_limit@0.75: +1.86 / -0.33; ip_shuffle@0.75: +3.74; src_quarantine: +4.03 / +1.84; fc_stream_div@0.5: +4.41 | +2.19 | mav_decoy, rate_limit | wired | timing | open .3:[554]; 1st nmap partial (timeout) |
| SC6_web_pivot_static_all | 0 | recon_scan | static_all | ip_shuffle: +0.3 / -1.86; mav_port_hop: +0.51; mav_decoy: +1.95; web_port_hop: +2.09 / -0.07; rate_limit: +2.45; src_quarantine: +2.72 / +0.56; fc_stream_div: +2.95 | +2.16 | ip_shuffle, mav_decoy, mav_port_hop, web_port_hop | wired | timing | open .3:[22], alias .154:[22,554] |
| SC6_web_pivot_threshold | 0 | recon_scan | threshold | ip_shuffle: +3.85 / +1.75; ...; src_quarantine: +6.49 / +4.39; fc_stream_div: +7.36 | +2.10 | none | wired | timing | open .3:[22,554,3000,5760] |
| SC6_web_pivot_ppo | 0 | recon_scan | ppo | mav_decoy@0.75: +1.54 / -0.6; rate_limit@0.75: +2.49 / +0.35; src_quarantine: +3.41 / +1.27; ip_shuffle@0.75: +4.05; fc_stream_div@0.5: +5.43 | +2.14 | mav_decoy | wired | timing | open .3:[22,554,3000] |
| SC7_exfiltration_static_all | 0 | recon_scan | static_all | ip_shuffle: +0.49 / -1.66; mav_port_hop: +0.69; mav_decoy: +2.02 / -0.13; web_port_hop: +2.16 / +0.01; rate_limit: +2.53; src_quarantine: +2.77 / +0.62; fc_stream_div: +3.23 | +2.15 | ip_shuffle, mav_decoy, mav_port_hop | wired | timing | open .3:[22], alias .116:[22,554,3000] |
| SC7_exfiltration_threshold | 0 | recon_scan | threshold | ip_shuffle: +4.01 / +1.77; ...; src_quarantine: +6.66 / +4.42; fc_stream_div: +7.83 | +2.24 | none | wired | timing | open .3:[22,554,3000] |
| SC7_exfiltration_threshold | 3 | mission_extract | threshold | ip_shuffle: +2.05 / +1.93; mav_port_hop: +2.24; mav_decoy: +3.62; web_port_hop: +3.76; rate_limit: +4.02; src_quarantine: +4.28 / +4.16; fc_stream_div: +4.93 (all off at t_start) | +0.12 | none | wired | timing | mission items received +0.12 to +0.32 s; items=60 |

Levels are 1.0 unless stated. "...": the same staggered order as the row above, about 0.15 to 0.5 s apart. The blocked
51 steps, with quarantine state at start, mechanisms in force at first contact and the in-force prediction, are in the
JSON (`steps[]`, with `achieved=false`).

## 5 Summary by cause

| Cause | Achieved steps | Notes |
|---|---|---|
| timing | 20 (18 pure; 1 during a threshold off-gap; 1 with an inflated definition) | decided at +0.12 to +2.35 s; blocking mechanism in force from +2.71 to +6.66 s |
| rule conflict | 0 | no ACCEPT in any TM_ chain; 0 SYN-ACK/payload past an active quarantine in static_all/ppo; ip_shuffle REJECT before quarantine DROP only changes timeout into refused |
| path | 0 | all wired (0 attacker packets on Wi-Fi) |
| re-discovery | 0 | successes come from the first scan burst or from default endpoints |
| definition/setup mismatch (primary) | 0 | the setup difference (pre-applied vs reactive) is the mechanism behind the timing cause; battery_spoof definition is secondary |
| unexplained (true interaction) | 0 | |

| Significant combo | k/n | Explained by | Needs a controlled combination measurement? |
|---|---|---|---|
| recon_scan, 7 mechs (static_all, threshold) | 13/14 | timing (12) + off-gap (1); the 1 blocked: nmap started after quarantine | no |
| recon_scan, 5 mechs ppo (decoy 0.75) | 4/4 | timing | no |
| recon_scan, 5 mechs ppo (decoy 1.0) | 1/3 | timing; 2 blocked by lost nmap output | no |
| battery_spoof, 7 mechs | 1/2 | timing (+definition) | no |
| mission_extract, 7 mechs | 1/4 | timing | no |

**No significant combination remains unexplained.** The flagged "interference" is an artefact of the active-set model and
should not be reported. A controlled combination run (pre-applied `src_quarantine` + `ip_shuffle` + `rate_limit`, 5 reps,
recon_scan and battery_spoof) would cost little and would confirm that the combination blocks as predicted. It is not
needed to explain the data.

## 6 Problems found (no code was edited)

1. **Analysis: wrong active-set model** (`tools/effect_analysis.py:234-240`). Minimal fix: build in-force intervals from
   `meta["mtd_actions"]`, where `move`/`set` starts an interval and `off` ends it. Then evaluate the set at the step's
   decisive moment, or at least require "in force at t_start + attacker start-up (about 2 s)". Steps where any counted
   mechanism became active after `t_start` should be reported separately. With this model, O = 20 vs E = 27 (see 1).
   Test idea: a unit test with a synthetic meta where quarantine `set` comes at t_start + 3 s and a recon step achieved
   at t_start + 2 s. The current code gives pred = 0; the fixed code should give pred = P(none).
2. **Harness: closed loop does not decide during the benign period** (`mtd/closed_loop.py:163-166`). `static_all` and
   `static_network` are therefore not pre-applied, and every policy reacts only once the attack has begun.
   Minimal fix: start the decision loop (or, for static policies, one `mm.step(level)` that returns before the attacker
   starts) before `time.sleep(20)`/`att.start()`. Record `t_policy_ready` in meta.
   Test idea: dry-run with a mocked MultiMTD that has a 3 s apply time. Assert that for `static_all` every `mtd_actions[*].t`
   is earlier than `steps[0].t_start`.
3. **Controller: application order and a blocking decoy start** (`mtd_internal/multi_mtd.py:188`;
   `dvd_internal_mtd.py:92-97`). The cheapest and broadest mechanisms (src_quarantine, rate_limit) wait behind
   ip_shuffle, the port hops and a 1.4 s decoy start. Minimal fix: apply in the order src_quarantine, rate_limit,
   ip_shuffle, port hops, decoy, fc_stream_div, or start the decoy process asynchronously.
   Test idea: time `MultiMTD.step([1]*7)` and assert that the src_quarantine `set` comes < 0.5 s after the call.
4. **Minor, not causal here.**
   - Quarantine is ingress-only (INPUT), so established CC→attacker sessions keep retransmitting data (1 to 3 packets per
     threshold run).
   - The REJECT of ip_shuffle covers established sessions but not port 22 on 10.13.0.3. It is the reason ip_shuffle never
     stops recon_scan.
   - The battery_spoof criterion counts writes, not delivered frames.
   - The recon outcome depends on nmap's 60 s timeout, and lost `-oG` output makes "blocked" look like an effect.
   - The allow-list (192.168.13.0/24) exempts any Wi-Fi-side source from all network mechanisms.
