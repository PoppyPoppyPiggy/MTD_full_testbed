"""A2 attacker of the closed loop (tifs/scenario_runner.run_steps, EVAL_CRITERIA §12): retry / re-discover logic and
common random numbers, with the testbed calls replaced by a fake step."""
import random

import pytest

import tifs.scenario_runner as sr


def fake(outcomes):
    """outcomes: technique -> list of (achieved, status, attacker_log) per attempt, consumed in order."""
    calls = []

    def one(i, tech, steps, dur, rate, known, wifi, logs_out):
        res = outcomes[tech].pop(0) if outcomes.get(tech) else (True, "ok", {})
        calls.append((tech, round(dur, 6), round(rate, 6)))
        st = {"i": i, "technique": tech, "t_start": 0.0, "t_end": 0.0, "status": res[1], "achieved": res[0],
              "attacker_log": res[2], "attacker_endpoints": known}
        if tech == "recon_scan":
            known = dict(known, ATT_ROUTER=f"tcp:x:{len(calls)}")
        return st, known
    return one, calls


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(sr.time, "sleep", lambda s: None)


def run(monkeypatch, outcomes, profile, path=("recon_scan", "mavlink_fingerprint", "mode_inject"), seed=5):
    one, calls = fake(outcomes)
    monkeypatch.setattr(sr, "_one_step", one)
    out = []
    sr.run_steps(list(path), random.Random(seed), out, profile=profile, retries=2)
    return out, calls


def test_a1_one_attempt(monkeypatch):
    out, calls = run(monkeypatch, {"mode_inject": [(False, "tool_error", {"connected": False})]}, "A1")
    assert [c[0] for c in calls] == ["recon_scan", "mavlink_fingerprint", "mode_inject"]
    assert out[-1]["achieved"] is False and "a2" not in out[-1]


def test_a2_rediscovers_after_refused_then_succeeds(monkeypatch):
    out, calls = run(monkeypatch, {"mode_inject": [(False, "tool_error", {"connected": False,
                                                                          "error": "ConnectionRefusedError"}),
                                                   (True, "ok", {"connected": True})]}, "A2")
    assert [c[0] for c in calls] == ["recon_scan", "mavlink_fingerprint", "mode_inject", "recon_scan", "mode_inject"]
    assert out[-1]["achieved"] is True
    assert out[-1]["a2"]["decisions"][0]["reason"] == "retry:rediscover_moved_target"
    assert out[-1]["a2"]["n_attempts"] == 2
    assert len(out) == 3                                   # one record per technique: objective rule unchanged


def test_a2_plain_retry_when_reached_but_stopped(monkeypatch):
    out, calls = run(monkeypatch, {"mode_inject": [(False, "ok", {"connected": True, "injections": 12})] * 3}, "A2")
    assert [c[0] for c in calls][-3:] == ["mode_inject"] * 3
    assert [d["reason"] for d in out[-1]["a2"]["decisions"]] == ["retry:stopped"] * 2
    assert out[-1]["achieved"] is False and out[-1]["a2"]["n_attempts"] == 3


def test_a2_env_error_gives_up(monkeypatch):
    out, calls = run(monkeypatch, {"mode_inject": [(False, "env_error", {})]}, "A2")
    assert [c[0] for c in calls].count("mode_inject") == 1
    assert out[-1]["a2"]["decisions"][0]["reason"] == "give_up:env_error"


def test_crn_first_attempts_identical_across_profiles(monkeypatch):
    _, c1 = run(monkeypatch, {"mavlink_fingerprint": [(False, "tool_error", {"connected": False})]}, "A1", seed=9)
    _, c2 = run(monkeypatch, {"mavlink_fingerprint": [(False, "tool_error", {"connected": False})]}, "A2", seed=9)
    first = lambda cs: [c for k, c in enumerate(cs) if c[0] not in [x[0] for x in cs[:k]]]  # noqa: E731
    assert first(c1) == first(c2)                          # same draws per technique, retries draw nothing new
