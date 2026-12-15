#!/usr/bin/env python3
"""
Why does an attacker take one branch and not another?  A precondition / effect model of the DVD attacker,
used from THREE points of view that must not be confused:

  attacker   (B_att)  what the attacker believes it knows, updated only from what its own tools returned
                      (open ports, a heartbeat, a parameter dump ...).  Under MTD/deception this can be WRONG:
                      a decoy answers with fake parameters, a rotated endpoint makes the known port stale.
  defender   (B_def)  what the defender can infer from its own sensors (CTI windows) plus what it knows
                      about its own system (is a mission loaded, did it rotate the endpoint, is a decoy up).
                      Goal, access level, stealth and brute-force success are latent -> posterior.
  omniscient (truth)  the run log: the attacker's real goal and beliefs, the real system state, whether an
                      action really changed the vehicle.  Used ONLY to score the other two.

Branch = f(goal, current knowledge, real outcomes), not a fixed transition probability:
  facts      endpoint (MAVLink router reachable at a port), web_port, web_creds, vehicle_state,
             params, params_batt, mission
  technique  preconditions (facts) -> effects (facts, conditional on the real outcome)
  goal       hijack | crash | deceive | deny | intel, each needs a terminal technique whose preconditions
             define the sub-goals; the attacker pursues the first missing fact with the techniques that
             achieve it (weights depend on stealth: a stealthy attacker learns the vehicle state from the
             web UI's live telemetry instead of opening a MAVLink session)
The same policy gives pi(technique | hypothesis, facts); the defender inverts it (Bayes over hypotheses),
so each forecast comes with a reason: which goal, which facts the attacker already holds (and from which
evidence), which fact it is still missing, and why the predicted technique closes that gap.
Grounding: technique preconditions follow the DVD wiki attack pages and ATT&CK tactic order; the web-UI
telemetry route is verified in the CC code (/ is login_required and renders the live telemetry page).
"""
from __future__ import annotations

import itertools
import random
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Optional, Tuple

FACT_ORDER = ["endpoint", "vehicle_state", "params", "params_batt", "mission"]
GOALS = {"hijack": 0.30, "crash": 0.20, "deceive": 0.15, "deny": 0.15, "intel": 0.20}
# goal -> options: (terminal technique, required facts, weight)
OPTIONS = {
    "hijack": [("waypoint_inject", ("endpoint", "mission"), 0.6), ("mode_inject", ("endpoint", "vehicle_state"), 0.4)],
    "crash": [("flight_termination", ("endpoint", "vehicle_state", "params"), 1.0)],
    "deceive": [("battery_spoof", ("endpoint", "params_batt"), 1.0)],
    "deny": [("link_flood", ("endpoint", "vehicle_state"), 1.0)],
    "intel": [(None, ("endpoint", "params", "mission"), 1.0)],
}
# fact -> achieving techniques: (technique, preconditions, weight_noisy, weight_stealthy)
ACHIEVERS = {
    "endpoint": [("recon_scan", (), 1.0, 1.0)],
    "web_port": [("recon_scan", (), 1.0, 1.0)],
    "vehicle_state": [("mavlink_fingerprint", ("endpoint",), 0.8, 0.2), ("cc_bruteforce", ("web_port",), 0.2, 0.8)],
    "params": [("param_extract", ("endpoint",), 1.0, 1.0)],
    "params_batt": [("param_extract", ("endpoint",), 1.0, 1.0)],
    "mission": [("mission_extract", ("endpoint",), 1.0, 1.0)],
}
PRE = {"recon_scan": (), "mavlink_fingerprint": ("endpoint",), "cc_bruteforce": ("web_port",),
       "param_extract": ("endpoint",), "mission_extract": ("endpoint",), "waypoint_inject": ("endpoint", "mission"),
       "mode_inject": ("endpoint",), "flight_termination": ("endpoint",), "battery_spoof": ("endpoint",),
       "link_flood": ("endpoint",)}


@dataclass(frozen=True)
class Hyp:
    goal: str
    option: int
    stealthy: bool
    insider: bool

    @property
    def terminal(self):
        return OPTIONS[self.goal][self.option][0]

    @property
    def needs(self):
        return OPTIONS[self.goal][self.option][1]


def hypotheses() -> List[Tuple[Hyp, float]]:
    out = []
    for g, pg in GOALS.items():
        for oi, (_, _, w) in enumerate(OPTIONS[g]):
            for st, ps in ((True, 0.4), (False, 0.6)):
                for ins, pi in ((True, 0.3), (False, 0.7)):
                    out.append((Hyp(g, oi, st, ins), pg * w * ps * pi))
    z = sum(p for _, p in out)
    return [(h, p / z) for h, p in out]


@dataclass
class Knowledge:
    facts: set = field(default_factory=set)
    blocked: set = field(default_factory=set)      # facts / techniques found infeasible (e.g. no mission, bf failed)
    tried: Dict[str, int] = field(default_factory=dict)

    def key(self):
        return (frozenset(self.facts), frozenset(self.blocked))


def policy(h: Hyp, k: Knowledge) -> Tuple[Dict[str, float], Dict]:
    """pi(next technique | hypothesis, knowledge) and the reason; {} = campaign ends."""
    opts = [(i, o) for i, o in enumerate(OPTIONS[h.goal]) if o[0] not in k.blocked
            and not (set(o[1]) & k.blocked)]
    # keep the planned option while feasible, else re-plan to another feasible option of the same goal
    cur = [x for x in opts if x[0] == h.option] or opts
    if not cur:
        return {}, {"why": "goal infeasible", "goal": h.goal}
    oi, (term, needs, _) = cur[0]
    missing = [f for f in FACT_ORDER if f in needs and f not in k.facts]
    if not missing:
        if term is None or k.tried.get(term, 0) >= 1:
            return {}, {"why": "goal reached", "goal": h.goal}
        return {term: 1.0}, {"why": "all preconditions held", "goal": h.goal, "terminal": term,
                             "enabling": [f for f in needs]}
    f = missing[0]
    dist = {}
    for tech, pre, wn, ws in ACHIEVERS[f]:
        if tech in k.blocked or k.tried.get(tech, 0) >= 2:
            continue
        w = ws if h.stealthy else wn
        if all(p in k.facts for p in pre):
            dist[tech] = dist.get(tech, 0) + w
        else:                                   # precondition of the achiever missing -> pursue it first
            for p in pre:
                for t2, pre2, wn2, ws2 in ACHIEVERS.get(p, []):
                    if all(q in k.facts for q in pre2) and t2 not in k.blocked:
                        dist[t2] = dist.get(t2, 0) + w * (ws2 if h.stealthy else wn2)
    if not dist:
        return {}, {"why": f"no way to obtain {f}", "goal": h.goal}
    z = sum(dist.values())
    return {t: w / z for t, w in dist.items()}, {"why": "pursue missing fact", "goal": h.goal, "terminal": term,
                                               "missing": f, "held": sorted(k.facts & set(needs))}


# ----------------------------------------------------------------------------- effects
def attacker_update(k: Knowledge, tech: str, outcome: Dict, real_ports=(22, 554, 3000)) -> Dict:
    """Attacker-side belief update from its OWN tool output (attack_lib 'end'/'connected' events)."""
    note = {}
    if outcome.get("connect_failed"):          # the attempt never reached the vehicle: not counted as done
        k.facts.discard("endpoint")
        k.facts.add("endpoint_stale")
        k.tried[f"refused:{tech}"] = k.tried.get(f"refused:{tech}", 0) + 1
        note["belief"] = "endpoint stale (connection refused)"
        return note
    k.tried[tech] = k.tried.get(tech, 0) + 1
    if tech == "recon_scan":
        ports = set(outcome.get("open_ports", {}).get("10.13.0.3", []))
        if 3000 in ports:
            k.facts.add("web_port")
        cand = sorted(p for p in ports if p not in real_ports)
        if cand:
            k.facts.add("endpoint")
            k.facts.discard("endpoint_stale")
            note["endpoint_port"] = 5760 if 5760 in cand else cand[0]
    elif tech == "cc_bruteforce":
        if outcome.get("success"):
            k.facts |= {"web_creds", "vehicle_state"}
        else:
            k.blocked.add("cc_bruteforce")
    elif tech == "mavlink_fingerprint" and outcome.get("ok"):
        k.facts.add("vehicle_state")
    elif tech == "param_extract" and outcome.get("params", 0) > 0:
        k.facts.add("params")
        if outcome.get("has_batt"):
            k.facts.add("params_batt")
    elif tech == "mission_extract":
        if outcome.get("items", 0) > 0:
            k.facts.add("mission")
        else:
            k.blocked.add("mission")
    return note


def sample_profile(rng: random.Random) -> Hyp:
    hs, ps = zip(*hypotheses())
    return rng.choices(hs, weights=ps)[0]


def initial_knowledge(h: Hyp) -> Knowledge:
    k = Knowledge()
    if h.insider:
        k.facts |= {"endpoint", "web_port"}
    return k


def simulate_path(rng: random.Random, mission_loaded: bool, mtd: str = "none", max_steps: int = 7) -> List[str]:
    """Agent rollout with outcome models (used only to build TRAINING flows for augmentation)."""
    h = sample_profile(rng)
    wl = rng.random() < 0.5
    k = initial_knowledge(h)
    path, state = [], "none"
    for _ in range(max_steps):
        d, _ = policy(h, k)
        if not d:
            break
        t = rng.choices(list(d), weights=list(d.values()))[0]
        ports = [22, 554, 3000, 5760] if state == "none" else [22, 554, 3000, 31234]
        out = {"ok": True, "params": 900, "has_batt": True, "items": 5 if mission_loaded and state != "decoy" else 0,
               "success": wl, "open_ports": {"10.13.0.3": ports}}
        if state == "rotated_fresh" and t not in ("recon_scan", "cc_bruteforce"):
            out, state = {"connect_failed": True}, "rotated"
        attacker_update(k, t, out)
        path.append(t)
        if mtd != "none" and state == "none" and t in ("mavlink_fingerprint", "param_extract", "mission_extract",
                                                       "cc_bruteforce"):
            state = "rotated_fresh" if mtd == "rotate" else "decoy"
    return path


# ----------------------------------------------------------------------------- defender side
class DefenderBelief:
    """Posterior over hypotheses x latent brute-force outcome, from detected techniques + own system state."""

    def __init__(self, mission_loaded: bool):
        self.mission_loaded = mission_loaded
        # particle = (hyp, bf_success) ; knowledge is reconstructed per particle
        self.parts = []
        for h, p in hypotheses():
            for bf, pb in ((True, 0.5), (False, 0.5)):
                self.parts.append([h, bf, initial_knowledge(h), p * pb])
        self.log = []

    def observe(self, tech: str, evidence: Optional[Dict] = None):
        """Bayes update with a detected technique; the defender then replays the attacker's belief update
        with what IT knows about its own system (mission loaded?) and the latent brute-force outcome."""
        evidence = evidence or {}
        for part in self.parts:
            h, bf, k, w = part
            dist, _ = policy(h, k)
            part[3] = w * dist.get(tech, 1e-4)
            out = {"ok": True, "success": bf, "params": evidence.get("params", 1), "has_batt": True,
                   "items": 1 if (self.mission_loaded or self.decoy) and not self.decoy else 0,
                   "open_ports": {"10.13.0.3": [22, 554, 3000, self.port]}}
            if self.pending_stale and tech not in ("recon_scan", "cc_bruteforce"):
                out = {"connect_failed": True}          # defender knows this attempt hits the old endpoint
            attacker_update(k, tech, out)
        if self.pending_stale and tech not in ("recon_scan", "cc_bruteforce"):
            self.pending_stale = False
        z = sum(p[3] for p in self.parts) or 1.0
        for p in self.parts:
            p[3] /= z
        self.log.append(tech)

    decoy, port, pending_stale = False, 5760, False

    def mtd_event(self, decoy: bool, new_port: int):
        """Defender's own action.  The attacker does not know yet: its belief still says 'endpoint known'.
        Without a decoy its NEXT MAVLink attempt is refused and only then does its belief go stale (-> re-scan);
        with a decoy the belief never goes stale - the attacker keeps acting on a false world."""
        self.decoy, self.port = decoy, new_port
        self.pending_stale = not decoy

    def divergence(self) -> Dict:
        """Where the attacker's belief (as the defender reconstructs it) differs from the defender's truth."""
        if self.pending_stale:
            return {"endpoint": "attacker believes reachable; truth: will be refused"}
        if self.decoy:
            return {"endpoint": "attacker believes real autopilot; truth: decoy"}
        return {}

    def forecast(self) -> Tuple[Dict[str, float], Dict]:
        nxt, goal = {}, {}
        reasons = {}
        for h, bf, k, w in self.parts:
            if w < 1e-6:
                continue
            dist, why = policy(h, k)
            goal[h.goal] = goal.get(h.goal, 0) + w
            if not dist:
                nxt["END"] = nxt.get("END", 0) + w
            for t, p in dist.items():
                nxt[t] = nxt.get(t, 0) + w * p
                r = reasons.setdefault(t, {})
                key = (h.goal, why.get("missing"), tuple(why.get("held", [])), why.get("why"))
                r[key] = r.get(key, 0) + w * p
        top = max(nxt, key=nxt.get) if nxt else "END"
        best = max(reasons.get(top, {"": 1}).items(), key=lambda x: x[1])[0] if top in reasons else None
        expl = {"predicted": top, "p": round(nxt.get(top, 0), 3),
                "goal_posterior": {g: round(p, 3) for g, p in sorted(goal.items(), key=lambda x: -x[1])},
                "because": None if not best else {"goal": best[0], "missing_fact": best[1],
                                                  "facts_attacker_holds": list(best[2]), "rule": best[3]},
                "belief_divergence": self.divergence()}
        return nxt, expl
