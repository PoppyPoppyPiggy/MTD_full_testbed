"""Attack-surface / reconnaissance profiles (tifs/attack_surface.py) in mtd/multi_mtd_ppo.py TraceEnv.
Synthetic one-run traces; no testbed, no training."""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd"), str(ROOT / "tests")]

import multi_mtd_ppo as mm  # noqa: E402
from tifs import attack_surface as asf  # noqa: E402
from test_sim_fidelity import SC2, breach, make_env, on, timing_for  # noqa: E402

IX = {m: i for i, m in enumerate(mm.MECHS)}
TM = {"p_learn": {"fullscan": {"ip_shuffle": {"p": 1.0}, "mav_port_hop": {"p": 11 / 12}, "web_port_hop": {"p": 1.0}},
                  "topports": {"ip_shuffle": {"p": 0.29}, "mav_port_hop": {"p": 0.0}, "web_port_hop": {"p": 0.0}}}}


def surf_env(path, prof, **timing):
    env = make_env(path)
    env.timing = {**timing_for(env), **timing}
    env.surface = asf.load(prof) if isinstance(prof, str) else prof
    env.profile, env.retries, env.breach_rule = "A2", 2, "last_step"
    return env


def test_registered_profile_is_none_and_default_env_has_no_surface():
    assert asf.load("") is None and asf.load("registered") is None
    assert make_env(SC2).surface is None


def test_every_profile_value_has_a_source():
    for name, prof in asf.PROFILES.items():
        keys = set(prof) - {"source"}
        assert keys <= set(prof["source"]), (name, keys - set(prof["source"]))


def test_port_overlap_of_the_wiki_scan_and_the_hop_range():
    assert asf.port_overlap([1, 16001]) == 0.0              # DVD wiki 1-16000 never reaches the 20000-59999 hops
    assert asf.port_overlap([1, 65536]) == 1.0
    assert asf.port_overlap([1, 40000]) == pytest.approx(0.5)


def test_p_learn_by_profile():
    act = asf.p_learn(asf.PROFILES["outsider_active"], TM, "scan_ports")
    assert act["mav_port_hop"] == pytest.approx(11 / 12)      # testbed attacker: full scan from the start
    wiki = asf.p_learn(asf.PROFILES["outsider_wiki_range"], TM, "scan_ports")
    assert wiki["mav_port_hop"] == 0.0 and wiki["ip_shuffle"] == 1.0
    re = asf.p_learn(asf.PROFILES["outsider_wiki_range"], TM, "rescan_ports")
    assert re["mav_port_hop"] == pytest.approx(11 / 12)
    assert set(asf.p_learn(asf.PROFILES["member_passive"], TM).values()) == {1.0}


def test_no_recon_run_uses_default_endpoints_that_a_hop_has_moved():
    path = ["mavlink_fingerprint", "mode_inject"]             # START -> mavlink_fingerprint: no recon in the run
    env = make_env(path)
    env.timing, env.profile, env.breach_rule = timing_for(env), "A1", "last_step"
    env.timing["recon"] = {}
    assert breach(env, on("mav_port_hop")) == 1.0            # registered: no recon -> never stale
    env.surface = asf.load("outsider_active")
    assert breach(env, on("mav_port_hop")) == 0.0            # profile: the default port 5760 was moved


def test_retry_needs_the_rescan_to_find_the_moved_port():
    env = surf_env(SC2, "outsider_active")
    env.timing["p_learn_used"] = {m: 0.0 for m in mm.MECHS}  # first recon (1-16000) misses the hopped port
    env.timing["p_learn_retry"] = {m: 0.0 for m in mm.MECHS}
    assert breach(env, on("mav_port_hop")) == 0.0            # re-scan cannot find it either
    env.timing["p_learn_retry"] = {m: 1.0 for m in mm.MECHS}
    assert breach(env, on("mav_port_hop")) == 1.0            # full re-scan finds it; a = 1: retry wins the race
    env.surface = None                                       # registered A2: retry rescues whatever P(learn)
    env.timing["p_learn_retry"] = {m: 0.0 for m in mm.MECHS}
    assert breach(env, on("mav_port_hop")) == 1.0


def test_observe_delay_drawn_from_samples():
    env = surf_env(SC2, "member_passive", observe_delay_samples=[1.2] * 5, observe_delay_s=1.2)
    env.reset(env.all_runs[0])
    assert env._D() == 1.2
    # D = 1.2 s < 3 s overlap: a hop never stops the observer
    assert breach(env, on("mav_port_hop")) == 1.0


def test_passive_recon_is_invisible_to_the_cti():
    env = surf_env(SC2, "member_passive", observe_delay_samples=[1.0], observe_delay_s=1.0)
    o = env.reset(env.all_runs[0])
    seen = []
    while True:
        seen.append((env._lab[env.t], o[:len(env.pt)].copy()))
        o, *_, done, _ = env.step(np.zeros(len(mm.MECHS), dtype=int))
        if done:
            break
    rec = [x for lab, x in seen if lab == "recon_scan"]
    ben = [x for lab, x in seen if lab == "benign"]
    assert rec and np.allclose(rec[0], ben[0])               # recon window looks benign
    att = [x for lab, x in seen if lab == "mavlink_fingerprint"]
    assert not np.allclose(att[0], ben[0])                   # active steps are still seen


def test_validate_refuses_contradictions():
    x = SimpleNamespace(timing_model="tm.json", endpoint_ambiguity="amb.json", observe_delay=None,
                        recon_capability="topports")
    with pytest.raises(SystemExit):
        asf.validate(asf.PROFILES["outsider_active"], x)     # fingerprinting has no port-number ambiguity
    x.endpoint_ambiguity, x.timing_model = "", ""
    with pytest.raises(SystemExit):
        asf.validate(asf.PROFILES["outsider_active"], x)     # needs the timing model
    bad = dict(asf.PROFILES["member_passive"], standing="outsider")
    x.timing_model = "tm.json"
    with pytest.raises(SystemExit):
        asf.validate(bad, x)


def test_profile_file_overrides_with_base(tmp_path):
    f = tmp_path / "p.json"
    f.write_text('{"base": "outsider_active", "scan_ports": [1, 65536], "source": {"scan_ports": "measured: x"}}')
    p = asf.load(str(f))
    assert p["scan_ports"] == [1, 65536] and p["source"]["scan_ports"] == "measured: x" and p["recon"] == "active"


def test_profile_capability_selects_the_effect_rows():
    from tifs import attack_surface as asf
    assert asf.capability(asf.load("outsider_active")) == "fullscan"
    assert asf.capability(asf.load("outsider_wiki_range")) == "topports"
    assert asf.capability(asf.load("member_passive")) == "passive"


def test_member_active_reads_its_own_wifi_timing():
    p = asf.load("member_active")
    assert p["standing"] == "member" and asf.capability(p) == "fullscan"
    tm = {"p_learn": {"fullscan": {"mav_port_hop": {"p": 0.9}}, "fullscan_wifi": {"mav_port_hop": {"p": 0.4}}}}
    assert asf.p_learn(p, tm)["mav_port_hop"] == 0.4
    assert asf.p_learn(asf.load("outsider_active"), tm)["mav_port_hop"] == 0.9
    with pytest.raises(SystemExit):                          # no Wi-Fi measurement yet: refuse, never fall back
        asf.p_learn(p, {"p_learn": {"fullscan": {"mav_port_hop": {"p": 0.9}}}})
