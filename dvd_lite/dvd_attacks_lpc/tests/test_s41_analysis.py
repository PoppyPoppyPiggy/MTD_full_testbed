"""§41 analysis (tools/s41_analysis.py): s33_analysis with four arms, primary contrasts + Holm(2), latency."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import s41_analysis as s41  # noqa: E402

DUMMY = {}


def fake_series(args):
    """stands in for cl2_resilience.series_of (pcap analysis): a tiny csv"""
    f = Path(args[1]) / f"{Path(args[0]).name}.csv"
    f.write_text("t_rel,x\n0,0\n")
    return str(f)


def fake_metrics(meta, s, cost, missing):
    return {"R_600": meta["_R"], "reached_by_600": meta["_breach"], "t_goal_s": None}


def mtd_log(n, t0, tcn=True):
    L = []
    for i in range(n):
        close = t0 + 1.0 + i
        L.append({"t_rel": 1.0 + i, "infer_ms": 10.0 + i, "mtd_step_ms": 2.0 * i, "skipped_windows": 0,
                  "t_decision": close + 0.5 + (10.0 + i) / 1000, "t_in_force": close + 0.6 + i / 100,
                  "rho": {"ip_shuffle": 0.0}, "level": {"src_quarantine": 1.0}, "u": {"rate_limit": 0.5}})
    return L


CPU = {"none": 0.17, "constant": 0.20, "ppo": 0.25, "ppo_nocti": 0.60}      # ppo_nocti extra 0.43 > 0.333
WIFI = {"none": 40000.0, "constant": 40100.0, "ppo": 40300.0, "ppo_nocti": 40200.0}


def make_base(tmp, arms=("none", "constant", "ppo", "ppo_nocti"), blocks=8, R=None, tcn=True, none_tcn=True):
    """a §41-shaped run set; the sims (sim_cti / sim_nocti / sim_ms.json) live in tmp.parent"""
    R = R or {"none": 0.4, "constant": 0.6, "ppo": 0.8, "ppo_nocti": 0.8}
    rng = np.random.default_rng(0)
    (tmp / "runs").mkdir(parents=True)
    (tmp / "start.json").write_text(json.dumps({"seed_pol": 6, "seed_pol_nocti": 6}))
    cc = open(tmp / "runs" / "cc_cpu.jsonl", "w")
    with open(tmp / "runs_s0.jsonl", "w") as f:
        for b in range(blocks):
            (tmp / f"done_b{b}").write_text("")
            noise = 0.05 * rng.standard_normal()
            for arm in arms:
                run = f"2026T{b:02d}_s0_F02_flight_{arm}_member_r0"
                for t, valid in ((0, False), (1, True)):       # an invalid try first: the valid last one is used
                    f.write(json.dumps({"block": b, "arm": arm, "try": t, "stack": 0,
                                        "result": {"run": run if valid else run + "_bad", "valid": valid}}) + "\n")
                d = tmp / "runs" / run
                d.mkdir()
                t0 = 1000.0 + b
                meta = {"kind": "closed_loop_rate", "arm": arm, "block": b, "attacker_type": "member",
                        "scenario": "F02", "objective_reached": False, "t_capture_start": t0,
                        "mtd_log": mtd_log(3, t0), "moves": [], "wifi_attacker": {"join": {"associated": True}},
                        "_R": R[arm] + noise + ((0.02 if b % 2 else -0.02) if arm == "ppo" else 0.0), "_breach": False}
                if arm in ("ppo", "ppo_nocti"):
                    meta["policy_stem"] = f"{tmp.parent}/rate_policy_f1.0_s6"
                if arm == "ppo_nocti":
                    meta["obs_mask"] = "cti"
                (d / "meta.json").write_text(json.dumps(meta))
                if tcn and (arm != "none" or none_tcn):
                    (d / "tcn_ms.json").write_text(json.dumps({
                        "tcn_ms": [5.0, 6.0, 7.0] if arm != "constant" else [5.0, 6.0],
                        "obs_mask": "cti" if arm == "ppo_nocti" else None,
                        "const_json": str(tmp.parent / "sim_ms.json") if arm == "constant" else None}))
                (d / "wifi.pcap").write_text("")
                # cc_cpu.jsonl logs ppo_nocti runs as "ppo" (before the relabel): the join must use run_id
                cc.write(json.dumps({"run_id": run, "arm": "ppo" if arm == "ppo_nocti" else arm, "block": b,
                                     "window_s": 600.0, "cc_cpu_cores": CPU[arm] + 0.001 * b}) + "\n")
    cc.close()
    return tmp


ATT = {"none": 100.0, "constant": 5000.0, "ppo": 2000.0, "ppo_nocti": 1000.0}     # attacker B/s


def fake_pcap(path, attacker_ip=None):
    arm = next(a for a in ("ppo_nocti", "constant", "none", "ppo") if f"_{a}_" in str(path))
    b = int(path.parent.name[5:7])
    tot = int((WIFI[arm] + b) * 500)                           # span 500 s
    att = int(ATT[arm] * 500)
    return {"bytes": tot, "frames": 1000, "span_s": 500.0, "linktype": 1, "attacker_ip": attacker_ip,
            "attacker_bytes": att, "non_attacker_bytes": tot - att, "other_bytes": 50 * 500,
            "attacker_macs": ["02:00:00:00:00:c8"], "mac_learned": True}


@pytest.fixture
def stub(monkeypatch):
    monkeypatch.setattr(s41.s33, "series_of", fake_series)
    monkeypatch.setattr(s41.s33, "run_metrics", fake_metrics)
    monkeypatch.setattr(s41, "pcap_stats", fake_pcap)


def sims(tmp):
    bt = lambda r: {"member_active": {"n": 10, "R": r, "breach": 0.1}, "outsider_active": {"n": 10, "R": 1.0, "breach": 0}}
    cti = {"ppo": {"1.0": {"selected_median": {"seed": 6, "heldout_eval": {"by_type": bt(0.97)}}}},
           "baselines": {"no_mtd": {"by_type": bt(0.88)}}}
    nocti = {"ppo": {"1.0": {"selected_median": {"seed": 6, "heldout_eval": {"by_type": bt(0.96)}}}}}
    ms = {"winner": {"heldout": {"by_type": bt(0.95)}}}
    paths = []
    for nm, obj in (("cti", cti), ("nocti", nocti), ("ms", ms)):
        p = tmp / f"sim_{nm}.json"
        p.write_text(json.dumps(obj))
        paths.append(str(p))
    return paths


def run_main(tmp, base, monkeypatch, extra=()):
    cti, nocti, ms = sims(tmp)
    out = tmp / "out" / "s41.json"
    monkeypatch.setattr(sys, "argv", ["s41_analysis.py", str(base), "--out", str(out), "--sim-cti", cti,
                                      "--sim-nocti", nocti, "--sim-const", ms, "--jobs", "1", *extra])
    s41.main()
    return json.loads(out.read_text())


# ------------------------------------------------------------------------------------------------ pieces
def test_holm_and_bootstrap_p():
    assert s41.holm({"a": 0.01, "b": 0.04}) == pytest.approx({"a": 0.02, "b": 0.04})
    assert s41.holm({"a": 0.03, "b": 0.02}) == pytest.approx({"a": 0.04, "b": 0.04})
    b = s41.boot_p(np.full(10, 0.1))
    assert b["p_two_sided"] == 0.0 and b["p_one_sided_le0"] == 0.0 and b["ci95"] == pytest.approx([0.1, 0.1])
    b = s41.boot_p(np.array([-1.0, 1.0] * 10))
    assert b["p_two_sided"] > 0.5
    assert s41.boot_p(np.array([0.3, -0.1, 0.2])) == s41.boot_p(np.array([0.3, -0.1, 0.2]))   # seeded


def test_latency_values(tmp_path):
    base = make_base(tmp_path, arms=("none", "constant", "ppo"), blocks=2, none_tcn=False)
    lat = s41.latency(s41.selected_runs(base))
    ov = lat["overall"]
    assert ov["runs"] == 6 and ov["windows"] == 18
    # window close -> inference start = 0.5 s for every window; in force = 0.6 s + i/100
    assert ov["close_to_infer_start_ms"]["median"] == pytest.approx(500.0, abs=1e-3)
    assert ov["close_to_in_force_ms"]["max"] == pytest.approx(620.0, abs=1e-3)
    assert ov["infer_plus_policy_ms"] == {"n": 18, "median": 11.0, "p95": 12.0, "max": 12.0}
    assert ov["mtd_step_ms"]["max"] == 4.0
    by = lat["by_arm"]
    assert list(by) == ["none", "constant", "ppo"]
    assert by["none"]["runs_without_tcn_ms"] == 2 and by["none"]["tcn_ms"]["n"] == 0
    assert by["constant"]["runs_tcn_len_mismatch"] == 2 and by["ppo"]["runs_tcn_len_mismatch"] == 0
    assert by["ppo"]["tcn_ms"] == {"n": 6, "median": 6.0, "p95": 7.0, "max": 7.0}


def test_latency_skips_runs_without_rate_log(tmp_path):
    d = tmp_path / "r"
    d.mkdir()
    (d / "meta.json").write_text(json.dumps({"kind": "closed_loop", "mtd_log": []}))
    assert s41.run_latency(d) is None and s41.run_latency(tmp_path / "missing") is None
    assert s41.latency([{"arm": "x", "dir": d}])["overall"]["runs"] == 0


def test_sim_shim_maps_budget_1_reports(tmp_path):
    cti, nocti, ms = sims(tmp_path)
    sh = s41.sim_shim(cti, nocti, ms)
    assert sh["ppo"]["0.5"]["selected_median"]["heldout_eval"]["by_type"]["member_active"]["R"] == 0.97
    assert sh["baselines"]["s41_ppo_nocti"]["by_type"]["member_active"]["R"] == 0.96
    assert sh["baselines"]["s41_constant"]["by_type"]["member_active"]["R"] == 0.95
    assert sh["baselines"]["no_mtd"]["by_type"]["member_active"]["R"] == 0.88
    sh = s41.sim_shim(cti, str(tmp_path / "none.json"), "")
    assert set(sh["baselines"]) == {"no_mtd"} and sh["ppo"]["0.5"]["selected_median"]


def test_series_cache_read_only(tmp_path, monkeypatch):
    base_cache, alt = tmp_path / "bc", tmp_path / "alt"
    base_cache.mkdir(); alt.mkdir()
    (base_cache / "runA.csv").write_text("x\n")
    monkeypatch.setitem(s41.s33.__dict__, "_orig_series_of", fake_series)
    monkeypatch.setenv("S41_ALT_CACHE", str(alt))
    assert s41._series_of((str(tmp_path / "runA"), str(base_cache))) == str(base_cache / "runA.csv")
    assert s41._series_of((str(tmp_path / "runB"), str(base_cache))) == str(alt / "runB.csv")
    assert not (base_cache / "runB.csv").exists()


# ------------------------------------------------------------------------------------------------ end to end
def test_four_arms(tmp_path, stub, monkeypatch):
    base = make_base(tmp_path / "base")
    r = run_main(tmp_path, base, monkeypatch)
    assert r["arms_present"] == ["constant", "none", "ppo", "ppo_nocti"]
    c1, c2 = r["primary"]["member|R_600|ppo-constant"], r["primary"]["member|R_600|ppo-ppo_nocti"]
    assert c1["blocks"] == 8 and c1["mean_diff"] == pytest.approx(0.2, abs=1e-9)
    assert c1["registered_decision"] is True and c1["statement"].startswith("confirmed")
    assert c1["ci95_s33"] == r["s33"]["paired"]["member|R_600|ppo-constant"]["ci95"]
    assert c1["holm_reject"] is True and c1["p_holm"] == 0.0
    # ppo vs ppo_nocti: +-0.02 per block, mean 0, CI includes 0 -> not confirmed
    assert c2["registered_decision"] is False and c2["statement"] == "CTI contribution not confirmed on the testbed"
    assert c2["holm_reject"] is False
    assert r["holm"]["complete_family"] is True
    ps = {k: r["primary"][k]["bootstrap_for_holm"]["p_two_sided"] for k in r["primary"]}
    assert {k: r["primary"][k]["p_holm"] for k in ps} == pytest.approx(s41.holm(ps))
    sa = r["s33"]["simulator_agreement"]
    assert sa["member|ppo_nocti|R_600"]["simulator"] == 0.96 and sa["member|constant|R_600"]["simulator"] == 0.95
    assert r["latency"]["by_arm"]["ppo_nocti"]["tcn_ms"]["n"] == 24
    assert Path(r["s33_output"]).exists() and Path(r["s33_output"]).with_suffix(".csv").exists()


def test_missing_arm_skips_its_contrast(tmp_path, stub, monkeypatch):
    base = make_base(tmp_path / "base", arms=("none", "constant", "ppo"), tcn=False)
    with pytest.raises(SystemExit) as e:                 # no tcn_ms.json: the gate refuses
        run_main(tmp_path, base, monkeypatch)
    assert e.value.code == 2
    r = run_main(tmp_path, base, monkeypatch, extra=("--no-gate",))
    assert r["label_gate"] == "skipped (--no-gate)"
    assert r["primary"]["member|R_600|ppo-ppo_nocti"]["status"] == "skipped: arm missing"
    assert r["primary"]["member|R_600|ppo-constant"]["status"] == "computed"
    assert r["holm"]["complete_family"] is False and r["holm"]["family"] == ["member|R_600|ppo-constant"]
    assert r["latency"]["overall"]["runs_without_tcn_ms"] == 24


def _meta(base, arm, b=0):
    return base / "runs" / f"2026T{b:02d}_s0_F02_flight_{arm}_member_r0"


def _edit(f, fn):
    d = json.loads(f.read_text())
    fn(d)
    f.write_text(json.dumps(d))


@pytest.mark.parametrize("breaker, needle", [
    (lambda B: _edit(_meta(B, "ppo") / "meta.json", lambda m: m.__setitem__("arm", "constant")), "!= meta arm"),
    (lambda B: _edit(_meta(B, "ppo_nocti") / "meta.json", lambda m: m.pop("obs_mask")), "without the CTI mask"),
    (lambda B: _edit(_meta(B, "ppo_nocti") / "tcn_ms.json", lambda m: m.__setitem__("obs_mask", None)),
     "without the CTI mask"),
    (lambda B: _edit(_meta(B, "ppo") / "tcn_ms.json", lambda m: m.__setitem__("obs_mask", "cti")), "carries the CTI"),
    (lambda B: _edit(_meta(B, "ppo") / "meta.json", lambda m: m.__setitem__("obs_mask", "cti")), "carries the CTI"),
    (lambda B: _edit(_meta(B, "constant") / "tcn_ms.json", lambda m: m.__setitem__("const_json", "/x/other.json")),
     "const_json"),
    (lambda B: _edit(_meta(B, "ppo") / "meta.json",
                     lambda m: m.__setitem__("policy_stem", m["policy_stem"].replace("f1.0", "f0.5"))), "policy_stem"),
    (lambda B: _edit(_meta(B, "ppo_nocti") / "meta.json",
                     lambda m: m.__setitem__("policy_stem", "/other/dir/rate_policy_f1.0_s6")), "policy_stem"),
    (lambda B: _edit(B / "start.json", lambda m: m.__setitem__("seed_pol_nocti", 5)), "selected_median seed"),
    (lambda B: _edit(B / "start.json", lambda m: m.pop("seed_pol")), "no seed_pol"),
    (lambda B: (_meta(B, "none") / "tcn_ms.json").unlink(), "no tcn_ms.json"),
])
def test_label_gate_refuses(tmp_path, stub, monkeypatch, capsys, breaker, needle):
    base = make_base(tmp_path / "base", blocks=2)
    breaker(base)
    with pytest.raises(SystemExit) as e:
        run_main(tmp_path, base, monkeypatch)
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert "gate FAILED" in err and needle in err
    assert not (tmp_path / "out" / "s41_s33.json").exists()          # nothing analysed


def test_resources_join_by_run_id_and_block_none_extra(tmp_path, stub, monkeypatch):
    base = make_base(tmp_path / "base")
    r = run_main(tmp_path, base, monkeypatch)
    assert r["label_gate"] == "passed (32 runs)"
    res = r["resources"]
    assert res["runs_missing_cc_cpu"] == 0 and res["runs_missing_wifi"] == 0
    cpu = res["by_arm"]["ppo_nocti"]["cc_cpu_cores"]
    assert cpu["absolute"]["median"] == pytest.approx(0.6035)       # ppo_nocti's own value, not the "ppo" record's
    ex = cpu["mtd_extra_vs_block_none"]
    assert ex["n"] == 8 and ex["median"] == pytest.approx(0.43) and ex["budget"] == 0.333
    assert ex["median_within_budget"] is False and ex["p90_within_budget"] is False
    assert res["by_arm"]["ppo"]["cc_cpu_cores"]["mtd_extra_vs_block_none"]["p90_within_budget"] is True
    c2 = res["by_arm"]["ppo"]["c2_Bps_span"]
    assert c2["absolute"]["median"] == pytest.approx(40303.5)
    assert c2["mtd_extra_vs_block_none"]["median"] == pytest.approx(300.0)
    assert c2["mtd_extra_vs_block_none"]["median_within_budget"] is True
    assert res["by_arm"]["ppo"]["c2_Bps_window"]["absolute"]["median"] == pytest.approx(40303.5 * 500 / 600)
    assert "mtd_extra_vs_block_none" not in res["by_arm"]["none"]["cc_cpu_cores"]
    # attacker split: ppo attacker 2000 B/s, none 100 B/s -> non-attacker extra = 300 - 1900
    assert res["by_arm"]["ppo"]["c2_attacker_Bps_span"]["absolute"]["median"] == pytest.approx(2000.0)
    na = res["by_arm"]["ppo"]["c2_nonattacker_Bps_span"]
    assert na["absolute"]["median"] == pytest.approx(38303.5)
    assert na["mtd_extra_vs_block_none"]["median"] == pytest.approx(-1600.0)
    assert na["mtd_extra_vs_block_none"]["budget"] == 22800.0
    assert res["by_arm"]["ppo"]["c2_other_Bps_span"]["absolute"]["median"] == pytest.approx(50.0)
    assert res["runs_attacker_mac_not_learned"] == []
    assert s41.p90(list(range(10))) == 9.0 and s41.p90([]) is None


AIP, AMAC, CC_MAC, FC_MAC, AP = "192.168.13.200", "02:00:00:00:00:c8", "02:00:00:00:00:01", "02:00:00:00:00:0e", \
    "02:00:00:00:00:aa"


def _write(path, pkts, linktype=None):
    from scapy.utils import wrpcap
    for i, p in enumerate(pkts):
        p.time = 100.0 + i                        # span = len - 1 seconds
    wrpcap(str(path), pkts, **({"linktype": linktype} if linktype else {}))
    return {k: len(bytes(p)) for k, p in zip(range(len(pkts)), pkts)}


def test_pcap_split_ethernet(tmp_path):
    from scapy.layers.inet import IP, UDP, TCP
    from scapy.layers.inet6 import ICMPv6ND_NS, IPv6
    from scapy.layers.l2 import ARP, Ether
    pk = [Ether(src=CC_MAC, dst=FC_MAC) / IP(src="192.168.13.1", dst="192.168.13.14") / UDP() / (b"x" * 100),  # 0 C2
          Ether(src=CC_MAC, dst=AMAC) / IP(src="192.168.13.1", dst=AIP) / TCP(),                             # 1 att
          Ether(src=AMAC, dst=CC_MAC) / IP(src=AIP, dst="192.168.13.1") / TCP() / (b"y" * 50),              # 2 att
          Ether(src=CC_MAC, dst="ff:ff:ff:ff:ff:ff") / ARP(psrc="192.168.13.1", pdst=AIP),                  # 3 att
          Ether(src=AMAC, dst="33:33:00:00:00:01") / IPv6() / ICMPv6ND_NS(),                              # 4 att MAC
          Ether(src=CC_MAC, dst=FC_MAC) / ARP(psrc="192.168.13.1", pdst="192.168.13.14"),                 # 5 other
          Ether(src=FC_MAC, dst="ff:ff:ff:ff:ff:ff") / IP(src="192.168.13.14", dst="192.168.13.255") / UDP()]  # 6
    L = _write(tmp_path / "e.pcap", pk)
    s = s41.pcap_stats(tmp_path / "e.pcap", AIP)
    assert s["linktype"] == 1 and s["frames"] == 7 and s["span_s"] == pytest.approx(6.0)
    assert s["bytes"] == sum(L.values())
    assert s["attacker_bytes"] == L[1] + L[2] + L[3] + L[4]
    assert s["non_attacker_bytes"] == L[0] + L[5] + L[6] and s["other_bytes"] == L[5]
    assert s["attacker_macs"] == [AMAC] and s["mac_learned"] is True
    # total is the unchanged s37b_wifi_load computation, with or without an attacker IP
    assert s41.pcap_stats(tmp_path / "e.pcap")["bytes"] == s["bytes"]
    assert s41.pcap_stats(tmp_path / "e.pcap")["attacker_bytes"] == 0
    # no frame from the attacker IP: the MAC cannot be learned (reported), IP/ARP matching still applies
    L2 = _write(tmp_path / "n.pcap", [pk[0], pk[1], pk[3], pk[4]])
    s = s41.pcap_stats(tmp_path / "n.pcap", AIP)
    assert s["mac_learned"] is False and s["attacker_macs"] == []
    assert s["attacker_bytes"] == L2[1] + L2[2] and s["other_bytes"] == 0


def test_pcap_split_dot11(tmp_path):
    from scapy.layers.dot11 import Dot11, Dot11Beacon, Dot11ProbeReq
    from scapy.layers.inet import IP, UDP
    from scapy.layers.l2 import LLC, SNAP
    data = lambda a1, a2, a3, src, dst: (Dot11(type=2, addr1=a1, addr2=a2, addr3=a3) / LLC() / SNAP()  # noqa: E731
                                         / IP(src=src, dst=dst) / UDP())
    pk = [data(AP, AMAC, CC_MAC, AIP, "192.168.13.1"),                         # 0 att (IP; teaches addr2)
          data(CC_MAC, AP, FC_MAC, "192.168.13.1", "192.168.13.14"),           # 1 C2
          Dot11(type=0, subtype=4, addr1="ff:ff:ff:ff:ff:ff", addr2=AMAC, addr3="ff:ff:ff:ff:ff:ff") / Dot11ProbeReq(),
          Dot11(type=0, subtype=8, addr1="ff:ff:ff:ff:ff:ff", addr2=AP, addr3=AP) / Dot11Beacon()]   # 3 other
    L = _write(tmp_path / "w.pcap", pk, linktype=105)
    s = s41.pcap_stats(tmp_path / "w.pcap", AIP)
    assert s["linktype"] == 105 and s["attacker_macs"] == [AMAC]
    assert s["attacker_bytes"] == L[0] + L[2] and s["other_bytes"] == L[3]
    assert s["non_attacker_bytes"] == L[1] + L[3]


def test_only_none_arm(tmp_path, stub, monkeypatch):
    base = make_base(tmp_path / "base", arms=("none",), blocks=2)
    r = run_main(tmp_path, base, monkeypatch)
    assert all(v["status"].startswith("skipped") for v in r["primary"].values())
    assert r["holm"]["family"] == []
