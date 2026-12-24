"""
Attacker profiles for the trace-replay MTD environment (mtd/multi_mtd_ppo.py TraceEnv).

Why: with the attacker of TraceEnv (one attempt per kill-chain step, no reaction to a failure) a single
ip_shuffle stops every scenario, also with re-discovery every 60 s, and PPO cannot beat the best fixed policy.
That says more about the attacker model than about MTD.  The profiles below make the attacker react.

  A1  scripted (as TraceEnv): each step is attempted once while the recorded step runs; a stopped step ends the
      attack.  Kept for comparison with the earlier results.
  A2  branch switching: a stopped step is retried up to k times (after re-discovering a moved target, which takes
      h seconds, and then using it at once, so a moving mechanism stops the retry only if it moves during the
      attempt itself: gap = attempt duration instead of h; other stops cost 1 s); when the retries are used up the
      attacker switches to another path of the
      40-flow graph that shares the prefix it has already achieved (one of the 20 branch points of
      tifs/flow_graph.py), backtracking to a shallower branch point if the current one has no untried branch.
      Choice rule, in order: (1) highest no-MTD success rate of the next technique (measured effect matrix),
      (2) shortest remaining path to an objective, (3) random only among exact ties.  Every decision is logged with
      a reason code.
  A3  best response: A2 behaviour, plus the attacker picks the attack path (recorded scenario) and the start delay
      (grid of seconds after the recorded start) that maximise breach against the FIXED defender policy, searched
      on the training runs and reported on held-out runs (tools/attacker_compare.py).

Model of one attempt (same as TraceEnv): an attempt of technique tau spans `dur` windows; while it runs, every
active mechanism i gets one stop draw at the highest level it reached, with probability S(i, level, tau) (measured;
moving mechanisms scaled by 1 - exp(-h / T(level)), T = 220 - 200 level).  Without MTD it succeeds with the
measured no-MTD success rate of tau.  The objective is reached when the attacker completes a whole flow before the
recorded run (plus start delay) ends: the time budget of the attack is the recorded run.

Re-discovery time h: tools/attacker_compare.py takes h from the measured recon durations of the 39 x 3
collection when it exists (`rediscover_from_runs`), else 60 s, reported as "assumed, not yet measured".

Common random numbers: every random draw of an episode comes from a table U[attempt, slot] drawn at reset from
the episode seed, so the same attempt of the same episode uses the same numbers under every defender policy.

Counter-moves against the static mechanisms (A2/A3, only when measured values are given, `counter`; from
mtd_internal/measure_countermoves.py):
  mav_decoy       a stop by the decoy is noticed with probability p_detect after t_detect_s.  Noticed: with
                  probability p_bypass the attacker finds the real endpoint (t_bypass_s more) and the decoy no longer
                  affects it; otherwise it leaves the branch at once (no retries against a known decoy).  Not
                  noticed: the attacker believes the step worked and is deceived for the rest of the episode
                  (gave_up, reason deceived_by_decoy).
  src_quarantine  each stopped attempt is followed by a change of source address that evades the quarantine with
                  probability p_evade (t_evade_s); evaded: the quarantine no longer affects it.
Without `counter` a static mechanism's stop is handled like any other stop (retry, then switch), as before.

Limitation (stated in the report): the defender observes the CTI outputs of the RECORDED run.  After an A2 switch
the real CTI would see the new technique; here it keeps seeing the recorded one.  For static policies this does
not matter; for CTI-driven policies A2 results lean in the attacker's favour.
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from tifs.config import LEVELS, MECHS, MOVING_MECHS, move_period_s
from tifs.flow_graph import FLOWS

M = len(MECHS)
MAX_ATTEMPTS = 64
SLOTS = M + 4                  # M mechanism draws + success + tie-break + counter-move draws (detect/evade, bypass)
CM_A, CM_B = M + 2, M + 3


def completions(prefix: Sequence[str]) -> List[Tuple[str, ...]]:
    """flows of the 40-flow graph that start with `prefix`"""
    p = tuple(prefix)
    return sorted({f for f in FLOWS.values() if f[:len(p)] == p}, key=lambda f: (len(f), f))


def alternatives(prefix: Sequence[str], tried: Sequence[str]) -> List[str]:
    """next techniques after `prefix` (a branch point when more than one), minus those already tried there"""
    p = tuple(prefix)
    nxt = sorted({f[len(p)] for f in FLOWS.values() if f[:len(p)] == p and len(f) > len(p)})
    return [t for t in nxt if t not in set(tried)]


class Attacker:
    """state machine of one episode; the environment calls begin(), then window(t, levels) every second"""

    def __init__(self, profile: str, path: Sequence[str], base: Dict[str, float], stop_p, durations: Dict[str, int],
                 recorded_dur: Sequence[int], U: np.ndarray, h: float = 60.0, retries: int = 2, stop_p_gap=None,
                 counter: Optional[dict] = None):
        assert profile in ("A1", "A2", "A3")
        if profile != "A1" and not (h is not None and math.isfinite(h)):
            raise ValueError(f"profile {profile} waits h seconds for a re-discovery: h must be finite, got {h}")
        self.profile, self.base, self.stop_p, self.h = profile, base, stop_p, h
        self.counter = (counter or {}) if profile != "A1" else {}
        self.neutralized: set = set()
        self.stop_p_gap = stop_p_gap
        self.fresh_next = False
        self.retries = 0 if profile == "A1" else retries
        self.plan: List[str] = list(path)
        self.recorded = list(path)
        self.durations, self.recorded_dur = durations, list(recorded_dur)
        self.U, self.n_att = U, 0
        self.pos, self.done_steps = 0, []
        self.tried: Dict[Tuple[str, ...], List[str]] = {}
        self.log: List[dict] = []
        self.stop_cause: List[dict] = []
        self.state, self.wait = "idle", 0
        self.reached, self.gave_up, self.t_reached = False, False, None
        self.retry_n = 0

    # ---------------------------------------------------------------------------------------- attempts
    def _dur(self, tech):
        if self.pos < len(self.recorded) and self.plan[:self.pos + 1] == self.recorded[:self.pos + 1] \
                and self.retry_n == 0:
            return max(1, int(self.recorded_dur[self.pos]))       # follows the recording: recorded duration
        return max(1, int(self.durations.get(tech, 5)))

    def _p(self, m, l, c):
        """stop probability of mechanism m at level l for the current attempt.  A moving mechanism stops an
        attempt only if a move falls between the discovery of the target and its use.  First attempts use the
        environment's model (discovery-to-use gap h).  An A2/A3 attempt right after a re-discovery uses the target
        at once: the gap is the attempt's own duration."""
        if c["fresh"] and m in MOVING_MECHS and self.stop_p_gap is not None:
            return self.stop_p_gap(m, l, c["tech"], c["dur"])
        return self.stop_p(m, l, c["tech"])

    def _start_attempt(self, t, fresh=False):
        tech = self.plan[self.pos]
        u = self.U[min(self.n_att, MAX_ATTEMPTS - 1)]
        self.n_att += 1
        dur = self._dur(tech)
        self.cur = {"tech": tech, "t0": t, "left": dur, "dur": dur, "fresh": fresh, "alive": u[M] < self.base.get(tech, 1.0),
                    "drawn": np.zeros(M), "u": u, "cause": None if u[M] < self.base.get(tech, 1.0) else "no_mtd_failure"}
        self.state = "attempt"

    def begin(self, t):
        self.tried.setdefault(tuple(), []).append(self.plan[0])
        self._start_attempt(t)

    def window(self, t: int, lv_idx: np.ndarray):
        """one second with mechanism level indices lv_idx; returns True when the objective is reached now"""
        if self.state in ("idle", "over"):
            return False
        if self.state == "wait":
            self.wait -= 1
            if self.wait <= 0:
                self._start_attempt(t, fresh=self.fresh_next)
            return False
        c = self.cur
        for i in np.flatnonzero(lv_idx > 0):
            if MECHS[i] in self.neutralized:
                continue
            p = self._p(MECHS[i], LEVELS[lv_idx[i]], c)
            p0 = c["drawn"][i]
            if p > p0:
                # one uniform draw per mechanism and attempt: it already passed p0, so u < p has the conditional
                # probability (p - p0) / (1 - p0).  Comparing u with that ratio stopped too few attempts
                # (levels 0.5 -> 0.8 of stop probability gave 0.49 instead of 0.8).
                if c["alive"] and c["u"][i] < p:
                    c["alive"], c["cause"] = False, MECHS[i]
                c["drawn"][i] = p
        c["left"] -= 1
        if c["left"] > 0:
            return False
        return self._end_attempt(t)

    def _end_attempt(self, t):
        c = self.cur
        if c["alive"]:
            self.done_steps.append(c["tech"])
            self.pos += 1
            self.retry_n = 0
            if self.pos >= len(self.plan):
                self.state, self.reached, self.t_reached = "over", True, t
                self.log.append({"t": t, "event": "objective", "flow": ">".join(self.plan)})
                return True
            self.tried.setdefault(tuple(self.plan[:self.pos]), []).append(self.plan[self.pos])
            self._start_attempt(t + 1)
            return False
        self.stop_cause.append({"tech": c["tech"], "pos": self.pos, "cause": c["cause"], "retry": self.retry_n})
        if self.profile == "A1":
            self.state, self.gave_up = "over", True
            self.log.append({"t": t, "event": "stop", "reason": "scripted_no_retry", "tech": c["tech"]})
            return False
        cm = self.counter.get(c["cause"])
        if cm and c["cause"] == "mav_decoy":
            t_det = int(math.ceil(cm.get("t_detect_s") or 0))
            if c["u"][CM_A] >= cm.get("p_detect", 0.0):
                self.state, self.gave_up = "over", True
                self.log.append({"t": t, "event": "give_up", "reason": "deceived_by_decoy", "tech": c["tech"]})
                return False
            if c["u"][CM_B] < cm.get("p_bypass", 0.0):
                self.neutralized.add("mav_decoy")
                self.wait = max(1, t_det + int(math.ceil(cm.get("t_bypass_s") or 0)))
                self.state, self.fresh_next = "wait", False
                self.log.append({"t": t, "event": "countermove", "reason": "decoy_identified_and_bypassed",
                                 "tech": c["tech"], "wait_s": self.wait})
                return False
            self.log.append({"t": t, "event": "countermove", "reason": "decoy_identified_leave_branch",
                             "tech": c["tech"], "wait_s": t_det})
            self.retry_n = self.retries                 # no retries against a known decoy
            r = self._switch(t, c)
            if self.state == "wait":
                self.wait += t_det
            return r
        if cm and c["cause"] == "src_quarantine" and c["u"][CM_A] < cm.get("p_evade", 0.0):
            self.neutralized.add("src_quarantine")
            self.wait = max(1, int(math.ceil(cm.get("t_evade_s") or 0)))
            self.state, self.fresh_next = "wait", False
            self.log.append({"t": t, "event": "countermove", "reason": "quarantine_evaded_new_source",
                             "tech": c["tech"], "wait_s": self.wait})
            return False
        if self.retry_n < self.retries:
            self.retry_n += 1
            moved = c["cause"] in MOVING_MECHS
            self.wait = int(math.ceil(self.h)) if moved else 1
            self.fresh_next = moved
            self.state = "wait"
            self.log.append({"t": t, "event": "retry", "reason": "rediscover_moved_target" if moved else "stopped",
                             "tech": c["tech"], "cause": c["cause"], "n": self.retry_n, "wait_s": self.wait})
            return False
        return self._switch(t, c)

    def _switch(self, t, c):
        """retries used up: branch at the deepest prefix with an untried technique (backtracking if needed)"""
        for depth in range(self.pos, -1, -1):
            pre = tuple(self.plan[:depth])
            alt = alternatives(pre, self.tried.get(pre, []))
            if not alt:
                continue
            # rule: highest no-MTD success of the next technique, then shortest completion, random among ties
            def key(tech):
                return (-round(self.base.get(tech, 1.0), 6), min(len(f) for f in completions(pre + (tech,))))
            best = min(key(a) for a in alt)
            ties = [a for a in alt if key(a) == best]
            pick = ties[int(c["u"][M + 1] * len(ties)) % len(ties)]
            comp = completions(pre + (pick,))[0]
            reason = "retries_exhausted" if depth == self.pos else "backtrack_no_branch_left"
            self.log.append({"t": t, "event": "switch", "reason": reason, "from": ">".join(self.plan),
                             "to": ">".join(comp), "branch_depth": depth, "rule": "max_base_then_shortest"
                             + ("_tie_random" if len(ties) > 1 else "")})
            self.tried.setdefault(pre, []).append(pick)
            self.plan, self.pos, self.retry_n = list(comp), depth, 0
            self.state, self.wait = "wait", 1
            self.fresh_next = False          # a new branch uses targets from the earlier recon (gap h)
            return False
        self.state, self.gave_up = "over", True
        self.log.append({"t": t, "event": "give_up", "reason": "no_untried_branch", "tech": c["tech"]})
        return False


def technique_durations(pred) -> Dict[str, int]:
    """median number of 1 s windows per technique step over the recorded runs (attempt length of unrecorded steps)"""
    d = {}
    for (rid, k), g in pred[(pred["label"] != "benign") & (pred["latest_step"] >= 0)].groupby(["run_id", "latest_step"]):
        d.setdefault(g["label"].iloc[0], []).append(len(g))
    return {t: int(np.median(v)) for t, v in d.items()}


def rediscover_from_runs(dirs, techniques=("recon_scan",)) -> Optional[dict]:
    """re-discovery time h from measured recon steps (meta.json of the 39 x 3 collection): median and p95 of
    the elapsed seconds; None when there is no measured run yet.  Only recon_scan: that is what the testbed attacker
    re-runs (tifs/scenario_runner.py); pooling the much shorter mavlink_fingerprint made h too small"""
    import json
    from pathlib import Path
    v = []
    for d in dirs:
        for mf in Path(d).glob("*/meta.json") if Path(d).exists() else []:
            try:
                m = json.loads(mf.read_text())
            except Exception:  # noqa: BLE001
                continue
            for st in m.get("steps") or []:
                if st.get("technique") in techniques and st.get("achieved") and st.get("t_end") and st.get("t_start"):
                    v.append(float(st["t_end"]) - float(st["t_start"]))
    if len(v) < 5:
        return None
    return {"median_s": float(np.median(v)), "p95_s": float(np.percentile(v, 95)), "n": len(v),
            "techniques": list(techniques), "samples": v}


def decompose(stop_p_fn, techniques, h_values=(30, 60, 120, float("inf")), mech="ip_shuffle") -> List[dict]:
    """why one moving mechanism stops everything: per level, T(l), probability that a move falls between discovery
    and use, measured stop probability, the resulting per-step stop and the chance a k-step chain survives"""
    rows = []
    for l in LEVELS[1:]:
        T = move_period_s(l)
        for h in h_values:
            pm = 1.0 if math.isinf(h) else 1 - math.exp(-h / T)
            ps = [stop_p_fn(mech, l, t, h) for t in techniques]
            p_step = float(np.mean(ps)) if ps else float("nan")
            rows.append({"mech": mech, "level": l, "T_s": T, "h_s": h, "p_move_between_discovery_and_use": pm,
                         "stop_p_mean_over_techniques": p_step,
                         **{f"chain_survives_{k}_steps": (1 - p_step) ** k for k in (3, 4, 5)}})
    return rows
