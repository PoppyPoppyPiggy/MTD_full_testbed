# Attack surface, spaces and MTD techniques

## 1. Attack surface of DVD-lite, as the attacker sees it

| Asset | Exposed at | What an attacker gets there | Attacked in our scenarios |
|---|---|---|---|
| MAVLink router (companion computer) | TCP 5760 | telemetry, parameters, mission; commands to the autopilot without a login | all |
| Web interface (companion computer) | TCP 3000, user `admin` | control of the companion computer | SC6 |
| SSH (companion computer) | TCP 22 | shell | seen in the scan, not attacked |
| Camera stream | TCP 554 | video | seen in the scan, not attacked |
| Control link | Wi-Fi 192.168.13.0/24, UDP 14550 | telemetry by listening, access to the network with the key | insider position; not in the cloud runs |
| Autopilot | TCP 5762, 5763 | MAVLink | not attacked: the harness counts it as known infrastructure |

## 2. Techniques: what moves, how large the space is, what it hinders

"Space" is the number of values an attacker without the key must consider. Entropy says little on its own: the attacker does not guess, it scans, so the last column gives the measured cost of finding the asset again.

| Technique (`mechanism`) | Class | Moves | Space | Attack stage hindered | Source | Cost of finding it again |
|---|---|---|---|---|---|---|
| Service address (`ip_shuffle`, mode move) | shuffling | address of the companion computer on both networks | 100 wired, 50 Wi-Fi | discovery, every later connection | S1, U2 | sweep of the segment on the known ports: 7 s |
| MAVLink port (`mav_port_hop`) | shuffling | TCP port of the router | 40,000 | discovery, manipulation | S1, U2 | full port scan of one host: 1.3 s, then a check of every candidate |
| Web port (`web_port_hop`) | shuffling | TCP port of the login page | 40,000 | credential access | S1 | same scan |
| Decoy pool (`mav_decoy`) | deception, redundancy | 0 to 8 copies of the autopilot on ports that change with every move | a random pick among n decoys and the service is right with 1/(n+1). When the port moves, the published port is one more decoy and is tried first | discovery (wrong target), manipulation (no effect) | U6, U7, H4 | about 22 s for each command sent to a decoy |
| Place exchange (`hop_target=decoy`) | shuffling and deception | the service takes the port of a decoy, a decoy takes the old port, the other decoys get new ports | 40,000, one of n places at each move | the attacker's list of "decoy" and "real" becomes wrong | H4; the original design's service swap | a new check of all candidates |
| Telemetry rates (`fc_stream_div`) | diversity | message rates | 6 groups of messages, 1 to 10 per second | fingerprinting by rate only | U9 | none measured |
| Web password (`web_cred_rot`) | credential rotation | password of `admin` | 32^20 = 2^100 | credential access | NIST SP 800-160 v2r1, non-persistence (our reading) | not found by guessing |
| Wi-Fi key (`wifi_psk_rot`) | credential rotation | WPA2 key | 31^20, about 2^99 | initial access | M6 (threat); our reading as MTD | ground only in this form; in flight: section 7 |
| Wi-Fi channel (`wifi_chan_hop`) | shuffling | 2.4 GHz channel | 3 | listening, deauthentication | U3 | ground only, refused in flight |
| Source block, rate limit (`src_quarantine`, `rate_limit`) | not MTD: access control | nothing moves | none | stops outsiders, slows brute force | | needed so that MTD is not credited with their effect |

Scan times are from the cloud runs of 2026-12-28 (one container network, no radio) and are shorter than over Wi-Fi. Literature numbers refer to `docs/LIT_MTD_WHAT_WHEN_HOW_AND_UAV_CTI.md`.

## 3. Do we use internal asset movement?

Yes, for the two services that carry the attacks, the MAVLink router and the web login: address, port and place among decoys. The service process itself does not move to another machine, because the drone has one companion computer. The paper should therefore say "endpoint movement and place exchange inside the companion computer", not "service migration". SP 800-160 calls the general idea dynamic positioning.

## 4. What is weak

| Point | Consequence |
|---|---|
| Moving ports costs the attacker one scan of about 1.3 s | port moves alone are not expected to stop anyone; they matter with decoys. This is hypothesis H4 |
| Password rotation: after the first change the published password is gone from the word list, later changes add nothing against guessing | it is reported as "default password removed, then rotated"; the rate has no measured benefit |
| A MAVLink connection opened before a move stays open; only new connections are refused | an attack step that has started (30 s for the parameter table) runs to its end. A move stops the next connection, not the current one. Cutting old connections would also cut authorised clients that reconnect late |
| Web login: a session that is already open stays valid after a change | stated as a limit |
| `fc_stream_div` hinders none of the ten attack techniques in the runs | kept for completeness, no effect is claimed |
| Key and channel changes cut the control link | ground only |
| All mechanisms run on the companion computer | an attacker with a shell there ends the defence; this is the boundary of the threat model |

## 5. The attacker

One attacker, five levels, each doing everything the level below does. A level is a set of behaviours; no level has a success probability.

| Level | Behaviour | Uses which information |
|---|---|---|
| L0 | connects to the published ports and keeps trying | documentation |
| L1 | repeats the whole reconnaissance when a service is gone; recognises MAVLink on any port | its own scan |
| L2 | looks only for what changed: ports of the known host, then the address, then everything | what still works |
| L3 | asks each MAVLink endpoint for its parameters and drops those that look like a decoy | answers |
| L4 | estimates how often things move and looks before using an endpoint, orders its scans by success per second | its own history (`docs/MTD_GAME.md`) |

Knowledge is kept per item. A move makes one item wrong, and the attacker finds out only when an attempt fails. Parameters, mission and passwords it has collected stay known.

## 6. Requirements to tests

| Requirement (from the project) | Design | Code | Test |
|---|---|---|---|
| Same time for every arm, as deep as possible | time budget, no retry limit | `tifs/attacker/seeker.py:run_steps_seeker` | `test_seeker.py::test_time_budget_is_the_only_limit` |
| Outcome by stage and time, not yes or no | progress P, time to stage | `tifs/metrics/progress.py` | `test_progress.py` |
| Attacker follows address and port moves | rediscovery for one service | `Seeker.look_again`, `Seeker.rediscover` | `test_seeker.py::test_moved_port_is_found_again`, `::test_moved_address_is_found_again` |
| A move must not erase all the attacker knows | knowledge per item | `tifs/attacker/knowledge.py` | `test_seeker.py::test_level1_repeats_the_whole_reconnaissance` (the contrast) |
| Decoys, strength by intensity | number of decoys = round(8 u) | `tifs/decoy_pool.py`, `mavlink_decoy_twin.py` | `test_decoy_pool.py`, `test_decoy_twin.py` |
| Internal assets move | place exchange with decoys | `multi_mtd.py:_swap_port` | `test_place_exchange.py` |
| Password change | web login password | `mtd_internal/web_credential.py` | `test_web_credential.py` |
| All mechanisms together, continuous strength | one vector of rates and intensities | `mtd/stage_run.py:Defence`, `live_parts.py:PoissonMoves` | `test_poisson_moves.py` |
| Game-theoretic basis | Stackelberg game on measured payoffs | `tifs/game.py` | `test_game.py` |
| Real firmware and network | DVD-lite with ArduCopter SITL | `mtd/stage_run.py`, `infra_stacks/` | flight runs |
| Legitimate control survives | old endpoint kept 3.2 s, member probes, heartbeat | `multi_mtd.py`, `live_parts.py:member_loop` | `tools/stage_report.py --check-only` on flight runs |

## 7. Against an attacker who is already inside (2027-01-03, EVAL_CRITERIA §47b)

Sections 2 and 4 are about what an attacker has to find. An attacker who opens one connection and keeps it is not reached by any of it. Four mechanisms were added. Code: `mtd_internal/session_mtd.py`, `mission_restore.py`; model: `tifs/stage_sim.py` (`WIDE`); tests: `test_session_mtd.py`, `test_stage_sim.py`.

| Technique | Layer | What changes | Attack stage hindered | Basis | State |
|---|---|---|---|---|---|
| `mav_session_reset` | MAVLink session | connections opened before the reset are cut; waits for the end of a running move's overlap | reading, tampering, after the takeover, but only together with a port move and decoys | DESIR drops traffic to old addresses; here by connection number (connmark) | tested in a real kernel, not yet on the DVD |
| `mission_refresh` | vehicle | own mission and AUTO mode written back when they differ | after the takeover | snapshot restore of a quadrotor, FIRED (arXiv 1702.06595); rejuvenation, arXiv 2308.14139. We restore the mission, not the firmware | tested against the decoy autopilot; 5 s in the simulator is an assumption |
| `wifi_key_rot` in flight | radio | AP accepts both keys, members change over, old key removed (`reload_wpa_psk`) | every stage, for an attacker with a stolen key; none for an attacker on a member device | hostapd multi-key file | commands tested without radio; length of the link gap not measured |
| `web_cred_rot` | ground station | password of `admin` | until the password is broken | section 2 | on the DVD since §43 |

Seen in the literature and not added: frequency hopping (Zhou, arXiv 2506.07392; five simulated channels, one second each) evicts listeners and jammers, not an associated insider, and no such attack is in our runs; permuted MAVLink command numbers (Davanian 2017) need a rebuilt firmware for every change; MAVLink 2 signing is access control and would end the attack without any movement. Service swap is the place exchange of section 3.
