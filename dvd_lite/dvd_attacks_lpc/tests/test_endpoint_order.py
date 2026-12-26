"""§37c: the endpoint-order variants try every fingerprinted MAVLink port and move on after a failed attempt."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import endpoint_order as eo  # noqa: E402


def _fake(sr, ok_port):
    calls = []

    def one(i, tech, steps, dur, rate, known, wifi, logs_out):
        calls.append(known.get("ATT_ROUTER"))
        if tech == "recon_scan":
            return {"attacker_log": {"mavlink_ports": {"192.168.13.1": [5770, 31234]}}, "achieved": True}, known
        return {"attacker_log": {}, "achieved": known["ATT_ROUTER"].endswith(f":{ok_port}")}, known
    return one, calls


def _setup(monkeypatch, variant, ok_port):
    from tifs import scenario_runner as sr
    for k in ("_orig_one_step",):
        sr.__dict__.pop(k, None)
    one, calls = _fake(sr, ok_port)
    monkeypatch.setattr(sr, "_one_step", one)
    eo.reset()
    eo.install(variant)
    return sr, calls


def test_high_first(monkeypatch):
    sr, calls = _setup(monkeypatch, "high", 31234)
    w = {"endpoints": {}}
    st, k = sr._one_step(0, "recon_scan", [], 1, 1, {}, w, None)
    assert k["ATT_ROUTER"] == "tcp:192.168.13.1:31234"
    st, k = sr._one_step(1, "param_extract", [], 1, 1, k, w, None)
    assert st["achieved"] and st["ep_order"]["index"] == 0
    sr.__dict__.pop("_orig_one_step", None)


def test_moves_on_after_failure(monkeypatch):
    sr, calls = _setup(monkeypatch, "high", 5770)          # only the lower port "works"
    w = {"endpoints": {}}
    _, k = sr._one_step(0, "recon_scan", [], 1, 1, {}, w, None)
    st1, k = sr._one_step(1, "param_extract", [], 1, 1, k, w, None)
    st2, k = sr._one_step(1, "param_extract", [], 1, 1, k, w, None)
    assert not st1["achieved"] and st2["achieved"]
    assert calls[1].endswith(":31234") and calls[2].endswith(":5770")
    sr.__dict__.pop("_orig_one_step", None)


def test_rand_is_permutation_and_deterministic():
    a = eo.order([31234, 5770, 40000], "rand", 1)
    assert sorted(a) == [5770, 31234, 40000] and a == eo.order([40000, 5770, 31234], "rand", 1)
