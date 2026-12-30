# Experiment design: hypotheses tied to runs, measures, rules, code and tests

State: draft for registration before any campaign run; reviewed once by a reader who did not write it (section 7). The one-hour implementation check (section 5) is not evidence for any hypothesis. The hypotheses are data in `tifs/hypotheses.py`; the tables in section 3 are generated from it, `tools/stage_report.py` decides from it, and `tests/test_hypotheses.py` fails when the code, a log field or a test named here is missing.

## 1. Question and measure

How far does an attacker who follows the moves get in the same time, and which part of the defence is responsible?

Every run gives the attacker the same time T. The measure is the attacker's progress

    P = (1/T) * integral of D(t) dt,   D(t) = deepest step really achieved by t / steps in the path

A step on a decoy does not count, nor does one that ends after T. P separates runs that a success rate calls equal: one stage reached 90 s earlier on a three-step path changes P by 0.1 at T = 300 s. Reported beside it in every table: time to each stage (censored at T), R over the same T, time spent on decoys, share of time the attacker's endpoint was right.

## 2. Fixed for all runs

| Item | Value | Reason |
|---|---|---|
| Vehicle and network | DVD-lite: ArduCopter SITL in an AUTO mission, companion computer, ground station | the testbed of the paper |
| Attacker | seeker level 4, a device on the allow-list, no retry limit | the strongest one we have; an outsider is already stopped by the allow-list (EVAL_CRITERIA 33) |
| Attack time T | 300 s | an undefended path took 138 s to 170 s in the first cloud runs. Gate G1 below decides whether it stays |
| Endpoint choice | the published port first, then a random one; the draw differs between blocks and is the same for all arms of a block | documentation is free; the earlier "lowest port" rule had no source |
| Attacker clock | stops while the harness reads the vehicle state | otherwise arms with more failed attempts lose time to our measurement |
| Goals | SC1, SC2, SC3, SC4, SC6, SC7, five blocks each; results also per goal and without SC6 | SC6 cannot pass the login once the password has changed, so its share of an effect is the password's. SC5 (link flood) is out: its last step did not succeed even without MTD (0 of 6, earlier runs), so it cannot show an effect of MTD |
| Block | one goal and one seed, every arm once, random order, one stack | step lengths, rates and pauses are paired; drift is spread over the arms |
| Blocks | 30 | see section 4 |
| Error rate | 5 % over the five primary hypotheses (99 % intervals); 95 % for secondary ones | Bonferroni |
| Wording | "not confirmed" with the interval, never "equal" | R1-6 |

Gates, computed by `tools/stage_report.py:gates` and printed before any hypothesis. If one fails the campaign is repeated after the fix and both are reported.

- G1. Without MTD the attacker finishes its path within T in at least 90 % of the runs. Otherwise T goes up.
- G2. Over all runs, each mechanism moved as often as its rate says, within 4 standard deviations of a Poisson count (`moves`, not the switch-on). The bug of December 28, a clock that never fired, fails this.
- G3. Without MTD the heartbeat is on time and authorised clients are answered, each at least 99.8 % of the time. Otherwise the machine is overloaded.
- G4. At most 5 % invalid runs in each arm. An invalid run is repeated once in place; a verdict needs 90 % of the planned blocks complete.
- G5. If the fixed policy keeps the attacker at reconnaissance in at least 27 of 30 blocks, H2 and H3 cannot be told apart in that condition. This is stated and no conclusion is drawn from it.

## 3. The hypotheses

<!-- hypotheses -->
### H1 (rank 1). With every MTD mechanism on, the attacker gets less far in the same time than without MTD.

| | |
|---|---|
| Why we expect it | Moving what the attacker has learned sends it back to discovery (Sengupta et al. 2020, attack phases). Earlier runs showed it only for one attacker that gave up after 3 tries (EVAL_CRITERIA 41b). |
| Reviewer comment | R1-5, R1-6 |
| Runs | `none_L4`, `all_L4`; 30 paired blocks |
| Measure | `progress`, from meta.json fields `steps`, `path`, `window_s`, `attacker` |
| Confirmed when | the 99 % interval of `none_L4` - `all_L4` is above 0 |
| Data come from | `mtd/stage_run.py:run` |
| Decided by | `tools/stage_report.py:decide` |
| Guarded by | `tests/test_progress.py::test_progress_is_area_under_depth`, `tests/test_seeker.py::test_moved_port_is_found_again` |
| If not confirmed, the paper says | We report that MTD does not measurably slow an attacker that follows the moves, and give the time to each stage. |
| Missing | nothing |

### H2 (rank 2). PPO, which changes the intensities during the attack, holds the attacker back more than the best fixed intensities under the same resource limits.

| | |
|---|---|
| Why we expect it | Expected from adaptive MTD work (Eghtesad et al. 2020), but NOT from our own data: 41b and 42 did not confirm it, because the fixed setting already stopped the old attacker. |
| Reviewer comment | R1-6, R2-7 |
| Runs | `constant_L4`, `ppo_L4`; 30 paired blocks |
| Measure | `progress`, from meta.json fields `steps`, `path`, `window_s`, `attacker`, `resources` |
| Confirmed when | the 99 % interval of `constant_L4` - `ppo_L4` is above 0; `ppo_L4` keeps the limits for cc_cpu_s and c2_bytes_s |
| Data come from | `mtd/closed_loop_rate.py:run` |
| Decided by | `tools/stage_report.py:decide` |
| Guarded by | `tests/test_poisson_moves.py::test_rho_changing_every_window_still_moves_at_rate`, `tests/test_progress.py::test_progress_is_area_under_depth` |
| If not confirmed, the paper says | PPO is presented as a way to find a policy that keeps the limits, not as better than a tuned fixed policy. |
| Missing | policy files are only on the PC; the policies were trained against the older attacker; the run tests transfer, retraining on the new payoffs comes after January 3 |

### H3 (rank 3). The CTI input helps: PPO with CTI holds the attacker back more than PPO without it.

| | |
|---|---|
| Why we expect it | The paper's central claim. Our own data point the other way or to no difference (41b: R -0.022, interval touches 0); CTI took an attack for benign traffic and the defence was lowered. |
| Reviewer comment | R1-1, R1-3 |
| Runs | `ppo_nocti_L4`, `ppo_L4`; 30 paired blocks |
| Measure | `progress`, from meta.json fields `steps`, `path`, `window_s`, `attacker` |
| Confirmed when | the 99 % interval of `ppo_nocti_L4` - `ppo_L4` is above 0 |
| Data come from | `mtd/closed_loop_rate.py:run` |
| Decided by | `tools/stage_report.py:decide` |
| Guarded by | `tests/test_poisson_moves.py::test_rho_changing_every_window_still_moves_at_rate`, `tests/test_live_cti_hier.py::test_incremental_equals_batch` |
| If not confirmed, the paper says | The title and the CTI claim are narrowed: CTI gives the operator the attack stage; no gain for the defence decision is claimed. |
| Missing | CTI model and policy files are only on the PC; no arm with deliberately wrong CTI yet, so the effect of CTI errors (R1-1) is only bounded by comparing with and without CTI |

### H4 (rank 4). Decoys and port moves together hold the attacker back more than either alone.

| | |
|---|---|
| Why we expect it | Without port moves an insider finds the real service on the published port, whatever the decoys; port moves without decoys are found by one scan. Shuffling with decoys: Ge et al. 2022. Our 39d measured the pair for the older attacker. |
| Reviewer comment | R1-4 |
| Runs | `ports_L4`, `ports_decoys_L4`, `decoys_L4`; 30 paired blocks |
| Measure | `progress`, from meta.json fields `steps`, `path`, `window_s`, `attacker` |
| Confirmed when | the 99 % interval of `ports_L4` - `ports_decoys_L4` and `decoys_L4` - `ports_decoys_L4` is above 0 |
| Data come from | `mtd/stage_run.py:run` |
| Decided by | `tools/stage_report.py:decide` |
| Guarded by | `tests/test_decoy_pool.py::test_count_follows_intensity`, `tests/test_decoy_pool.py::test_set_changes_with_slot`, `tests/test_stage_report.py::test_independence_gap` |
| If not confirmed, the paper says | The defence model keeps the measured single effects and no gain from combining is claimed. Either way the gap to the independence formula (eq. 2) is reported. |
| Missing | nothing |

### H5 (rank 5). Against the full MTD, an attacker that looks only for what changed gets further than one that starts its reconnaissance again.

| | |
|---|---|
| Why we expect it | Otherwise the defence was tested against an attacker that does not adapt. Levels L0 to L4 come from the original seeker; what each level does is defined, how much it helps is measured. L0 is no comparison: it cannot pass a moved port by construction. |
| Reviewer comment | R1-2 |
| Runs | `all_L4`, `all_L1`; 30 paired blocks |
| Measure | `progress`, from meta.json fields `steps`, `path`, `window_s`, `attacker`, `endpoint_timeline` |
| Confirmed when | the 99 % interval of `all_L4` - `all_L1` is above 0 |
| Data come from | `mtd/stage_run.py:run` |
| Decided by | `tools/stage_report.py:decide` |
| Guarded by | `tests/test_seeker.py::test_moved_port_is_found_again`, `tests/test_seeker.py::test_level1_repeats_the_whole_reconnaissance`, `tests/test_best_response.py::test_looks_first_only_when_it_pays` |
| If not confirmed, the paper says | The levels are described as behaviours only and the results are given for each of them, without a ranking. |
| Missing | nothing |

### H6 (rank 6, secondary). The full MTD itself, without an attack, makes the drone's heartbeat late in less than 0.2 percentage points more of the time, and authorised clients keep their service.

| | |
|---|---|
| Why we expect it | Port and address moves keep the old endpoint for 3.2 s, longer than the slowest measured reconnect (3.11 s). 99.8 % is the C2 availability used in ITU-R M.2233, a design value. |
| Reviewer comment | R1-7 |
| Runs | `all_idle`, `none_idle`; 10 paired blocks |
| Measure | `c2_on_time`, from meta.json fields `t_capture_start`, `t_attack_start`, `resources` |
| Confirmed when | the 95 % interval of `all_idle` - `none_idle` is above -0.002; mean `c2_on_time` of `all_idle` is at least 0.998; mean `member_mav_ok` of `all_idle` is at least 0.99; mean `member_web_ok` of `all_idle` is at least 0.99; `all_idle` keeps the limits for cc_cpu_s and c2_bytes_s |
| Data come from | `mtd/stage_run.py:run` |
| Decided by | `tools/stage_report.py:decide` |
| Guarded by | `tests/test_stage_report.py::test_c2_margin` |
| If not confirmed, the paper says | The measured loss of availability is given as a cost of the defence, and the rate that keeps the limit is reported. |
| Missing | nothing |
<!-- /hypotheses -->

Three readings come from the same runs and need no rule:

- *Independence (R1-4).* `tools/stage_report.py:independence_gap` gives the distance between the measured pair and the formula of eq. 2, with an interval. Below 0: together stronger than independent mechanisms. The pair is more than the sum of its parts by design: with port moves the decoy places change too, and the published port becomes one more decoy.
- *Game (R2-7).* `tools/stage_report.py:game_table` solves the game of `docs/MTD_GAME.md` on the measured payoffs and gives the exploitability of every fixed setting, with the measured resource limits and an interval. It needs at least two attacker levels, which is why Campaign A runs L1 and L4 against every setting. Tests: `tests/test_game.py`.
- *Time to look again (R1-2).* `tools/stage_report.py:rescan_times` gives the spread of the rediscovery time for each kind of scan.

## 4. Number of blocks

The spread of P is not known yet. With 30 blocks, a 99 % interval and 80 % power, a paired difference of 0.10 is found when the paired standard deviation is at most 0.16 (n = (3.42 sd / 0.10)^2). After ten blocks only the standard deviation of the differences is computed, without looking at their mean, and the number of blocks is raised by this formula, to at most 60, and given to the report with `--blocks`. H4 needs both of its contrasts, so its power is below 80 % at the same spread. A percentile bootstrap with 30 blocks is slightly narrow; the paper says so. For R the earlier paired standard deviation was 0.20 to 0.37 (notebook 2026-12-27, power), which is why R alone cannot decide H2 and H3.

## 5. Order and time

Run times assume 5 stacks on the PC and 300 s + 200 s per run (200 s = the overhead of the last campaign, 13.4 min minus 10 min). About 36 runs an hour.

| Step | Runs | Time | Decides | Needs |
|---|---|---|---|---|
| 1. One-hour check on the PC | about 36 | 1 h | nothing; gates G1 to G4 and the logs | PC |
| 2. Campaign A: five settings (none, ports, decoys, both, all) against L1 and L4 | 300 | 8.5 h | H1, H4, H5, independence, game | go-ahead |
| 2b. The same without an attacker: none and all, 10 blocks | 20 | 0.6 h | H6 | go-ahead |
| 3. Campaign B: none, constant, PPO, PPO without CTI, Wi-Fi insider | 120 | 3.5 h | H2, H3 | go-ahead, policies on the PC |
| 4. The four chosen conditions, in their order: listening insider (pilot of 10 blocks first), degraded link at two levels, compromised ground station, path-switching attacker | 540 | 15 h | whether H1 to H3 keep their direction; reported per condition, no new claims | go-ahead |

Steps 2 and 3 come first because they carry the primary hypotheses. If time runs out before January 3, step 4 is cut from its end, and the paper says which conditions were not run.

Commands (root, repository root `dvd_lite/dvd_attacks_lpc`):

    python3 mtd/stage_campaign.py --stacks 0,1,2,3,4 --hours 1 --window 300 --out runs/check_1h \
        --cells none:4,address:4,decoys:4,ports_decoys:4,all:4,all:1,all:idle \
        --scenarios SC1_mission_hijack,SC6_web_pivot,SC3_crash,SC2_mode_hijack,SC7_exfiltration
    python3 tools/stage_report.py runs/check_1h --check-only

    python3 mtd/stage_campaign.py --stacks 0,1,2,3,4 --blocks 30 --hours 12 --window 300 --out runs/campaign_a \
        --cells none:4,none:1,ports:4,ports:1,decoys:4,decoys:1,ports_decoys:4,ports_decoys:1,all:4,all:1 \
        --scenarios SC1_mission_hijack,SC2_mode_hijack,SC3_crash,SC4_telemetry_deception,SC6_web_pivot,SC7_exfiltration
    python3 mtd/stage_campaign.py --stacks 0,1,2,3,4 --blocks 10 --hours 1.5 --window 300 --out runs/campaign_a_idle \
        --cells none:idle,all:idle --scenarios SC1_mission_hijack
    python3 tools/stage_report.py runs/campaign_a
    python3 tools/stage_report.py runs/campaign_a_idle

Campaign B, one run. S40 is `runs/s40` on the PC; the policies, the fixed policy and their seeds are the files of section 41b of EVAL_CRITERIA, unchanged (checked by sha256):

    TIFS_STACK=k TIFS_EXTRA_ALLOW=192.168.13.200 TIFS_IPS_MODE=move TIFS_HOP_SCHEDULE=1 \
    TIFS_STATIC_INTENSITY=prob TIFS_DECOY_MODE=pool TIFS_HOP_TARGET=decoy \
    TIFS_CONST_JSON=S40/const/multistart_fix_mix0.5.json \
    python3 tools/closed_loop_s41.py --arm none|constant|ppo|ppo_nocti --policy-dir DIR --budget 1.0 --seed-pol 6 \
        --force-on src_quarantine@1.0 --context flight \
        --attacker-type member --attacker-profile seeker --attacker-level 4 --window 300 \
        --scenario SC --block b --seed 5000+b --out runs/campaign_b

DIR is `S40/train/fix_mix0.5_noCTI/merged` for `ppo_nocti` and `S40/train/fix_mix0.5/merged` for the other arms. What is the same and what differs:

| Arm | Allow-list | Intensities | CTI |
|---|---|---|---|
| none | on | none | not used |
| constant | on | fixed, the best of a multi-start search under the same resource limits as PPO | not used |
| ppo_nocti | on | PPO, changed every second | the policy sees zeros; the classifier still runs, so the delay is the same |
| ppo | on | PPO, changed every second | the policy sees the classifier's output |

The runner refuses a run without these settings. Test: `test_closed_loop_s41.py::test_campaign_b_run_without_its_settings_is_refused`.

It has not been run end to end in the cloud, because the policies are not there. The first block on the PC is its test. The web password does not change in Campaign B: no policy controls it, and it would be the same in every arm.

## 6. What this design cannot show

- The policies for H2 and H3 were trained in the simulator against the earlier attacker, and with a decoy that was on or off. Here they meet a new attacker and a decoy pool. A loss would show poor transfer and not that learning cannot help. Retraining on the new payoffs is after January 3.
- The rates of the settings `ports`, `decoys` and `all` are test settings and not tuned optima. H2 uses the tuned fixed policy.
- The decoys copy the real parameter table, so the level 3 check (parameter count) does not recognise them. An attacker who compares the telemetry of two endpoints with the drone it can see is not modelled.
- A deceived attacker may stop early: on SC7 nothing tells it that the data came from a decoy. This is the intended effect of a decoy and is counted as such.
- A move refuses new connections to the old place and leaves open ones alone, so a step that is under way is not interrupted. The measured effect of a move is on finding and reaching the service again.
- How wrong CTI changes the defence (R1-1) needs an arm with permuted CTI. It does not exist yet.
- Campaign A uses a wired device on the allow-list. The Wi-Fi insider is in campaign B.
- The seeker looks for the companion computer only. The flight controller, ground station and simulator addresses are known to it and are not attacked.

## 7. Changes after the independent review (2026-12-28)

| Finding | Change |
|---|---|
| The attacker's random choice was the same in every run | seeded by the run; new ports and decoy places in every block. Test: `test_seeker.py::test_choice_among_decoys_differs_between_blocks` |
| L1 to L4 ignored the published port | tried first until it fails |
| Only one attacker level per setting, so no game | L1 and L4 against every setting; limits and intervals in the solver |
| Gates were text only | `stage_report.py:gates`, tested |
| H2 said "same limits" without checking | CPU and link bytes are recorded in every run; a policy over the limit gives "void" |
| H5 compared with an attacker that cannot win by construction | L1 instead of L0 |
| H6 mixed the attack's effect with the cost of MTD | measured without an attacker, with an absolute floor |
| Place exchange was missing from the full defence | part of `all` |
| Pairing accepted runs that do not belong together | refused with an error |
| Address and port moved together led to a full reconnaissance | one more port scan of the new host |
| Look-before-use had a wrong time limit; a dead web port looked alive; failed connections looked like wrong passwords | fixed in `seeker.py` and `attack_lib.py` |
| Reading the vehicle state used the attacker's time; a change during a decoy attempt could count | the clock stops; a decoy attempt never counts |
| No arm with wrong CTI | open, listed in section 6 |

Found in the logs of the first check runs, before any registered run:

| Finding | Change |
|---|---|
| With place exchange the service moved among the same n + 1 ports, so an old address became right again by chance | the service takes a decoy's port and all other decoys get new ports. Test: `test_place_exchange.py` |
| A decoy sent telemetry for less than a second and then fell silent, because one message type had a value too large for its field | the clock fields follow the real autopilot, and one bad type no longer stops the others. A decoy now sends as many bytes per second as the autopilot. Test: `test_decoy_twin.py` |
| Two campaigns could use one stack at the same time | the runners lock their stacks. Test: `test_stack_lock.py` |
| All movers drew their times from one random stream, so the address moved at other times in `address` than in `all` | one stream per mechanism: the same move times in every arm of a block. Test: `test_poisson_moves.py::test_move_times_do_not_depend_on_the_other_mechanisms` |
| After a scan the attacker dropped the real MAVLink port when a parameter meant for another client arrived before the first heartbeat. This made port moves look stronger than they are | the check waits for heartbeat and parameter in any order. Test: `test_mavlink_probe.py` |
| The attacker's clock stopped while the harness read the vehicle state, the defence's did not: up to 13 % more moves per second of attack | both clocks stop. Test: `test_poisson_moves.py::test_defence_clock_stops_with_the_attackers` |

Found on 2026-12-31 by comparing the campaign B command with section 41b, before any campaign run:

| Finding | Change |
|---|---|
| The command left out the tuned fixed policy, the policy's budget and seed, and the allow-list of all arms. `constant` would have been an older fixed setting and not the best one that H2 names | command completed, runner refuses to start without them. Hypotheses, arms, measure and rules are unchanged |

Found in the logs of campaign B, for any later campaign (campaign B itself is reported as it ran):

| Finding | Change |
|---|---|
| The runner ended a run 300 s after the window by wall time. Reading the vehicle state took 404 s to 482 s in four SC4 runs, so MTD went off 11 s to 41 s before the attack ended. Progress was not affected | the limit follows the attacker's clock, and an overrun makes the run invalid. Test: `test_progress.py::test_defence_stays_on_while_the_attackers_clock_runs` |
