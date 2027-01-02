import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import campaign_stage as C  # noqa: E402
import closed_loop_stage as L  # noqa: E402
import mission_track as M  # noqa: E402


def test_onset_is_the_block_s():
    v = [L.onset(b) for b in range(60)]
    assert v == [L.onset(b) for b in range(60)] and 20 <= min(v) and max(v) <= 60 and len(set(v)) > 50


def test_command_names_arm_block_and_scenario(monkeypatch):
    for k in ("ARMS", "SEED", "command", "environment"):   # setup() changes campaign_b; put it back after the test
        monkeypatch.setattr(C.B, k, getattr(C.B, k))
    C.setup("main", ["x", "main"])
    c = C.command("ppo_cti", 7, 0, "/o", {})
    assert c[c.index("--arm") + 1] == "ppo_cti" and c[c.index("--block") + 1] == "7" and c[c.index("--seed") + 1] == "6007"
    assert c[c.index("--scenario") + 1] == "SC2_mode_hijack"
    assert sorted(C.B.arm_order(3)) == sorted(C.ARMS["main"])


def test_route_stops_with_the_mode_the_waypoints_or_the_vehicle_change():
    n = 60
    rows = dict(mode=[3] * n, armed=[True] * n, wp=[s // 2 for s in range(n)])
    assert sum(M.route_seconds(rows)) == n
    assert sum(M.route_seconds(rows, changed_s=20)) == 20
    assert sum(M.route_seconds({**rows, "mode": [3] * 30 + [5] * 30})) == 30
    held = M.route_seconds({**rows, "wp": [min(s // 2, 10) for s in range(n)]})
    assert sum(held) == 30                            # the last change (second 20) leaves the 10 s view at second 30


def test_per_second_drops_old_values():
    r = M.per_second({"mode": [(100.2, 3), (101.1, 3), (109.0, 5)]}, 100.0, 11)["mode"]
    assert r[:4] == [3, 3, 3, 3] and r[5] is None and r[9] == 5


def test_verdict_finds_a_known_difference_and_holm_is_monotone():
    import numpy as np
    import stage_verdict as V
    rng, goal = np.random.default_rng(0), [b % 6 for b in range(60)]
    m, ci, p = V.paired(rng.normal(.1, .15, 60), goal)
    assert ci[0] > 0 and p < .01 and abs(m - .1) < .06
    hits = sum(V.paired(rng.normal(0, .15, 60), goal, n=1000, seed=i)[2] < .05 for i in range(200))
    assert hits <= 24                                # about 5 % (up to 12 % by chance and by the small strata)
    assert V.holm([.01, .04, .03]) == [.03, .06, .06]


def test_verdict_reads_runs(tmp_path):
    import json
    import stage_verdict as V
    for b in range(12):
        for k, a in enumerate(V.ARMS):
            t = 50.0 + 60 * (a == "ppo_cti") + b
            d = tmp_path / "runs" / f"r{b}_{a}"
            d.mkdir(parents=True)
            d.joinpath("meta.json").write_text(json.dumps(dict(
                valid_run=not (b == 11 and k == 0), block=b, arm=a, scenario=f"SC{b % 6}", window_s=300, t_attack_start=1000.0,
                path=["recon_scan", "mode_inject"], attacker={"t_start": 1000.0}, moves=[{"mech": "ip_shuffle"}],
                steps=[dict(i=0, technique="recon_scan", achieved=True, t_start=1000.0, t_end=1010.0),
                       dict(i=1, technique="mode_inject", achieved=True, t_start=1020.0, t_end=1000 + t)])))
    r = V.main(tmp_path, 12)
    assert r["blocks"] == 11 and r["left_out"] == [11] and all(x["confirmed"] for x in r["J"].values())
    assert abs(r["means"]["constant"]["R"] - np_mean([(50 + b) / 300 for b in range(11)])) < 1e-9


def np_mean(x):
    return sum(x) / len(x)


def test_pauses_are_left_out_of_the_attack_time():
    from tifs.metrics.progress import attack_clock
    pauses = [[1050.0, 10.0], [1100.0, 30.0]]                # stopped over 40-50 s and 80-100 s
    k = M.attack_seconds(pauses, 1000.0, 90)
    assert len(k) == 90 and k[39] == 39 and k[40] == 50 and k[70] == 100
    assert all(abs(attack_clock(1000 + w + .5, pauses) - 1000 - i - .5) < 1e-6 for i, w in enumerate(k))


def test_seconds_after_the_recording_keep_the_last_state(tmp_path, monkeypatch):
    import json
    meta = dict(run_id="r", arm="none", block=0, scenario="SC4", window_s=100, t_attack_start=1000.0, path=["recon_scan"],
                attacker={"t_start": 1000.0, "pauses": [[1050.0, 10.0]]},
                steps=[dict(i=0, technique="recon_scan", achieved=True, t_start=1000.0, t_end=1010.0)])
    tmp_path.joinpath("meta.json").write_text(json.dumps(meta))

    def tel(gap):                                            # recorded to wall second 100 = attack second 90
        t = [1000.5 + s for s in range(100) if s not in gap]
        v = {k: [(x, f(x)) for x in t] for k, f in dict(mode=lambda x: 3, armed=lambda x: True, wp=lambda x: int(x - 1000) // 2).items()}
        return lambda *_: v
    monkeypatch.setattr(M, "telemetry", tel(()))
    r = M.track(tmp_path)
    assert r["R_route"] == 1.0 and 9 <= r["after_recording_s"] <= 11 and r["telemetry_gap_s"] == 0
    monkeypatch.setattr(M, "telemetry", tel(range(20, 35)))
    r = M.track(tmp_path)
    assert .8 < r["R_route"] < .9 and r["telemetry_gap_s"] >= 11
