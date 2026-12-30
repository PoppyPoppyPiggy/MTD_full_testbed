"""tifs/attacker/seeker.py against a small model of the network: hosts, ports, moves and decoys, no packets."""
import random
from pathlib import Path

import pytest

from tifs.attacker import seeker as sk
from tifs.config import CC_IP, MAV_PORT, WEB_PORT

ROOT = Path(__file__).resolve().parents[1]
COST = {"recon_scan": 40, "ports": 20, "address": 5, "probe": 2}


class World:
    """the companion computer at (ip, port), decoys, and moves at given times"""

    def __init__(self, moves=(), decoys=(), flagged=()):
        self.t, self.moves, self.decoys, self.flagged = 1000.0, sorted(moves), list(decoys), set(flagged)
        self.used, self.real = [], (CC_IP, MAV_PORT)

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def now(self):
        for t, ep in self.moves:
            if self.t - 1000.0 >= t:
                self.real = ep
        return self.real

    def seen(self, ports_of=None):
        ip, port = self.now()
        ports = [WEB_PORT, port] + self.decoys
        probes = {f"{ip}:{port}": {"mavlink": True, "verdict": "real"}}
        probes |= {f"{ip}:{d}": {"mavlink": True, "verdict": "decoy" if d in self.flagged else "real"}
                   for d in self.decoys}
        return {"open_ports": {ip: ports}, "http_ports": {ip: [WEB_PORT]}, "probes": probes}

    def run_attack(self, tech, dur, rate, extra_env=""):
        env = dict(x.split("=", 1) for x in extra_env.split() if "=" in x)
        self.t += COST[env["ATT_RESCAN"]]
        s, (ip, port), mode = self.seen(), self.now(), env["ATT_RESCAN"]
        if mode == "ports" and ip not in env["ATT_RESCAN_HOSTS"].split(","):
            s = {}
        if mode == "address" and str(port) not in env["ATT_RESCAN_PORTS"].split(","):
            s["probes"] = {}
        if mode == "probe":
            s["probes"] = {e: p for e, p in s["probes"].items() if e in env["ATT_RESCAN_ENDPOINTS"].split(",")}
        return type("R", (), {"stdout": s})

    def one_step(self, i, tech, steps, dur, rate, known, wifi, logs, recon_env=None):
        t0 = self.t
        ip, port = self.now()
        if tech == "recon_scan":
            self.t += COST[tech]
            st = {"status": "ok", "achieved": True, "deceived": False, "attacker_log": self.seen()}
        else:
            ep = known["ATT_ROUTER"][4:]
            self.used.append(ep)
            self.t += 10
            real, decoy = ep == f"{ip}:{port}", int(ep.split(":")[1]) in self.decoys
            st = {"status": "ok" if real or decoy else "tool_error", "achieved": real, "deceived": decoy,
                  "attacker_log": {} if real or decoy else {"error": "connection refused"}}
        return {"i": i, "technique": tech, "t_start": t0, "t_end": self.t, **st}, None


def play(monkeypatch, world, level, budget=600, path=("recon_scan", "mavlink_fingerprint", "mode_inject")):
    monkeypatch.setattr(sk, "time", world)
    monkeypatch.setattr(sk, "run_attack", world.run_attack)
    monkeypatch.setattr(sk, "parse_events", lambda out: out)
    monkeypatch.setattr(sk.sr, "_one_step", world.one_step)
    monkeypatch.setattr(sk.sr, "_looks_moved", lambda st: st["status"] == "tool_error")
    monkeypatch.setattr(sk, "achieved", lambda tech, log: True)
    steps = []
    rec = sk.run_steps_seeker(list(path), random.Random(1), steps, budget_s=budget, level=level)
    return steps, rec


def test_nothing_moves(monkeypatch):
    steps, rec = play(monkeypatch, World(), 3)
    assert rec["ended"] == "path_done" and all(s["achieved"] for s in steps)


def test_moved_port_is_found_again(monkeypatch):
    w = World(moves=[(60, (CC_IP, 31000))])
    steps, rec = play(monkeypatch, w, 3)
    assert rec["ended"] == "path_done" and steps[-1]["achieved"] and w.used[-1] == f"{CC_IP}:31000"
    assert "ports" in [r["mode"] for r in rec["rescans"]]
    assert "full" not in [r["mode"] for r in rec["rescans"]]           # L2 and up look only for what changed


def test_moved_address_is_found_again(monkeypatch):
    w = World(moves=[(60, ("10.13.0.150" if CC_IP.startswith("10.13.0") else CC_IP.rsplit(".", 1)[0] + ".150", MAV_PORT))])
    steps, rec = play(monkeypatch, w, 3)
    assert steps[-1]["achieved"] and rec["ended"] == "path_done"
    assert "address" in [r["mode"] for r in rec["rescans"]]


def test_level1_repeats_the_whole_reconnaissance(monkeypatch):
    w = World(moves=[(60, (CC_IP, 31000))])
    _, rec = play(monkeypatch, w, 1)
    assert {r["mode"] for r in rec["rescans"]} == {"probe", "full"} and rec["ended"] == "path_done"


def test_level0_never_looks_again(monkeypatch):
    w = World(moves=[(0, (CC_IP, 31000))])
    steps, rec = play(monkeypatch, w, 0)
    assert rec["ended"] == "time_up" and not rec["rescans"]
    assert set(w.used) == {f"{CC_IP}:{MAV_PORT}"} and len(w.used) > 10          # keeps knocking, no retry limit


def test_flagged_decoys_are_skipped_from_level3(monkeypatch):
    decoys = [40001, 40002, 40003, 40004]
    for level, may_use in ((3, False), (1, True)):
        used = set()
        for _ in range(3):
            w = World(moves=[(0, (CC_IP, 31000))], decoys=decoys, flagged=decoys)
            play(monkeypatch, w, level, budget=200)
            used |= {int(e.split(":")[1]) for e in w.used}
        assert bool(used & set(decoys)) == may_use


def test_time_budget_is_the_only_limit(monkeypatch):
    w = World(moves=[(0, (CC_IP, 31000))])
    _, rec = play(monkeypatch, w, 0, budget=300)
    assert 300 <= rec["t_end"] - rec["t_start"] <= 300 + 10 + sk.RECONNECT_S


@pytest.mark.parametrize("level", range(5))
def test_same_draws_whatever_the_moves(monkeypatch, level):
    """step length, rate and pause of a block are the same in every arm"""
    seen = []
    for moves in ((), [(60, (CC_IP, 31000))]):
        w, got = World(moves=moves), []
        step = w.one_step
        w.one_step = lambda i, tech, steps, dur, rate, *a, **k: (got.append((tech, dur, rate)), step(
            i, tech, steps, dur, rate, *a, **k))[1]
        play(monkeypatch, w, level)
        seen.append({t: (d, r) for t, d, r in got if t != "recon_scan"})
    shared = set(seen[0]) & set(seen[1])
    assert shared and all(seen[0][t] == seen[1][t] for t in shared)


def test_choice_among_decoys_differs_between_blocks():
    first = set()
    for seed in range(30):
        s = sk.Seeker(random.Random(seed), None, 100, 4)
        s.k.endpoints["mavlink"] = {f"{CC_IP}:{p}": "untried" for p in (31000, 40001, 40002, 40003)}
        first.add(s.k.current("mavlink"))
    assert len(first) == 4


def test_published_port_first_until_it_fails():
    s = sk.Seeker(random.Random(1), None, 100, 4)
    s.k.endpoints["mavlink"] = {f"{CC_IP}:{p}": "untried" for p in (MAV_PORT, 40001, 40002)}
    assert s.k.current("mavlink") == f"{CC_IP}:{MAV_PORT}"
    s.k.set("mavlink", f"{CC_IP}:{MAV_PORT}", "no_effect")
    s.k.forget_failures()
    assert "mavlink" not in s.k.published


def test_address_and_port_moved_together(monkeypatch):
    w = World(moves=[(60, (CC_IP.rsplit(".", 1)[0] + ".150", 31000))])
    steps, rec = play(monkeypatch, w, 3)
    assert steps[-1]["achieved"] and [r["mode"] for r in rec["rescans"]] == ["probe", "ports", "address", "ports"]


def test_reading_the_vehicle_does_not_cost_the_attacker(monkeypatch):
    """the harness spends 3 s before and 2 s after every attempt"""
    w = World(moves=[(0, (CC_IP, 31000))])
    inner = w.one_step

    def slow(*a, **k):
        w.t += 3
        st = inner(*a, **k)
        w.t += 2
        return st
    w.one_step = slow
    steps, rec = play(monkeypatch, w, 0, budget=300)
    n = len(w.used) + 1
    assert rec["harness_s"] == 5 * n
    assert 300 <= rec["t_end"] - rec["t_start"] - rec["harness_s"] <= 300 + 10 + sk.RECONNECT_S
    assert steps[0]["t_attack_end"] == COST["recon_scan"]


def test_vehicle_change_while_talking_to_a_decoy_is_not_a_success(monkeypatch):
    w = World(decoys=[40001])
    inner = w.one_step

    def landed(i, tech, *a, **k):
        st, x = inner(i, tech, *a, **k)
        return st | ({"achieved": True, "deceived": True} if tech == "mode_inject" else {}), x
    w.one_step = landed
    steps, rec = play(monkeypatch, w, 3, budget=200)
    assert rec["ended"] == "time_up" and not steps[-1]["achieved"]


@pytest.mark.parametrize("stack", [0, 3])
def test_wired_reconnaissance_scans_its_own_segment(stack):
    """Dec 31, PC: on stacks 1-4 the scan went to 10.13.0.0/24, the tool's default, and never found a moved address
    (19 failed scans in 300 s).  The cloud stacks set the segment in the container and hid it."""
    import os
    import subprocess
    import sys
    code = ("import random; from tifs.attacker import seeker as sk; got = {}\n"
            "def step(i, tech, steps, dur, rate, known, wifi, logs, recon_env=None):\n"
            "    got.update(x.split('=', 1) for x in recon_env.split() if '=' in x)\n"
            "    return {'i': 0, 'technique': tech, 't_start': 0, 't_end': 1, 'status': 'ok', 'achieved': False,\n"
            "            'deceived': False, 'attacker_log': {}}, None\n"
            "sk.sr._one_step = step\n"
            "sk.Seeker(random.Random(1), None, 10, 4).attempt(0, 'recon_scan', [], 5, 1, None)\n"
            "print(got['ATT_RECON_NET'], got['ATT_RECON_HOSTS'], got['ATT_SCAN_CC'])")
    out = subprocess.run([sys.executable, "-c", code], env={**os.environ, "TIFS_STACK": str(stack)}, cwd=ROOT,
                         capture_output=True, text=True)
    n = 13 + stack
    assert out.stdout.split() == [f"10.{n}.0.0/24", f"10.{n}.0.2-5", f"10.{n}.0.3"], out.stderr
