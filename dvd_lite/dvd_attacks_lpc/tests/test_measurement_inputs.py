"""Missing, failed or mixed measurements must not turn into numbers: metrics, CTI windows, simulator inputs, statistics."""
import json
import pickle
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd"), str(ROOT / "cti"), str(ROOT / "tools"), str(ROOT / "mtd_internal")]

from tifs.config import ATTACKER_IP, LEVELS, MECHS, RESOURCES  # noqa: E402
from tifs.metrics import network, resilience  # noqa: E402


# --------------------------------------------------------------------------------- attacker model
def test_rising_level_stops_as_often_as_the_final_level():
    from tifs.attacker.profiles import SLOTS, Attacker
    i = MECHS.index("rate_limit")
    stopped = 0
    for u in np.linspace(0.0005, 0.9995, 1000):
        U = np.zeros((64, SLOTS))
        U[:, i] = u
        a = Attacker("A1", ["mode_inject"], {}, lambda m, l, t: {0.5: 0.5, 1.0: 0.8}[l], {}, [3], U)
        a.begin(0)
        for t, l in enumerate((0.5, 0.5, 1.0)):
            lv = np.zeros(len(MECHS), int)
            lv[i] = LEVELS.index(l)
            a.window(t, lv)
        stopped += not a.reached
    assert stopped / 1000 == pytest.approx(0.8, abs=0.002)


def test_retrying_attacker_needs_a_finite_rescan_time():
    from tifs.attacker.profiles import SLOTS, Attacker
    with pytest.raises(ValueError, match="finite"):
        Attacker("A2", ["mode_inject"], {}, None, {}, [3], np.zeros((64, SLOTS)), h=float("inf"))


# --------------------------------------------------------------------------------- metrics
def _stream(rates):
    t = np.concatenate([s + np.arange(r) / r for s, r in enumerate(rates)])
    return pd.DataFrame({"t": t, "lost_before": 0, "reordered": 0, "stream": 0})


@pytest.mark.parametrize("acked,expected", [(6, [10] * 5 + [0] * 5), ("", [10] * 10)])
def test_lower_telemetry_rate_set_by_the_defence_is_not_a_loss(acked, expected):
    meta = {"mtd_actions": [{"t": 5.0, "mech": "fc_stream_div", "what": "move", "acked": acked}]}
    ls = _stream([10] * 5 + [2] * 5)
    tr = pd.DataFrame({"t": [], "pdv": [], "jitter": [], "ipdv": [], "seg": []}, dtype=float)
    c2 = pd.DataFrame({"t": np.arange(10.0), "msg": "HEARTBEAT"})
    pk = pd.DataFrame({"t": [0.0], "cap": ["br"], "bytes": [100]})
    until = network.stream_rate_change(meta)
    if not acked:
        ls = _stream([10] * 7 + [2] * 3)                  # the old, ineffective actuator: an outage stays an outage
    s = network.per_second(pk, c2, tr, ls, 0.0, 10, until)
    assert s.fc_nominal.tolist() == expected
    after = network.phase_summary(pk, c2, tr, ls, 5.0, 10.0, until)["fc_delivery_deficit_pct"]
    assert (after is None) == bool(acked)


def test_phases_start_with_the_first_attempt():
    st = {"i": 0, "technique": "mode_inject", "t_start": 80.0, "t_end": 90.0,
          "a2": {"attempts_before_last": [{"t_start": 30.0, "t_end": 40.0}]}}
    meta = {"t_capture_start": 0.0, "t_capture_end": 100.0, "t_attack_start": 80.0, "t_attack_end": 90.0, "steps": [st]}
    assert network.phases(meta)["attack"] == (30.0, 90.0)
    r = resilience.resilience(pd.DataFrame({"Q": np.ones(100)}), meta)
    assert r["horizon_s"] == 70


def test_detection_to_defence_needs_a_change():
    from tifs.netprobe import defence_loop_latency
    log = [{"t_rel": t, "cti": {"technique": "recon_scan" if t >= 5 else "benign"},
            "applied": {"rate_limit": 1.0 if t >= up else 0.5}} for up in (99,) for t in range(1, 10)]
    meta = {"t_capture_start": 0.0, "t_attack_start": 3.0, "mtd_log": log}
    assert defence_loop_latency(meta)["detection_to_mtd_s"] is None        # on since the start: no reaction
    for e in log:
        e["applied"]["rate_limit"] = 1.0 if e["t_rel"] >= 7 else 0.5
    assert defence_loop_latency(meta)["detection_to_mtd_s"] == 2


# --------------------------------------------------------------------------------- captures and CTI windows
def _run_dir(d, attacker=True, wifi=True):
    from scapy.all import IP, TCP, Ether, Raw, wrpcap
    d.mkdir(parents=True)
    src = ATTACKER_IP if attacker else "10.13.0.4"
    pk = []
    for t in range(60):
        p = Ether() / IP(src=src if 30 <= t < 50 else "10.13.0.4", dst="10.13.0.3") / TCP(dport=5760) / Raw(b"x" * 40)
        p.time = 1000.0 + t + 0.5
        pk.append(p)
    wrpcap(str(d / "br.pcap"), pk)
    if wifi:
        wrpcap(str(d / "wifi.pcap"), pk)
    step = {"i": 0, "technique": "mode_inject", "t_start": 1045.0, "t_end": 1050.0,
            "a2": {"attempts_before_last": [{"t_start": 1030.0, "t_end": 1035.0}]}}
    (d / "meta.json").write_text(json.dumps({"run_id": d.name, "attack": "campaign", "kind": "campaign", "context": "flight",
        "t_capture_start": 1000.0, "t_capture_end": 1060.0, "t_attack_start": 1045.0, "t_attack_end": 1050.0, "steps": [step]}))
    return d


def test_failed_attempts_are_attack_windows_and_broken_runs_are_left_out(tmp_path):
    pytest.importorskip("scapy.all")
    raw = tmp_path / "raw"
    _run_dir(raw / "good")
    _run_dir(raw / "no_attacker", attacker=False)
    _run_dir(raw / "no_wifi", wifi=False)
    cmd = [sys.executable, str(ROOT / "cti/build_windows.py"), str(raw), str(tmp_path / "w.csv")]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 1 and "2 runs left out: no_attacker, no_wifi" in r.stdout, r.stderr
    w = pd.read_csv(tmp_path / "w.csv")
    assert set(w.run_id) == {"good"}
    assert w.w[w.label_time == "mode_inject"].tolist() == [*range(30, 35), *range(45, 50)]
    assert subprocess.run([*cmd, "--allow-skipped"], capture_output=True).returncode == 0


@pytest.mark.skipif(not shutil.which("zstd"), reason="zstd not installed")
def test_damaged_compressed_capture_is_an_error(tmp_path):
    from scapy.all import IP, UDP, Ether, Raw, wrpcap
    from tifs import pcapio
    rng = np.random.default_rng(0)
    wrpcap(str(tmp_path / "x.pcap"), [Ether() / IP() / UDP() / Raw(rng.bytes(1000)) for _ in range(600)])
    subprocess.run(["zstd", "-q", "--rm", str(tmp_path / "x.pcap")], check=True)
    assert sum(1 for _ in pcapio.packets(tmp_path / "x.pcap")) == 600
    with pcapio.reader(tmp_path / "x.pcap") as rd:                     # stopping early is fine
        next(iter(rd))
    z = tmp_path / "x.pcap.zst"
    z.write_bytes(z.read_bytes()[:-200_000])
    with pytest.raises(OSError, match="incomplete"):
        for _ in pcapio.packets(tmp_path / "x.pcap"):
            pass


def test_stored_cti_results_of_other_data_are_refused(tmp_path):
    pytest.importorskip("torch")
    import flow40_eval_v2 as ev
    w = tmp_path / "w.csv"
    w.write_text("a\n1\n")
    fp = tmp_path / "f0_s0_rf.pkl"
    fp.write_bytes(pickle.dumps({"data_key": ev.data_key(w)}))
    ev.check_key(fp, ev.data_key(w))
    w.write_text("a\n2\n")
    with pytest.raises(SystemExit):
        ev.check_key(fp, ev.data_key(w))


# --------------------------------------------------------------------------------- simulator inputs
def _resources(tmp_path, rows):
    f = tmp_path / "res.json"
    base = dict.fromkeys(RESOURCES, 0.0) | {"c2_gap_s": 1.0}
    f.write_text(json.dumps({"rows": [{**base, "mech": "none", "level": 0.0, "context": c} for c in ("flight", "ground")]
                             + [{**base, **r} for r in rows]}))
    return f


def test_unmeasured_level_is_not_free(tmp_path):
    ppo = pytest.importorskip("multi_mtd_ppo")
    row = {"level": 0.5, "context": "flight"}
    f = _resources(tmp_path, [{"mech": "rate_limit", **row}, {"mech": "mav_decoy", **row, "c2_gap_s": None},
                              {"mech": "fc_stream_div", **row, "fc_param_writes_per_min": 6.0}])
    U, gap, _ = ppo.load_resources(f)
    j = LEVELS.index(0.5)
    ok = {m: bool(np.isfinite(gap["flight"][i, j])) for i, m in enumerate(MECHS)}
    assert ok["rate_limit"] and not ok["mav_decoy"] and not ok["fc_stream_div"] and not ok["ip_shuffle"]
    env = ppo.TraceEnv.__new__(ppo.TraceEnv)
    env.gap = gap
    for flight in (True, False):
        mk = env.mask(flight)
        assert mk[MECHS.index("rate_limit"), j] and not mk[MECHS.index("fc_stream_div"), j] and mk[:, 0].all()
    U, gap, _ = ppo.load_resources(f, registered=True)                 # the registered reading stays available
    assert not np.isinf(gap["flight"]).any() and U["flight"][MECHS.index("fc_stream_div"), j].max() == 6.0
    f = _resources(tmp_path, [{"mech": "mav_decoy", **row, "c2_gap_s": 1.0, "failed": [{"what": "failed"}]}])
    assert np.isinf(ppo.load_resources(f)[1]["flight"][MECHS.index("mav_decoy"), j])     # the decoy never ran
    f = _resources(tmp_path, [{"mech": "fc_stream_div", **row, "failed": []}])        # measured after the fix
    assert np.isfinite(ppo.load_resources(f)[1]["flight"][MECHS.index("fc_stream_div"), j])


@pytest.mark.parametrize("mech,tech,use", [("ip_shuffle", "mode_inject", "blocked"), ("web_port_hop", "cc_bruteforce", "blocked"),
                                           ("web_port_hop@0.5", "mode_inject", "drop"), ("mav_decoy", "cc_bruteforce", "drop"),
                                           ("fc_stream_div", "mode_inject", "drop"), ("none", "mode_inject", "drop")])
def test_socket_error_counts_only_for_a_mechanism_that_can_cause_it(mech, tech, use):
    ppo = pytest.importorskip("multi_mtd_ppo")
    r = {"mech": mech, "tech": tech, "achieved": False, "status": "tool_error",
         "attacker_log": {"error": "[Errno 111] Connection refused"}}
    assert ppo.effect_row_use(r) == use


def test_missing_reference_and_reused_runs_are_refused():
    ppo = pytest.importorskip("multi_mtd_ppo")
    pred = pd.DataFrame({"path": ["recon_scan>mode_inject"]})
    ppo.check_references(pred, {"recon_scan": 1.0, "mode_inject": 0.5})
    for base in ({"recon_scan": 1.0}, {"recon_scan": 1.0, "mode_inject": 0.0}):
        with pytest.raises(SystemExit, match="mode_inject"):
            ppo.check_references(pred, base)
    a, b = pd.DataFrame({"run_id": ["a"]}), pd.DataFrame({"run_id": ["b"]})
    ppo.check_held_out([a], [b], "test")
    with pytest.raises(SystemExit):
        ppo.check_held_out([a, b], [b], "test")


def test_sight_time_is_a_value_that_fits_best():
    import fit_timing as ft
    # one trial fits for a <= 0.20, the other for a >= 0.61: two separate best intervals; their overall mean (0.57)
    # fits neither trial
    row = lambda move, ok: {"spec": s, "t_recon_start": 0.0, "t_recon_end": 1.0, "t_attack_start": 2.0,  # noqa: E731
                            "moves": [move], "achieved": ok}
    rows = []
    for s in ("ip_shuffle@1.0", "mav_port_hop@1.0"):
        rows += [row(0.205, False), row(0.605, True)]
    best, info = ft.fit(rows)
    assert info["address"]["a_interval"] == [0.61, 1.0] and 0.8 <= best["address"] <= 0.81
    with pytest.raises(SystemExit, match="mav_port_hop"):
        ft.fit([r for r in rows if r["spec"].startswith("ip")])


# --------------------------------------------------------------------------------- statistics
def _ppo_grid(tmp_path, cti, ref):
    """one fold, member, budget 0.5, attacker A1; cti / ref: breaches of 20 episodes per run"""
    ev = lambda per_run: {"breach_ep": [int(e < k) for k in per_run for e in range(20)],  # noqa: E731
                          "run_ep": [r for r in range(len(per_run)) for _ in range(20)]}
    d = tmp_path / "ppo/main/member/cti/p0/b0.5/f0"
    d.mkdir(parents=True)
    g = {"greedy": {"breach": 0.1, "feasible_all": True}, "val_greedy": {"feasible_all": True}}
    (d / "multi_mtd_ppo_report.json").write_text(json.dumps({"ppo": {"0.5": {"seeds": [g], "selected_median": {"seed": 0},
        "attacker_levels": {"A1": {"ppo": ev(cti), "best_static": ev(ref)}}}}}))
    subprocess.run([sys.executable, str(ROOT / "tools/ppo_grid_stats.py"), str(tmp_path / "ppo"), str(tmp_path / "out")],
                   check=True, capture_output=True)
    c = json.loads((tmp_path / "out.json").read_text())["cells"]["member|0.5|A1"]["comparisons"]["cti_ppo_vs_best_static"]
    return c


def test_replays_of_one_run_do_not_make_a_result_significant(tmp_path):
    c = _ppo_grid(tmp_path, [0, 10, 10, 10, 10, 10], [20, 10, 10, 10, 10, 10])     # the whole difference is one run
    assert c["p"] < 1e-4 and c["p_decision"] == c["p_traj"] == 1.0 and c["p_holm"] == 1.0


def test_consistent_difference_stays_significant(tmp_path):
    c = _ppo_grid(tmp_path, [4] * 8, [10] * 8)
    assert c["p_decision"] == c["p"] < 0.05


def _closed_loop_run(d, rid, policy="ppo", rep=301, reached=True, **kw):
    meta = {"run_id": rid, "kind": "closed_loop", "scenario": "SC2", "policy": policy, "context": "flight",
            "attacker_profile": "A2", "wifi_attacker": {"ip": "x"}, "valid_run": True, "objective_reached": reached,
            "objective_complete_run": True, "t_capture_start": 0.0, "t_capture_end": 100.0, "prepare": {"ok": True},
            "steps": [{"i": 0, "technique": "mode_inject", "status": "ok"}], **kw}
    (d / rid).mkdir(parents=True)
    (d / rid / "meta.json").write_text(json.dumps(meta))


def test_runs_without_a_flying_vehicle_leave_the_paired_test(tmp_path):
    d = tmp_path / "data/mtd_closed_loop"
    for rep, prep in ((301, True), (302, False)):
        for pol in ("ppo", "static_all"):
            _closed_loop_run(d, f"T_{pol}_wifi_A2_r{rep}", pol, rep, prepare={"ok": prep if pol == "ppo" else True})
    _closed_loop_run(d, "T_threshold_wifi_A2_r303", "threshold", 303, valid_run=False, t_capture_end=None, steps=[])
    subprocess.run([sys.executable, str(ROOT / "tools/closed_loop_a2_stats.py"), str(tmp_path), str(tmp_path / "s")],
                   check=True, capture_output=True)
    s = json.loads((tmp_path / "s.json").read_text())["summary"]
    assert (s["n_runs"], s["n_invalid"]) == (5, 2) and s["comparisons"]["ppo_vs_static_all"]["blocks"] == 1


def test_closed_loop_conditions_are_not_mixed_and_invalid_repeats_do_not_replace_runs(tmp_path):
    d = tmp_path / "runs"
    for pol in ("ppo", "none"):
        _closed_loop_run(d, f"20261220T01_{pol}_r1", pol)
        _closed_loop_run(d, f"20261220T03_{pol}_A1_r1", pol, attacker_profile="A1")
    _closed_loop_run(d, "20261220T02_ppo_r1", reached=False, valid_run=False)          # later, invalid
    cmd = [sys.executable, str(ROOT / "tools/closed_loop_stats.py"), "--runs", str(d), "--metrics", "-", "--out", str(tmp_path / "o.json")]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode != 0 and "A1/flight/wifi, A2/flight/wifi" in r.stderr
    subprocess.run([*cmd, "--condition", "A2/flight/wifi"], check=True, capture_output=True)
    o = json.loads((tmp_path / "o.json").read_text())
    assert o["per_policy"]["ppo"]["reached"]["p"] == 1.0 and o["excluded_invalid"] == ["20261220T02_ppo_r1"]


def test_probe_check_without_data_is_not_a_pass(tmp_path):
    import net_metrics as nm
    a = type("A", (), {"on": str(tmp_path), "off": str(tmp_path), "out": str(tmp_path / "o.json")})
    nm.cmd_probecheck(a)
    assert json.loads((tmp_path / "o.json").read_text())["probe_ok"] is False
