"""tools/audit_s41.py on a small synthetic §41-style run set (4 arms, real pcap files built with pymavlink)."""
import datetime as dt
import json
import struct
import sys
from pathlib import Path

import numpy as np
import pytest
from pymavlink.dialects.v20 import ardupilotmega as mavd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import audit_s41 as a41  # noqa: E402

T_BASE = 1_800_000_000.0
CAP = 630.5                     # capture length (n = 630 one-second bins)
SPAN = 629.9 - 0.1               # pcap span: first FC frame at +0.1 s, last at +629.9 s
MAC_CC, MAC_GCS, MAC_ATT = bytes.fromhex("020000000001"), bytes.fromhex("020000000002"), bytes.fromhex("0200000000aa")
IP_CC, IP_GCS, IP_ATT = bytes([192, 168, 13, 1]), bytes([192, 168, 13, 14]), bytes([192, 168, 13, 200])
ARMS = ["none", "constant", "ppo", "ppo_nocti"]


def frame(smac, dmac, sip, dip, sport, dport, payload):
    udp = struct.pack("!HHHH", sport, dport, 8 + len(payload), 0) + payload
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(udp), 0, 0, 64, 17, 0, sip, dip) + udp
    return dmac + smac + b"\x08\x00" + ip


def arp(smac):
    return b"\xff" * 6 + smac + b"\x08\x06" + b"\x00" * 28


def write_pcap(path, frames):
    with open(path, "wb") as f:
        f.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1))
        for t, fr in sorted(frames, key=lambda x: x[0]):
            sec = int(t)
            us = int(round((t - sec) * 1e6))
            f.write(struct.pack("<IIII", sec, us, len(fr), len(fr)) + fr)


def fc_frames(t0, gap=None):
    mav = mavd.MAVLink(None, srcSystem=1, srcComponent=1)
    out = []
    for w in range(int(CAP)):
        for j, off in enumerate((0.1, 0.3, 0.5, 0.7, 0.9)):
            msg = mav.heartbeat_encode(2, 3, 0, 0, 4) if j == 0 else mav.attitude_encode(
                int((w + off) * 1000), 0, 0, 0, 0, 0, 0)
            buf = msg.pack(mav)
            mav.seq = (mav.seq + 1) % 256           # advanced inside a gap too: the gap is sequence loss
            if gap and gap[0] <= w < gap[1]:
                continue
            out.append((t0 + w + off, frame(MAC_CC, MAC_GCS, IP_CC, IP_GCS, 43169, 14550, buf)))
    return out


# per arm: (reached, t_goal after the first attempt, extra attacker bytes/frame, extra non-attacker frame?, gap)
SPEC = {"none": (True, 100.3, 100, False, None), "constant": (True, 200.3, 300, False, None),
        "ppo": (False, None, 300, True, None), "ppo_nocti": (False, None, 300, True, (200, 210))}
CPU = {"none": 0.10, "constant": 0.12, "ppo": 0.20, "ppo_nocti": 0.19}


def make_run(base, block, stack, arm, tr, slot, valid=True, scen="SC1_mission_hijack"):
    t0 = T_BASE + slot * 700.0
    stamp = dt.datetime.fromtimestamp(t0).strftime("%Y%m%dT%H%M%S")
    name = "%s_s%d_%s_flight_%s_member_f1.0_r%d" % (stamp, stack, scen, "ppo" if arm == "ppo_nocti" else arm, tr)
    d = base / "runs" / name
    d.mkdir(parents=True)
    reached, tg, att_len, extra, gap = SPEC[arm]
    ta = t0 + 20.5
    steps = [{"technique": "mavlink_fingerprint", "t_start": ta, "t_end": ta + 10, "achieved": True, "a2": {}},
             {"technique": "waypoint_inject", "t_start": ta + 50, "t_end": ta + (tg if tg else 150.0),
              "achieved": reached, "a2": {}}]
    if arm == "ppo":                              # A2 retry: the step record holds the last attempt only
        steps[0]["t_start"] = t0 + 60.0
        steps[0]["a2"] = {"attempts_before_last": [{"t_start": ta, "t_end": t0 + 59.0, "achieved": False}]}
    lvl = 0.0 if arm == "none" else 0.5
    log = []
    for k in range(1, 6):
        td = t0 + k + 0.5 + 0.010
        log.append({"t_rel": float(k), "infer_ms": 10.0, "mtd_step_ms": 20.0, "skipped_windows": 0,
                    "decided": arm != "none", "level": {"src_quarantine": 1.0, "mav_decoy": lvl},
                    "t_decision": td, "t_in_force": td + 0.020})
    meta = {"run_id": name, "arm": arm, "block": block, "stack": stack, "scenario": scen, "attacker_type": "member",
            "path": ["mavlink_fingerprint", "waypoint_inject"], "steps": steps, "mtd_log": log,
            "moves": [] if arm == "none" else [{"t": t0 + 1, "mech": "mav_port_hop"}],
            "valid_run": valid, "objective_reached": reached, "forced_on": "src_quarantine@1.0", "budget": "1.0",
            "policy_stem": {"ppo": "/p/cti/rate_policy_f1.0_s6", "ppo_nocti": "/p/nocti/rate_policy_f1.0_s6"}.get(
                arm, "/p/cti/rate_policy_f1.0_s6"),
            "obs_mask": "cti" if arm == "ppo_nocti" else None,
            "arm_values": {"source": "/p/const.json"} if arm == "constant" else None,
            "provenance": {"argv": ["tools/closed_loop_s41.py", "--seed", str(37000 + block)]},
            "wifi_attacker": {"ip": "192.168.13.200", "join": {"associated": True}},
            "t_capture_start": t0, "t_capture_end": t0 + CAP, "t_attacker_thread_start": t0 + 20.0,
            "t_attack_start": steps[0]["t_start"], "t_attack_end": steps[-1]["t_end"]}
    (d / "meta.json").write_text(json.dumps(meta))
    (d / "mtd_actions.jsonl").write_text("")
    (d / "tcn_ms.json").write_text(json.dumps({"tcn_ms": [5.0, 6.0, 7.0], "obs_mask": meta["obs_mask"]}))
    frames = fc_frames(t0, gap)
    for w in range(int(CAP)):
        frames.append((t0 + w + 0.2, frame(MAC_ATT, MAC_CC, IP_ATT, IP_CC, 40000, 5760, b"x" * att_len)))
        if extra:
            frames.append((t0 + w + 0.4, frame(MAC_CC, MAC_GCS, IP_CC, IP_GCS, 9999, 9998, b"y" * 200)))
    frames.append((t0 + 1.25, arp(MAC_ATT)))
    write_pcap(d / "wifi.pcap", frames)
    with open(base / "runs" / "cc_cpu.jsonl", "a") as f:
        f.write(json.dumps({"run_id": name, "arm": arm, "block": block, "cc_cpu_cores": CPU[arm]}) + "\n")
    rec = {"block": block, "arm": arm, "try": tr, "stack": stack,
           "result": {"run": name, "objective_reached": reached, "valid": valid}}
    with open(base / ("runs_s%d.jsonl" % stack), "a") as f:
        f.write(json.dumps(rec) + "\n")
    (base / "logs").mkdir(exist_ok=True)
    (base / "logs" / ("b%d_%s_t%d.txt" % (block, arm, tr))).write_text("ok\n")
    return name


ORDERS = {0: ["none", "constant", "ppo", "ppo_nocti"], 1: ["ppo", "none", "ppo_nocti", "constant"],
          2: ["constant", "ppo", "none", "ppo_nocti"], 3: ["none", "ppo", "constant", "ppo_nocti"]}


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    b = tmp_path_factory.mktemp("s41")
    (b / "runs").mkdir()
    blocks = [{"block": k, "stack": k % 2, "type": "member", "scenario": "SC1_mission_hijack", "arms": ORDERS[k],
               "seed": 37000 + k} for k in range(4)]
    (b / "blocks.json").write_text(json.dumps(blocks))
    (b / "start.json").write_text(json.dumps({
        "policy_dir": "/p/cti", "policy_dir_nocti": "/p/nocti", "seed_pol": 6, "seed_pol_nocti": 6,
        "const_json": "/p/const.json", "start": dt.datetime.fromtimestamp(T_BASE - 100).isoformat()}))
    (b / "deadline").write_text("%d" % (T_BASE + 1e6))
    slot = 0
    for k in range(3):
        for arm in ORDERS[k]:
            if k == 1 and arm == "constant":          # invalid, re-run once: valid
                make_run(b, k, k % 2, arm, 0, slot, valid=False)
                slot += 1
                make_run(b, k, k % 2, arm, 1, slot)
            elif k == 2 and arm == "ppo":             # both attempts invalid: block dropped
                make_run(b, k, k % 2, arm, 0, slot, valid=False)
                slot += 1
                make_run(b, k, k % 2, arm, 1, slot, valid=False)
            else:
                make_run(b, k, k % 2, arm, 0, slot)
            slot += 1
        (b / ("done_b%d" % k)).write_text("")
    make_run(b, 3, 1, "none", 0, slot)                # block 3 not finished (no done marker)
    return b


R_EXP = {"none": 101 / 600, "constant": 201 / 600, "ppo": 1.0, "ppo_nocti": 590 / 600}
B_EXP = {"none": 1.0, "constant": 1.0, "ppo": 0.0, "ppo_nocti": 0.0}


def tool_json(path, mutate=None):
    by_arm = {"member|%s" % a: {"n": 2, "R_600": R_EXP[a], "breach_600": B_EXP[a]} for a in ARMS}
    paired = {}
    for a, b in [("ppo", "constant"), ("ppo", "ppo_nocti"), ("ppo", "none"), ("constant", "none")]:
        for m, E in (("R_600", R_EXP), ("breach_600", B_EXP)):
            d = E[a] - E[b]
            paired["member|%s|%s-%s" % (m, a, b)] = {"blocks": 2, "mean_diff": d, "ci95": [d, d]}
    extra_len = len(frame(MAC_CC, MAC_GCS, IP_CC, IP_GCS, 9999, 9998, b"y" * 200))
    res = {"blocks_complete": 2, "blocks_dropped": [2], "by_arm": by_arm, "paired": paired,
           "primary": {"member|R_600|ppo-constant": {"p_holm": 0.0, "holm_reject": True},
                       "member|R_600|ppo-ppo_nocti": {"p_holm": 0.0, "holm_reject": True}},
           "latency": {"overall": {"close_to_in_force_ms": {"median": 530.0, "p95": 530.0, "max": 530.0},
                                   "infer_plus_policy_ms": {"median": 10.0}, "tcn_ms": {"median": 6.0, "max": 7.0}},
                       "by_arm": {"ppo": {"mtd_step_ms": {"median": 20.0}}}},
           "resources": {"by_arm": {"ppo": {
               "c2_nonattacker_Bps_span": {"mtd_extra_vs_block_none": {"median": 630 * extra_len / SPAN}},
               "cc_cpu_cores": {"absolute": {"median": 0.2}, "mtd_extra_vs_block_none": {"median": 0.1}}}}}}
    if mutate:
        mutate(res)
    path.write_text(json.dumps(res))
    return path


def test_synthetic_run_set_passes(base, tmp_path):
    tj = tool_json(tmp_path / "s41_result.json")
    rep = a41.audit(str(base), str(tj), jobs=1)
    assert rep["overall"] == "PASS", ([c for c in rep["comparisons"] if c["pass"] is False],
                                      rep["integrity"]["errors"], rep["required_not_found"])
    av = rep["audit_values"]
    for a in ARMS:
        assert av["arms"][a]["R_600"] == pytest.approx(R_EXP[a], abs=1e-12)
        assert av["arms"][a]["breach_600"] == B_EXP[a]
    assert av["blocks"]["included"] == [0, 1] and av["blocks"]["dropped"] == [2]
    assert av["blocks"]["not_finished"] == [3]
    assert av["holm"]["R_600|ppo-constant"]["reject"] is True
    lat = av["latency"]["all"]
    assert lat["total_ms"]["median"] == pytest.approx(530.0, abs=1e-3)
    assert lat["close_to_infer_start_ms"]["median"] == pytest.approx(500.0, abs=1e-3)
    assert lat["tcn_ms"]["n"] == 2 * 4 * 3
    res = av["resources"]
    extra_len = len(frame(MAC_CC, MAC_GCS, IP_CC, IP_GCS, 9999, 9998, b"y" * 200))
    assert res["ppo"]["c2_extra_non_attacker_Bps_vs_none"]["median"] == pytest.approx(630 * extra_len / SPAN)
    assert res["constant"]["c2_extra_non_attacker_Bps_vs_none"]["median"] == pytest.approx(0.0, abs=1e-9)
    assert res["constant"]["c2_extra_attacker_Bps_vs_none"]["median"] == pytest.approx(630 * 200 / SPAN)
    assert res["ppo"]["cpu_extra_cores_vs_none"]["median"] == pytest.approx(0.10)
    assert av["attacker_macs_seen"] == ["02:00:00:00:00:aa"]
    # the alternative attack-start rule moves the PPO run (its first step record starts 39.5 s late)
    sens = av["definition_sensitivity"]["values"]["R_600_ta_first_step"]["arms"]
    assert sens["ppo"] == pytest.approx(1.0) and sens["none"] == pytest.approx(R_EXP["none"])
    assert not rep["integrity"]["errors"]
    found = {c["quantity"] for c in rep["comparisons"] if c["pass"] is not None}
    for q in ("holm.ppo-constant.p_holm", "holm.ppo-ppo_nocti.reject", "latency.all.total_ms.median",
              "latency.all.infer_ms.median", "latency.ppo.mtd_step_ms.median",
              "resources.ppo.c2_extra_non_attacker_Bps_vs_none.median", "resources.ppo.cpu_cores.median",
              "resources.ppo.cpu_extra_cores_vs_none.median", "member.R_600.ppo-ppo_nocti.ci95_lo"):
        assert q in found, q


def test_tampered_tool_value_fails(base, tmp_path):
    def bump(r):
        r["by_arm"]["member|ppo_nocti"]["R_600"] += 1e-3
    tj = tool_json(tmp_path / "s41_result.json", bump)
    out = tmp_path / "audit.json"
    assert a41.main([str(base), str(tj), "--out", str(out), "--jobs", "1"]) == 1
    rep = json.loads(out.read_text())
    assert [c["quantity"] for c in rep["comparisons"] if c["pass"] is False] == ["member.ppo_nocti.R_600"]


def test_missing_required_quantity_fails(base, tmp_path):
    def drop(r):
        del r["paired"]["member|R_600|ppo-ppo_nocti"]
    rep = a41.audit(str(base), str(tool_json(tmp_path / "t.json", drop)), jobs=1)
    assert rep["overall"] == "FAIL"
    assert "member.R_600.ppo-ppo_nocti.mean_diff" in rep["required_not_found"]


def test_label_gate_and_duplicates_are_flagged(base, tmp_path):
    import shutil
    b2 = tmp_path / "copy"
    shutil.copytree(base, b2)
    run = next(p for p in (b2 / "runs").iterdir() if p.is_dir() and "_ppo_" in p.name)
    m = json.loads((run / "meta.json").read_text())
    if m["arm"] == "ppo":
        m["policy_stem"] = "/p/nocti/rate_policy_f1.0_s6"         # PPO-CTI arm running the noCTI policy
    else:
        m["obs_mask"] = None                                       # noCTI arm without the CTI mask
    (run / "meta.json").write_text(json.dumps(m))
    line = (b2 / "runs_s0.jsonl").read_text().splitlines()[0]
    with open(b2 / "runs_s0.jsonl", "a") as f:
        f.write(line + "\n")
    rep = a41.audit(str(b2), str(tool_json(tmp_path / "t.json")), jobs=1)
    kinds = {e["kind"] for e in rep["integrity"]["errors"]}
    assert "label_gate_failure" in kinds and "duplicate_run_record" in kinds
    assert rep["overall"] == "FAIL"


def test_mavlink_stream_split_frames_and_bad_crc():
    mav = mavd.MAVLink(None, srcSystem=1, srcComponent=1)
    def pk(msg):
        buf = msg.pack(mav)
        mav.seq += 1
        return buf
    a = pk(mav.heartbeat_encode(2, 3, 0, 0, 4))
    b = pk(mav.attitude_encode(1, 0, 0, 0, 0, 0, 0))
    bad = bytearray(pk(mav.heartbeat_encode(2, 3, 0, 0, 4)))
    bad[-1] ^= 0xFF
    s = a41.MavStream()
    got = s.feed(a + b[:5]) + s.feed(b[5:] + bytes(bad) + b"\x00\x01")
    assert [(x[0], x[1], x[3]) for x in got] == [(1, 1, 0), (1, 1, 30)]
    assert [x[2] for x in got] == [0, 1]


def test_seq_loss_and_q_c2():
    seqs = [(0.0, 0), (0.1, 1), (0.2, 4), (0.3, 5), (0.4, 5), (5.0, 200)]
    assert a41.seq_loss(seqs).tolist() == [0, 0, 2, 0, 0, 0]
    s = {"hb_age_s": np.array([1.0, 3.25, 6.0, np.nan]), "fc_rx": np.array([10.0, 10, 10, 10]),
         "fc_lost": np.array([0.0, 0, 0, 0]), "fc_nominal": np.full(4, 20.0)}
    q = a41.q_c2(s)
    assert q.tolist() == pytest.approx([10 / 18, 0.5 * 10 / 18, 0.0, 0.0])


def test_p90_rule_and_ci_tolerances():
    x = list(range(30))
    s = a41.dstats(x)
    assert s["p90"] == 27.0 and s["p90_interp"] == pytest.approx(26.1)      # sorted[int(0.9 n)] vs linear
    assert a41.dstats([5.0])["p90"] == 5.0
    items = []
    a41.cmp_item(items, "r", 0.5234, 0.5353, 0.01, seed_range=[0.5224, 0.5382])
    a41.cmp_item(items, "r2", 0.5180, 0.5353, 0.01, seed_range=[0.5224, 0.5382])
    a41.cmp_item(items, "r3", 0.5300, 0.5353, 0.01, seed_range=[0.5224, 0.5382])
    assert [i["pass"] for i in items] == [True, False, True]
    assert items[0]["passed_by"] == "seed_range" and "seed_range" not in items[2]
    d = [-1.0] * 20 + [0.0] * 10
    b = a41.boot_mean(d, 2000, 2026)
    assert b["ci95_seed_range"]["seeds"] == [2026, 0, 1, 7, 12345]
    lo, hi = b["ci95_seed_range"]["hi"]
    assert lo <= b["ci95"][1] <= hi


def test_window_rules():
    t0 = 1000.0
    meta = {"t_capture_start": t0, "t_attacker_thread_start": t0 + 20.0, "t_attack_start": t0 + 60.0,
            "objective_reached": True, "path": ["x", "goal"],
            "steps": [{"technique": "x", "t_start": t0 + 60.0, "a2": {"attempts_before_last": [{"t_start": t0 + 20.4}]}},
                      {"technique": "goal", "t_start": t0 + 90, "t_end": t0 + 20.4 + 99.95}]}
    q = np.ones(630)
    R, br, info = a41.r600_breach(meta, q)                  # G = 0 from k >= ceil(99.95) = 100
    assert br and R == pytest.approx(100 / 600) and info["a"] == 20
    R2, _, i2 = a41.r600_breach(meta, q, "first_step")     # a = 60: G from bin 60 + ceil(60.35) = 121
    assert i2["a"] == 60 and R2 == pytest.approx(61 / 600)
    R4, _, _ = a41.r600_breach(meta, q, "first_attempt", "containing")   # floor(120.35) = 120 -> 100 ones
    R5, _, _ = a41.r600_breach(meta, q, "thread", "rel")                 # a = 20, ceil(100.35) = 101
    assert R4 == pytest.approx(100 / 600) and R5 == pytest.approx(101 / 600)
    meta["objective_reached"] = False
    q[600:] = 0.5                                           # unreached: bins after the capture use the tail median
    R3, br3, i3 = a41.r600_breach(meta, q[:610])
    assert not br3 and i3["extrapolated_bins"] == 10 and R3 == pytest.approx((580 + 10 * 0.5 + 10 * 0.5) / 600)
