#!/usr/bin/env python3
"""
MTD environment v12: the reward is made configurable so that every constant can be either
  (a) removed by construction (it provably does not change the optimal policy), or
  (b) tied to a measured / operational quantity, or
  (c) shown by a sensitivity sweep not to change the conclusions.
v11 is left untouched; reward_mode="paper" reproduces v11 exactly.

reward_mode
  paper  r = r_surv + r_def - lambda_C C + B_mtd, terminal R_breach / R_survive        (manuscript Eq. reward)
         every term can be switched / rescaled: lambda_c, terminal_scale, use_bmtd, use_surv
  pbrs   r = -R_b 1[breach] - lambda_c C + F,  F = gamma Phi(s') - Phi(s),  Phi(s) = -phase(s)/4
         Potential-based shaping (Ng, Harada & Russell 1999) keeps the optimal policy of the sparse objective,
         so the shaping scale needs no justification; the v11 r_def (-5k / +3) is NOT potential-based
         (the +3 for every defended step can be farmed) and B_mtd rewards the means (CDI, redundancy),
         not the end (no breach).  Only one preference remains: R_b / lambda_c = how many cost units one
         breach is worth -> handled by cmdp instead.
  cmdp   reward  r = -1[breach] + F         cost c_t = C_t  (returned in info["c_t"], NOT in the reward)
         constraint E[sum_t c_t] <= d; the trainer (rl_train_v12) learns the multiplier (Lagrangian PPO),
         so no cost weight is chosen by hand.  d is an operational budget (C2-outage budget), see
         docs/REWARD_REDESIGN.md.

calibration (simulator constants of p_def, Appendix A)
  paper  p_base 0.25 (manuscript)
  dvd0   p_base 0.0: on the DVD testbed every attack step succeeds when no MTD acts (measured: parameter
         dump 1384/1384, waypoint/mode injection accepted, MAVLink signing off), so the no-MTD defence
         probability is 0, not 0.25.  The remaining alpha / gamma_decay / W are replaced once
         ~/tifs/results/internal_mtd_costs.json and the campaign data are in (fit_calibration.py).
"""
from __future__ import annotations

from typing import Optional

import rl_environment_v11 as v11
from rl_environment_v11 import (ACTION_DIM, PHASE_INDEX, R_BREACH, R_SURV, R_SURVIVE, STATE_DIM, T_MAX,
                                W_D, W_R, DefenseStrategy, MTDEnvironmentV11)


class MTDEnvironmentV12(MTDEnvironmentV11):
    def __init__(self, *a, reward_mode: str = "paper", lambda_c: float = 0.05, terminal_scale: float = 1.0,
                 use_bmtd: bool = True, use_surv: bool = True, breach_penalty: float = 100.0,
                 gamma: float = 0.99, calibration: str = "paper", **kw):
        super().__init__(*a, **kw)
        self.reward_mode, self.lambda_c, self.terminal_scale = reward_mode, lambda_c, terminal_scale
        self.use_bmtd, self.use_surv, self.breach_penalty, self.gamma = use_bmtd, use_surv, breach_penalty, gamma
        self.calibration = calibration
        self._phi_prev = 0.0

    def reset(self, seed: Optional[int] = None):
        v11.P_BASE_V11 = 0.25 if self.calibration == "paper" else 0.0     # read at call time by p_def
        s, info = super().reset(seed=seed)
        self._phi_prev = 0.0
        return s, info

    def step(self, action):
        v11.P_BASE_V11 = 0.25 if self.calibration == "paper" else 0.0
        return super().step(action)

    @staticmethod
    def _phi(idx: int) -> float:
        return -max(0, min(idx, 4)) / 4.0

    def _reward_v11(self, attack_result, step_cost, cdi, breach, defended):
        if self.reward_mode == "paper":
            r, parts = super()._reward_v11(attack_result, step_cost, cdi, breach, defended)
            parts["cost"] = -self.lambda_c * step_cost
            parts["terminal"] *= self.terminal_scale
            if not self.use_bmtd:
                parts["mtd"] = 0.0
            if not self.use_surv:
                parts["surv"] = 0.0
            self._c_t = step_cost
            return sum(parts.values()), parts
        idx = PHASE_INDEX.get(self.seeker.phase, 0)
        terminal = breach or defended
        phi_next = 0.0 if terminal else self._phi(idx)              # Phi(terminal) = 0 (episodic PBRS)
        shaping = self.gamma * phi_next - self._phi_prev
        self._phi_prev = phi_next
        self._c_t = step_cost
        if self.reward_mode == "pbrs":
            parts = {"breach": -self.breach_penalty if breach else 0.0, "cost": -self.lambda_c * step_cost,
                     "shaping": shaping}
        else:   # cmdp: cost leaves the reward
            parts = {"breach": -1.0 if breach else 0.0, "shaping": shaping}
        return sum(parts.values()), parts

    def _build_info(self, *a, **kw):
        info = super()._build_info(*a, **kw)
        info["c_t"] = float(getattr(self, "_c_t", 0.0))
        return info


__all__ = ["MTDEnvironmentV12", "STATE_DIM", "ACTION_DIM", "DefenseStrategy", "T_MAX"]
