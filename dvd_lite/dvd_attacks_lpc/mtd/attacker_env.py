"""
TraceEnv with an attacker profile (tifs/attacker/profiles.py): A1 scripted, A2 branch switching, A3 best response.
Same observation, action, resource and mask model as mtd/multi_mtd_ppo.py TraceEnv, so the PPO policies trained
there run here unchanged, and train() of multi_mtd_ppo.py can train against A2.

Per episode it also reports a trace-level resilience index
    R = mean over the attack horizon of Q(t),  Q(t) = (1 - legitimate requests unavailable at t) x [objective not
    reached by t]
(normalised area under the mission-quality curve, Bruneau et al. 2003; 1 = no loss).
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from multi_mtd_ppo import LEVELS, M, RESOURCES, TraceEnv, period  # noqa: E402

from tifs.attacker.profiles import MAX_ATTEMPTS, SLOTS, Attacker, technique_durations  # noqa: E402

LEGIT = RESOURCES.index("legit_unavail")


class ProfileEnv(TraceEnv):
    def __init__(self, pred, S, base, U, gap, profile="A2", rediscover_s=60.0, retries=2, seed=0,
                 attack_budget_s=None, counter=None):
        super().__init__(pred, S, base, U, gap, rediscover_s=rediscover_s, seed=seed)
        self.profile, self.retries = profile, retries
        self.counter = counter
        self.durations = technique_durations(pred)
        self.delay = 0
        # time the attacker may spend from its start; the run is extended by repeating its last attack window
        # (the CTI keeps seeing attack activity).  None: the recorded run length (as TraceEnv)
        self.attack_budget_s = attack_budget_s

    def stop_p_gap(self, m, l, t, gap_s):
        """stop probability of moving mechanism m when the target is used gap_s seconds after its discovery"""
        p = self.S[(m, l, t)] if (m, l, t) in self.S else self.S.get((m, 1.0, t), 0.0)
        return p * (1 - np.exp(-gap_s / period(l)))

    def reset(self, run=None, delay=None):
        super().reset(run)
        d = self.delay if delay is None else int(delay)
        X, lab, ks = self._X, self._lab, self._ks
        att = np.flatnonzero((lab != "benign") & (ks >= 0))
        ta = int(att[0]) if att.size else len(lab)
        if d > 0 and att.size:              # start delay: repeat the last pre-attack window d times
            src = max(0, ta - 1)
            X = np.concatenate([X[:ta], np.repeat(X[src:src + 1], d, 0), X[ta:]])
            lab = np.concatenate([lab[:ta], np.repeat(np.array(["benign"], dtype=object), d), lab[ta:]])
            ks = np.concatenate([ks[:ta], np.full(d, -1), ks[ta:]])
            ta += d
        if self.attack_budget_s and att.size and self.profile != "A1":
            last = int(np.flatnonzero((lab != "benign") & (ks >= 0))[-1])
            extra = max(0, ta + int(self.attack_budget_s) - len(lab))
            if extra:
                X = np.concatenate([X, np.repeat(X[last:last + 1], extra, 0)])
                lab = np.concatenate([lab, np.repeat(lab[last:last + 1], extra)])
                ks = np.concatenate([ks, np.full(extra, -1)])      # no recorded step: only the attacker acts
        self._X, self._lab, self._ks = X, lab, ks
        self.horizon = len(lab) - 1
        self.t_attack = max(1, ta)
        rec = [int(np.sum((lab != "benign") & (ks == k))) for k in range(len(self.path))]
        U = np.random.default_rng(self.rng.getrandbits(63)).random((MAX_ATTEMPTS, SLOTS))
        self.att = Attacker(self.profile, self.path, self.base, self.stop_p, self.durations, rec, U,
                            h=self.h if self.h is not None else float("inf"), retries=self.retries,
                            stop_p_gap=self.stop_p_gap, counter=self.counter)
        self.q_sum, self.q_n, self.reached = 0.0, 0, False
        return self._obs()

    def step(self, lv):
        lv = np.where(self._mk[np.arange(M), lv], lv, 0)
        self.lv = lv
        u_raw = self.U[self.ctx][np.arange(M), lv].sum(0)
        use = u_raw / self.scale
        self.t += 1
        if self.t == self.t_attack:
            self.att.begin(self.t)
        if self.t >= self.t_attack and not self.reached:
            self.reached = self.att.window(self.t, lv)
        if self.t >= self.t_attack:
            self.q_sum += (1 - min(1.0, u_raw[LEGIT])) * (0.0 if self.reached else 1.0)
            self.q_n += 1
        done = self.t >= self.horizon
        breach = float(self.reached) if done else 0.0
        info = {"breach": breach}
        if done:
            info.update(R=self.q_sum / max(1, self.q_n), log=self.att.log, stops=self.att.stop_cause,
                        t_reached=self.att.t_reached)
        return (None if done else self._obs()), -breach, use, done, info


def episode(env, policy, run, seed, delay=0, rng=None):
    """one CRN episode: the attacker's random table depends only on `seed`"""
    env.rng.seed(seed)
    o, done = env.reset(run, delay=delay), False
    u, n = np.zeros(len(RESOURCES)), 0
    rng = rng or np.random.default_rng(seed)
    while not done:
        o2, r, uu, done, info = env.step(policy(o, env, rng))
        u += uu
        n += 1
        o = o2
    return {"breach": info["breach"], "R": info["R"], **dict(zip(RESOURCES, u / n)),
            "n_switch": sum(e["event"] == "switch" for e in info["log"]),
            "n_retry": sum(e["event"] == "retry" for e in info["log"]), "log": info["log"], "stops": info["stops"]}


def load_countermoves(path):
    """mtd_internal/measure_countermoves.py summary -> the `counter` argument of Attacker (point estimates; the
    intervals stay in the source file).  None when the file does not exist (counter-moves not modelled)."""
    import json
    p = Path(path) if path else None
    if p is None or not p.exists():
        return None
    s = json.loads(p.read_text()).get("summary") or {}
    out = {}
    d = s.get("mav_decoy") or {}
    if (d.get("p_detect") or {}).get("n"):
        out["mav_decoy"] = {"p_detect": d["p_detect"]["p"],
                            "t_detect_s": (d.get("t_detect_s") or {}).get("median") or 0.0,
                            "p_bypass": (d.get("p_bypass_given_detect") or {}).get("p") or 0.0,
                            "t_bypass_s": (d.get("t_bypass_s") or {}).get("median")
                            or (d.get("t_sweep_s") or {}).get("median") or 0.0}
    q = s.get("src_quarantine") or {}
    if (q.get("p_evade") or {}).get("n"):
        out["src_quarantine"] = {"p_evade": q["p_evade"]["p"],
                                 "t_evade_s": (q.get("t_evade_s") or {}).get("median")
                                 or (q.get("t_attempt_s") or {}).get("median") or 0.0}
    return out or None


__all__ = ["ProfileEnv", "episode", "LEVELS", "load_countermoves"]
