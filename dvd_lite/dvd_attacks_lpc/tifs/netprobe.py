"""
Host side of the active C2 latency probe (cti/net_probe.py runs inside the GCS container) and the per-run
network summary net_metrics.json.

Probe traffic uses fixed local ports (PROBE_PORTS); tifs/features.py and tifs/metrics/network.py drop every packet
to or from them, so the defender's features and the passive link metrics are the same with or without the probe.

Summary per phase (pre = before the first attack step, attack = first step start .. last step end, post = after;
closed-loop runs add mtd = seconds in which at least one MTD mechanism was applied):
  RTT p50 / p95 / p99 / max (ms) and sample count, per path (wired, wifi) and probe kind (timesync, command_ack)
  jitter of the RTT series, RFC 3550 estimator J += (|D| - J) / 16 on successive RTT differences (ms)
  probe loss = unanswered probes / probes sent (%)
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

from .config import CODE, GCS
from .run_record import attack_end, attack_start

PROBE_PORTS = {47101, 47102}
PROBE_SYS = 245
PROBE_SCRIPT = CODE / "cti" / "net_probe.py"
QUANT = (50, 95, 99)


def start(rdir: Path, cmd_every: float = 30.0) -> Optional[subprocess.Popen]:
    """start the probe in the GCS container; its JSON lines go to rdir/probe.jsonl"""
    subprocess.run(["docker", "cp", str(PROBE_SCRIPT), f"{GCS}:/tmp/net_probe.py"], capture_output=True, timeout=30)
    subprocess.run(["docker", "exec", GCS, "pkill", "-f", "net_probe.py"], capture_output=True, timeout=30)
    out = open(rdir / "probe.jsonl", "w")
    return subprocess.Popen(["docker", "exec", GCS, "python3", "-u", "/tmp/net_probe.py", "--cmd-every", str(cmd_every)],
                            stdout=out, stderr=subprocess.DEVNULL)


def stop(p: Optional[subprocess.Popen]) -> None:
    if p is None:
        return
    subprocess.run(["docker", "exec", GCS, "pkill", "-INT", "-f", "net_probe.py"], capture_output=True, timeout=30)
    try:
        p.wait(timeout=15)
    except subprocess.TimeoutExpired:
        p.kill()


def read(path: Path) -> List[Dict]:
    out = []
    if not Path(path).exists():
        return out
    for ln in Path(path).read_text().splitlines():
        try:
            out.append(json.loads(ln))
        except Exception:  # noqa: BLE001
            pass
    return out


def rfc3550_jitter(rtt_ms: np.ndarray) -> float:
    j = 0.0
    for d in np.diff(rtt_ms):
        j += (abs(d) - j) / 16.0
    return float(j)


def quantiles(x, prefix) -> Dict:
    x = np.asarray([v for v in x if v is not None], float)
    r = {f"{prefix}_n": int(x.size)}
    for q in QUANT:
        r[f"{prefix}_p{q}"] = round(float(np.percentile(x, q)), 3) if x.size else None
    r[f"{prefix}_max"] = round(float(x.max()), 3) if x.size else None
    return r


def phase_windows(meta: Dict) -> Dict[str, list]:
    """phase -> list of (t_a, t_b) intervals"""
    t0, t1 = meta.get("t_capture_start"), meta.get("t_capture_end")
    ta, tb = attack_start(meta), attack_end(meta)
    ph = {"all": [(t0, t1)]}
    if ta and tb:
        ph.update(pre=[(t0, ta)], attack=[(ta, tb)], post=[(tb, t1)])
    on = [e["t_rel"] for e in meta.get("mtd_log") or [] if any(
        (v if isinstance(v, (int, float)) else 1) for v in (e.get("applied") or {}).values())]
    if on:
        ph["mtd"] = [(t0 + t - 1, t0 + t) for t in on]
    return ph


def probe_summary(recs: List[Dict], meta: Dict) -> Dict:
    out = {}
    for ph, iv in phase_windows(meta).items():
        inside = [r for r in recs if "t_send" in r and any(a <= r["t_send"] < b for a, b in iv)]
        for path in ("wired", "wifi"):
            for kind in ("timesync", "command_ack"):
                rr = sorted([r for r in inside if r["path"] == path and r["kind"] == kind], key=lambda r: r["t_send"])
                if not rr:
                    continue
                ok = np.array([r["rtt_ms"] for r in rr if r["rtt_ms"] is not None], float)
                key = f"{path}_{kind}"
                d = quantiles(ok, "rtt_ms")
                d["sent"] = len(rr)
                d["loss_pct"] = round(100.0 * (len(rr) - ok.size) / len(rr), 2)
                if kind == "timesync":
                    d["jitter_rfc3550_ms"] = round(rfc3550_jitter(ok), 3) if ok.size > 1 else None
                out.setdefault(ph, {})[key] = d
    out["events"] = [r for r in recs if r.get("kind") in ("connect_error", "connection_lost")][:20]
    return out


def _raised(before: Dict, now: Dict) -> bool:
    """did this MTD step switch on a mechanism or raise its level?"""
    old, new = before.get("applied") or {}, now.get("applied") or {}
    return any(lv > old.get(m, 0.0) for m, lv in new.items())


def defence_loop_latency(meta: Dict) -> Optional[Dict]:
    """closed-loop runs: time from the first CTI decision that names an attack technique (after the attack
    started) to the end of the first MTD step from then on that switched a mechanism on or raised its level, and the
    per-decision processing time.  A mechanism that was already on did not react to the detection, so it does not
    count (None when nothing changed)."""
    log = meta.get("mtd_log") or []
    if not log:
        return None
    t0 = meta["t_capture_start"]
    ta = (attack_start(meta) or t0) - t0
    det = next((e for e in log if e["t_rel"] >= ta and (e.get("cti") or {}).get("technique", "benign") != "benign"), None)
    act = next((e for before, e in zip([{}, *log], log) if det and e["t_rel"] >= det["t_rel"] and _raised(before, e)), None)
    proc = [e.get("infer_ms", 0) + e.get("mtd_step_ms", 0) for e in log]
    return {"attack_to_detection_s": None if det is None else round(det["t_rel"] - ta, 2),
            "detection_to_mtd_s": None if act is None else round(act["t_rel"] - det["t_rel"] + act.get("mtd_step_ms", 0) / 1000, 3),
            **quantiles(proc, "decision_ms")}


def write_run_metrics(rdir: Path, meta: Dict, passive: Optional[List[Dict]] = None, probe_cfg: Optional[Dict] = None):
    """net_metrics.json in the run folder (merged with what is already there)"""
    f = Path(rdir) / "net_metrics.json"
    cur = json.loads(f.read_text()) if f.exists() else {}
    cur["run_id"] = meta.get("run_id")
    if probe_cfg is not None:
        cur["probe"] = probe_cfg
    recs = read(Path(rdir) / "probe.jsonl")
    if recs:
        cur["active"] = probe_summary(recs, meta)
    if passive is not None:
        cur["passive"] = {r["phase"]: {k: v for k, v in r.items() if k not in ("run_id", "phase")} for r in passive}
    dl = defence_loop_latency(meta)
    if dl:
        cur["defence_loop"] = dl
    f.write_text(json.dumps(cur, indent=1, default=str))
    return cur
