"""Attacker and defender as a Stackelberg game on measured payoffs (docs/MTD_GAME.md).

  leader     the defender: a mix x over its policies D, fixed before the flight (an attacker who watches long enough
             learns it)
  follower   the attacker: of type k (its goal, a path of tifs/flow_graph.py) with probability p_k; it knows x and
             answers with the behaviour a (seeker level) that gets it furthest
  payoff     attacker: progress P in [0, 1] (tifs/metrics/progress.py), defender: 1 - P
  limits     sum_d x_d cost_dr <= B_r for every resource r: a constraint, not a price in the payoff

With opposite payoffs the optimal commitment is the minimax mix, so one linear program is enough:

  min  sum_k p_k v_k
  s.t. v_k >= sum_d x_d P[k][d][a]  for all k, a;  sum_d x_d cost[d][r] <= B[r];  x a probability vector

(In general one program per follower action is needed: Conitzer and Sandholm, EC 2006.)
"""
from typing import Dict, Optional, Sequence

import numpy as np
from scipy.optimize import linprog


def optimal_commitment(P, prior: Sequence[float], cost=None, budget: Optional[Sequence[float]] = None) -> Dict:
    """P[k, d, a]: mean progress of type k with behaviour a against defender policy d.  Returns the mix, the game value
    (expected progress under the best answers) and the answer of every type; feasible=False when no mix fits B."""
    P, prior = np.asarray(P, dtype=float), np.asarray(prior, dtype=float)
    K, D, A = P.shape
    if np.isnan(P).any():
        raise ValueError("a payoff cell was not measured")
    if len(prior) != K or abs(prior.sum() - 1) > 1e-9 or (prior < 0).any():
        raise ValueError("prior must be a probability vector over the types")
    c = np.concatenate([np.zeros(D), prior])
    rows = [np.concatenate([P[k, :, a], -np.eye(K)[k]]) for k in range(K) for a in range(A)]
    b = [0.0] * len(rows)
    if cost is not None:
        for r, limit in enumerate(np.asarray(budget, dtype=float)):
            rows.append(np.concatenate([np.asarray(cost, dtype=float)[:, r], np.zeros(K)]))
            b.append(limit)
    res = linprog(c, A_ub=np.array(rows), b_ub=b, A_eq=[np.concatenate([np.ones(D), np.zeros(K)])], b_eq=[1.0],
                  bounds=[(0, 1)] * D + [(None, None)] * K, method="highs")
    if res.status == 2:
        return {"feasible": False}
    if not res.success:
        raise RuntimeError(res.message)
    x = res.x[:D]
    return {"feasible": True, "mix": x, "value": float(res.fun),
            "answers": [int(np.argmax(x @ P[k])) for k in range(K)]}


def worst_case(P, prior: Sequence[float], d: int) -> float:
    """expected progress when the defender always plays policy d and every type answers it as well as it can"""
    return float(np.asarray(prior) @ np.asarray(P, dtype=float)[:, d, :].max(axis=1))


def exploitability(P, prior: Sequence[float], d: int, cost=None, budget=None) -> float:
    """how much more the attacker gets against policy d than against the optimal commitment (>= 0 for a policy that
    keeps the limits)"""
    g = optimal_commitment(P, prior, cost, budget)
    if not g["feasible"]:
        raise ValueError("no mix of these policies keeps the limits")
    return worst_case(P, prior, d) - g["value"]
