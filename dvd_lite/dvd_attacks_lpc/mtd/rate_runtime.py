"""Run a trained rate-control policy (or the constant / myopic baselines) outside the simulator: the testbed closed
loop.  RateController rebuilds the observation EXACTLY as RateEnv does (TraceEnv obs + per-mover rate / rho_max in
the level slots + per-mover time since the last move), keeps the same decision epochs (RateEnv.decision_due), and
turns an action into per-mechanism settings: a move rate per moving mechanism (the runner schedules Poisson moves
and reports them with record_move) and a level per static mechanism (continuous intensity: time-shared between the
measured levels, re-drawn every window).  The policy functions of rate_policy.py are used unchanged: the controller
offers the attributes they read.

  export_rate_policy(env, net, path)        -> path.pt (weights) + path.json (layout), written by the trainer
  c = RateController.load(path)             -> controller with the trained net
  c.reset(context)                          -> per run (context: "flight" | "ground")
  s = c.step(x_cti, now_s)                  -> {"decided": bool, "rho": {mech: 1/s}, "level": {mech: level}}
  c.record_move(mech, now_s)                -> after the runner applied a move

x_cti is the CTI feature vector in the column order layout["cti_columns"] (pt_*, ps_*, pn_*), as in the
prediction CSV the simulator replays.  Parity with the simulator: tests/test_rate_runtime.py."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import multi_mtd_ppo as mm  # noqa: E402
import rate_policy as rp  # noqa: E402
from multi_mtd_ppo import LEVELS, LEVELS_A, MECHS, M, period  # noqa: E402

LAYOUT_KEYS = ("pt", "ps", "pn", "obs_dim", "mov", "stat", "cat", "cont", "rho_max", "schedule", "decision",
               "tick_s", "confirm", "p_conf", "exposure_techs", "scale")


def layout_of(env):
    lay = {k: getattr(env, k) for k in LAYOUT_KEYS}
    lay["exposure_techs"] = sorted(lay["exposure_techs"])
    lay["scale"] = np.asarray(lay["scale"]).tolist()
    lay["masks"] = {c: env._masks[c].tolist() for c in env._masks}
    lay["U"] = {c: np.asarray(env.U[c]).tolist() for c in env.U}
    lay["mechs"], lay["levels"] = list(MECHS), list(LEVELS)
    lay["cti_columns"] = list(env.pt) + list(env.ps) + list(env.pn)
    lay["endpoint_moving"] = {m: list(v) for m, v in env.ENDPOINT_MOVING.items()}
    return lay


def _files(path):
    """path stem -> (weights, layout); not Path.with_suffix: stems like rate_policy_f0.5_s0 contain dots"""
    path = str(path)
    for ext in (".pt", ".json"):
        if path.endswith(ext):
            path = path[:-len(ext)]
    return Path(path + ".pt"), Path(path + ".json")


def export_rate_policy(env, net, path):
    w, j = _files(path)
    torch.save(net.state_dict(), w)
    lay = {**layout_of(env), "net": {"d": env.obs_dim, "K": len(mm.RESOURCES), "n_stat": net.n_stat,
                                     "n_mov": net.n_mov}}
    j.write_text(json.dumps(lay))
    return w, j


class RateController:
    # the simulator's own logic, reused as is (they only read attributes the controller has)
    decision_due = rp.RateEnv.decision_due
    _cti_key = rp.RateEnv._cti_key
    next_belief = rp.RateEnv.next_belief
    hold = rp.RateEnv.hold
    allowed_on = rp.RateEnv.allowed_on
    u_max = rp.RateEnv.u_max
    _dither = rp.RateEnv._dither
    WEB_TECHS = mm.TraceEnv.WEB_TECHS
    endpoint = mm.TraceEnv.endpoint
    U_DITHER = mm.TraceEnv.U_DITHER

    def __init__(self, layout, net=None, seed=0):
        if layout["mechs"] != list(MECHS) or layout["levels"] != list(LEVELS):
            raise SystemExit("layout was written for another mechanism / level catalogue")
        for k in LAYOUT_KEYS:
            setattr(self, k, layout[k])
        self.exposure_techs = set(self.exposure_techs)
        self.scale = np.asarray(self.scale, dtype=float)
        self._masks = {c: np.asarray(v, dtype=bool) for c, v in layout["masks"].items()}
        self.U = {c: np.asarray(v, dtype=float) for c, v in layout["U"].items()}
        self._Um = {c: self.U[c][:, 1:, :] for c in self.U}
        self._rate = np.array([1.0 / period(LEVELS[j]) for j in range(1, len(LEVELS))])
        self.ENDPOINT_MOVING = {m: tuple(v) for m, v in layout["endpoint_moving"].items()}
        self.n_pt, self.n_ps, self.n_pn = len(self.pt), len(self.ps), len(self.pn)
        self.cti_columns = layout["cti_columns"]
        self.net = net
        self.rng = np.random.default_rng(seed)        # live draws (time-sharing); the simulator uses CRN instead
        self.reset("ground")

    # rate_policy.RateEnv's cost line, for the myopic rule
    _use_at = rp.RateEnv._use_at
    slope = rp.RateEnv.slope

    @classmethod
    def load(cls, path, seed=0):
        w, j = _files(path)
        lay = json.loads(j.read_text())
        n = lay["net"]
        net = rp.RateNet(n["d"], n["K"], n["n_stat"], n["n_mov"])
        net.load_state_dict(torch.load(w, weights_only=True))
        net.eval()
        return cls(lay, net, seed)

    def _u(self, site, *k):
        return float(self.rng.random())

    def reset(self, context):
        self.ctx = "flight" if context == "flight" else "ground"
        self.flight = float(self.ctx == "flight")
        self._mk = self._masks[self.ctx]
        self.t, self.now = 0, 0.0
        self.lv = np.zeros(M, dtype=int)
        self.rho = np.zeros(M)
        self.us = np.zeros(len(self.cont))
        self.moves = {i: [] for i in self.mov}
        self._t_dec, self._ref, self._cand = None, None, (None, 0)
        self.n_decisions = 0

    def record_move(self, mech, now_s):
        self.moves[MECHS.index(mech)].append(float(now_s))

    def obs(self, x_cti):
        """the observation RateEnv._obs builds from the same state"""
        o = np.concatenate([np.asarray(x_cti, dtype=float), [self.flight], LEVELS_A[self.lv]]).astype(np.float32)
        off = self.n_pt + self.n_ps + self.n_pn + 1
        age = []
        for i in self.mov:
            o[off + i] = self.rho[i] / self.rho_max
            past = [w for w in self.moves.get(i, ()) if w <= self.now]
            lm = max(past) if past else None
            age.append(1.0 if lm is None else min(1.0, (self.now - lm) / period(0.5)))
        return np.concatenate([o, np.array(age, dtype=np.float32)]).astype(np.float32)

    def apply(self, a):
        """RateEnv.step's action handling (rates, levels, time-shared static intensities) without the attack"""
        if not isinstance(a, dict):
            lv = np.asarray(a)
            a = {"lv": lv, "rho": np.array([1.0 / period(LEVELS[lv[i]]) if lv[i] > 0 else 0.0 for i in self.mov])}
        lv = np.array(a["lv"], dtype=int).copy()
        for h, i in enumerate(self.mov):
            r = float(np.clip(a["rho"][h], 0.0, self.rho_max)) if self.allowed_on(i) else 0.0
            self.rho[i] = r
            lv[i] = int(np.flatnonzero(self._mk[i])[-1]) if r > 0 else 0
        if self.cont:
            u = a.get("u", np.array([LEVELS[int(lv[i])] for i in self.cont], dtype=float))
            for h, i in enumerate(self.cont):
                self.us[h] = float(np.clip(u[h], 0.0, 1.0))
                lv[i] = self._dither(i, self.us[h])
        self.lv = np.where(self._mk[np.arange(M), lv], lv, 0)

    def step(self, x_cti, now_s, policy=None):
        """one control window: observation -> policy (the trained net by default) -> settings for this window"""
        self.now = float(now_s)
        pol = policy or rp.rate_policy(self.net, True)
        o = self.obs(x_cti)
        n0 = self.n_decisions
        self.apply(pol(o, self, None))
        self.t += 1
        return {"decided": self.n_decisions > n0,
                "rho": {MECHS[i]: float(self.rho[i]) for i in self.mov},
                "level": {MECHS[i]: LEVELS[int(self.lv[i])] for i in range(M) if i not in self.mov},
                "u": {MECHS[i]: float(self.us[h]) for h, i in enumerate(self.cont)}}
