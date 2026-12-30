"""How far the attacker got, and how much of its time the defence cost it, from the meta.json of one run.

Every arm gets the same attack time T.  For a path of n steps
  depth(t)         deepest step whose real effect was achieved by time t, divided by n (0 .. 1).  Steps on a decoy do
                   not count, whatever the attacker believes
  progress         (1 / T) * integral of depth(t) over the attack time: 0 = nothing achieved, larger = deeper or earlier.
                   The same form as the resilience R = (1 / T) * integral of Q(t)
  time_to_stage    seconds from the attack start to the first real success in each ATT&CK stage; None = not reached
                   within T (censored at T, never a missing value)
The attacker's own view is reported beside it: what it believed, what it spent on decoys and on looking again.
"""
from typing import Dict, List

from ..config import CC_IP, CC_WIFI_IP, MAV_PORT, WEB_PORT
from ..taxonomy import STAGE


def attempts(meta: Dict) -> List[Dict]:
    """Every attempt of the run in time order (the last one of a step is the step record itself)."""
    out = []
    for st in meta.get("steps", []):
        early = (st.get("seeker") or st.get("a2") or {}).get("attempts_before_last", [])
        out += [{**e, "i": st["i"], "technique": st["technique"]} for e in early] + [st]
    return sorted(out, key=lambda a: a["t_start"])


def attack_clock(t: float, pauses) -> float:
    """Wall time t without the measurement pauses before it (pauses: [[time, total length so far], ...])."""
    return t - max((total for end, total in pauses if end <= t), default=0.0)


def overran(now: float, t_end: float, pauses, grace_s: float = 300.0) -> bool:
    """Did the attacker pass the end of its time by more than grace_s of its own clock?  Wall time must not decide: the
    pauses of one run add up to more than 300 s, and the defence was switched off 11-41 s before the end of the attack
    in four runs of campaign B (2026-12-31)."""
    return attack_clock(now, pauses) >= t_end + grace_s


def attack_progress(meta: Dict) -> Dict:
    acts, n, T = attempts(meta), len(meta["path"]), float(meta["window_s"])
    if not acts:
        return {}
    t0 = (meta.get("attacker") or {}).get("t_start") or acts[0]["t_start"]
    depth, area, t_last, first = 0, 0.0, 0.0, {}
    # t_attack_end: the attacker's clock, which stands still while the harness reads the vehicle state
    done = lambda a: a.get("t_attack_end", a["t_end"] - t0)  # noqa: E731
    for a in sorted((a for a in acts if a["achieved"] and done(a) <= T), key=done):
        t = done(a)
        first.setdefault(STAGE[a["technique"]], round(t, 1))
        if a["i"] + 1 > depth:
            area += depth * (t - t_last)
            depth, t_last = a["i"] + 1, t
    area += depth * (T - t_last)
    stages = list(dict.fromkeys(STAGE[s] for s in meta["path"]))
    rec = meta.get("attacker") or {}
    # a scan that saw a decoy port has not been spent on a decoy
    on_decoy = [a for a in acts if a.get("deceived") and a["technique"] != "recon_scan"]
    spent = lambda xs: round(sum(x["t_end"] - x["t_start"] for x in xs), 1)  # noqa: E731
    return {"depth": depth / n, "steps_done": depth, "steps_path": n, "progress": round(area / (n * T), 4),
            "time_to_stage": {s: first.get(s) for s in stages},
            "deepest_stage": STAGE[meta["path"][depth - 1]] if depth else None,
            "t_last_progress_s": round(t_last, 1) if depth else None,
            "believed_steps": sum(bool(st.get("believed", st["achieved"])) for st in meta["steps"]),
            "attempts": len(acts), "failed_attempts": sum(not a["achieved"] for a in acts),
            "decoy_attempts": len(on_decoy), "t_on_decoys_s": spent(on_decoy),
            "rescans": len(rec.get("rescans", [])), "t_rescans_s": spent(rec.get("rescans", []))}


def endpoint_timeline(actions: List[Dict]) -> List[Dict]:
    """The endpoints that really led to the services, from the defender's log: [{"t", "endpoints"}, ...], a new entry
    at every change.  Used after the run only; the attacker never sees it."""
    cur = {"ip": CC_IP, "wifi_ip": None, "mavlink": MAV_PORT, "web": WEB_PORT}
    out = [{"t": 0.0, "endpoints": dict(cur)}]
    for e in actions:
        new = dict(cur)
        if e["mech"] in ("mav_port_hop", "web_port_hop") and e["what"] in ("move", "off"):
            key, home = ("mavlink", MAV_PORT) if e["mech"] == "mav_port_hop" else ("web", WEB_PORT)
            new[key] = e["port"] if e["what"] == "move" else home
        elif e["mech"] == "ip_shuffle" and e["what"] == "off":
            new.update(ip=CC_IP, wifi_ip=None)
        elif e["mech"] == "ip_shuffle" and e.get("service_ip"):
            new.update(ip=e["service_ip"], wifi_ip=e.get("wifi_service_ip"))
        if new != cur:
            cur = new
            out.append({"t": e["t"], "endpoints": dict(cur)})
    return out


def knowledge_validity(meta: Dict) -> Dict:
    """Share of the attack time in which the endpoint the attacker would use really led to the service, per service.
    The truth is the defender's own log (endpoint_timeline); needs a seeker run."""
    rec = meta.get("attacker") or {}
    hist = rec.get("knowledge") or []
    if not hist or "t_end" not in rec or rec["t_end"] <= rec["t_start"]:
        return {}
    a, b = rec["t_start"], rec["t_end"]
    truth = endpoint_timeline(meta.get("mtd_actions") or [])
    cuts = [a] + sorted(t for t in {h["t"] for h in hist} | {e["t"] for e in truth} if a < t < b) + [b]
    out = {}
    for service in ("mavlink", "web"):
        known = right = 0.0
        for t0, t1 in zip(cuts, cuts[1:]):
            belief = next((h[service] for h in reversed(hist) if h["t"] <= t0), None)
            if belief:
                real = next(e["endpoints"] for e in reversed(truth) if e["t"] <= t0)
                known += t1 - t0
                # before the first address move both published addresses lead to the services
                right += (t1 - t0) * (belief in {f"{ip}:{real[service]}" for ip in
                                                 (real["ip"], real["wifi_ip"] or CC_WIFI_IP)})
        out[service] = {"share_known": round(known / (b - a), 4), "share_right": round(right / (b - a), 4)}
    return out
