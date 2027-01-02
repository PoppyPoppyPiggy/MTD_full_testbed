"""The policies of EVAL_CRITERIA §45 on the live testbed, with the observation and the decision times of the simulator.

StageController takes the place of rate_runtime.RateController in closed_loop_rate.run(): it is tifs/stage_agents.TimingEnv
with one flight whose classifier output, decoy count and clock come from the testbed instead of the simulator.  So rules and
networks are called exactly as in training.  StageMoves takes the place of PoissonMoves: a decided move is made at once.

  a mover stays off until its first move (switching it on is that move), as in the simulator, where a service keeps its
  published place until then; decoys change through the pool's own rules (multi_mtd._pool_step)
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs import stage_agents as G  # noqa: E402
from tifs.config import LEVELS, MECHS  # noqa: E402
from tifs.stage_sim import MOVERS  # noqa: E402

POLICIES = Path(__file__).resolve().parents[1] / "docs/evidence/s46_policies/policies.json"


def load_act(arm, d=POLICIES, onset_s=None):
    import torch
    spec = json.loads(Path(d).read_text())["arms"][arm]
    if "script" in spec:                              # moves at fixed seconds after the attack start (IP-move check)
        todo = [(onset_s + t, MOVERS.index(m)) for t, m in spec["script"]]

        def act(env, o):
            p = np.zeros((1, 3))
            for x in [x for x in todo if env.sim.t >= x[0]]:
                p[0, x[1]] = 1.0
                todo.remove(x)
            return p, np.zeros(1)
        return act
    if "rule" in spec:
        return getattr(G, spec["rule"])(*spec["arg"])
    x = torch.load(Path(d).parent / spec["net"], weights_only=True, map_location="cpu")
    net = G.Net(**x["args"])
    net.load_state_dict(x["state"])
    return G.Policy(net)


class StageController(G.TimingEnv):
    """the part of RateController that closed_loop_rate.run() uses: mov, lv, _mk, cti_columns, reset, step, record_move"""

    def __init__(self, arm, seed, onset_s=None, pool=None, policies=POLICIES):
        import torch
        d = json.loads(Path(policies).read_text())
        self.arm, self.cti_columns = arm, d["cti_columns"]
        self.n, self.ip_max, self.price = 1, G.IP_MAX, np.full(1, d["price"], np.float32)
        self.cti_on = d["arms"][arm].get("cti", True)
        self.act, self.pool = load_act(arm, policies, onset_s), pool       # pool(): decoys standing now
        torch.manual_seed(seed)
        self.rng = np.random.default_rng(seed)
        self.mov = [MECHS.index(m) for m in MOVERS]
        self._mk = np.ones((len(MECHS), len(LEVELS)), bool)
        self.net = None
        self.reset()

    def reset(self, _context=None):
        self.sim = SimpleNamespace(t=0, n_moves=np.zeros((1, 3)), decoy_n=np.zeros(1))
        self.last, self.x, self.avg = np.full((1, 3), -1e3), None, None
        self.lv, self.used, self.pending = np.zeros(len(MECHS), int), set(), []
        self.next_t, self.u = 0.0, 0.0
        if hasattr(self.act, "start"):
            self.act.start(self)

    def step(self, x, t_rel, _pol=None):
        """one classifier window; a decision every DT seconds"""
        x = np.asarray(x, np.float32)[None]
        if self.x is None:
            self.avg = [x[:, :11].copy() for _ in range(3)]
        else:
            for _ in range(max(1, int(round(t_rel - self.sim.t)))):        # a skipped window counts as this one
                for a, tau in zip(self.avg, (5.0, 20.0, 60.0)):
                    a += (x[:, :11] - a) / tau
        self.x, self.sim.t = x, t_rel
        self.sim.decoy_n = np.array([self.pool() if self.pool else round(self.u * 8)], float)
        decided = t_rel >= self.next_t
        if decided:
            self.next_t = t_rel + G.DT
            p, n = self.act(self, self.obs())
            p = np.array(p, float)
            p[self.ip_left() <= 0, 0] = 0.0
            self.u = float(np.asarray(n)[0]) / 8.0
            go = [MOVERS[k] for k in np.flatnonzero(self.rng.random(3) < p[0])]
            self.pending = [m for m in go if m in self.used]               # a first move is made by switching the mover on
            self.used |= set(go)
        self.lv[:] = 0
        return {"rho": {m: 1.0 if m in self.used else 0.0 for m in MOVERS}, "level": {m: 0.0 for m in MECHS if m not in MOVERS},
                "u": {"mav_decoy": self.u}, "decided": bool(decided)}

    def record_move(self, mech, t_rel):
        k = MOVERS.index(mech)
        self.last[0, k] = t_rel + 1                   # the simulator stamps a move with the end of its second
        self.sim.n_moves[0, k] += 1


class StageMoves:
    def __init__(self, ctl):
        self.ctl = ctl

    def update(self, m, rho, now):
        pass

    def due(self, now):
        out, self.ctl.pending = self.ctl.pending, []
        return out
