#!/usr/bin/env python3
"""
MTD environment v11 = v10 + manuscript-consistent constants and reward.

What changes against rl_environment_v10.py (v10 is left untouched):

  item                   v10 (code)                          v11 (= manuscript)                    manuscript location
  ---------------------  ----------------------------------  ------------------------------------  ------------------------------------------
  kappa_l                1 - 0.05 l   (:713)                 1 - 0.08 l                            Appendix A Eq. (defense_prob_full), Tab. attacker
  p_base                 0.25 * 0.6 = 0.15 (:719)            0.25                                  Appendix A Tab. defense_components
  p_def range            clip [0.20, 0.80] (:723)            min(1, .)                             Appendix A Eq. (defense_prob_full)
  E_recent               sum gamma^tau E * 0.3               sum_{tau=1..W} gamma^tau E_{t-tau}     Appendix A, gamma=0.7, W=3
  CTI in p_def           + conf*0.79*0.15 + conf*0.847*0.10  none (CTI enters through the state)   Eq. (defense_prob_full) has no CTI term
  reward                 25*DES - 50 breach - 4 cost + ...   r = r_surv + r_def - 0.05 C + B_mtd    Sec. 3.4.5 Eq. (reward)
                                                             R_breach = -800, R_survive = +500
  DES in reward          yes (w1 = 25)                       no (DES is an evaluation metric only)
  step / episode         2 s, 150 steps, mission 35-75 min   1 s, 200 steps, mission 200 s          Sec. 4 T_max = 200; DVD flight measured 191 s
  attacker               seeker_agent_v09                    seeker_agent_v11 (bounded scan model)
  seeding                same seed every reset               new seed per episode (reset(seed=...))

Settings the manuscript does not pin down, fixed here and listed in docs/V11_CHANGES.md:
  r_def: -5 * k when the attacker enters kill-chain phase k (k = 1..4, so -20 at persistence),
         +3 when the attacker is pushed back a phase or a step is defended, else 0  (range [-20, +3]).
  B_mtd = w_D * CDI + w_R * R with w_D = 0.15, w_R = 0.10 (the beta weights of p_def).
  "RL without CTI" (use_cti=False): CTI threat feature state[5] is 0 and no CTI detections are counted.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np

import rl_environment_v10 as v10
from rl_environment_v10 import (
    ACTION_CONFIG, ACTION_DIM, BETA_CDI, BETA_R, GAMMA_DECAY, STATE_DIM, WINDOW_W,
    DefenseStrategy, build_state,
)
import seeker_agent_v11 as s11
from seeker_agent_v11 import AdvancedSeekerAgent as SeekerV11, AttackPhase, DVD_MISSION_TIME_S

P_BASE_V11 = 0.25
KAPPA_STEP = 0.08
LAMBDA_C = 0.05
R_SURV = 1.0
R_BREACH = -800.0
R_SURVIVE = 500.0
W_D, W_R = BETA_CDI, BETA_R
STEP_DURATION_S = 1.0
T_MAX = 200

PHASE_INDEX = {
    AttackPhase.INITIAL: 0, AttackPhase.RECONNAISSANCE: 1, AttackPhase.DISCOVERY: 2,
    AttackPhase.EXPLOITATION: 3, AttackPhase.PERSISTENCE: 4, AttackPhase.BREACH: 5,
    AttackPhase.DEFENDED: -1,
}


def kappa(level: int) -> float:
    return 1.0 - KAPPA_STEP * level


class DefenseProbabilityV11:
    """p_def = min(1, (p_base + E_curr + E_recent + beta_D CDI + beta_R R) * kappa_l)  (Appendix A)."""

    def __init__(self, mtd):
        self.mtd = mtd
        self.history: List[float] = []   # past E_curr values, newest last

    def compute(self, intensities: Dict[str, float], cdi: float, level: int, step: int,
                cti_effects: Optional[Dict[str, float]] = None) -> float:
        e_curr = sum(ACTION_CONFIG[a]['alpha'] * x for a, x in intensities.items() if a in ACTION_CONFIG)
        e_recent = sum(GAMMA_DECAY ** tau * e for tau, e in enumerate(reversed(self.history[-WINDOW_W:]), 1))
        self.history.append(e_curr)
        p = (P_BASE_V11 + e_curr + e_recent + BETA_CDI * cdi + BETA_R * self.mtd.get_redundancy()) * kappa(level)
        return float(min(1.0, max(0.0, p)))

    def reset(self):
        self.history.clear()


class MTDEnvironmentV11(v10.MTDEnvironment):
    def __init__(self, strategy: DefenseStrategy = DefenseStrategy.RL_CTI, seed: int = 42,
                 seeker_level: int = 2, max_steps: int = T_MAX, use_cti: bool = True,
                 static_period: int = 8, heuristic_threshold: float = 0.7, **kw):
        kw.setdefault("step_duration", STEP_DURATION_S)
        super().__init__(strategy=strategy, seed=seed, seeker_level=seeker_level, max_steps=max_steps, **kw)
        self.use_cti = use_cti
        self.static_period = static_period
        self.heuristic_threshold = heuristic_threshold
        self.defense_calc = DefenseProbabilityV11(self.mtd)
        self._prev_phase_idx = 0

    # ------------------------------------------------------------------ reset
    def reset(self, seed: Optional[int] = None) -> Tuple[np.ndarray, Dict]:
        _, info = super().reset(seed=seed)            # resets controller, metrics; builds a v09 seeker
        self.defense_calc.reset()
        self.seeker = SeekerV11(level=self.seeker_level, seed=self.seed + 1000,
                                targets=self.mtd.get_targets(), step_duration=self.step_duration)
        self._prev_phase_idx = 0
        info["mission_duration"] = self.seeker.mission_duration
        info["episode_seed"] = self.seed
        return self._state(0), info

    def _state(self, step: int) -> np.ndarray:
        st = build_state(self.seeker, self.mtd, step, self.last_action, self.max_steps)
        if not self.use_cti:
            st[5] = 0.0
        return st

    # ------------------------------------------------------------------ step
    def step(self, action: np.ndarray):
        self.step_count += 1
        self.last_action = np.asarray(action, dtype=np.float32).copy()
        self.mtd.step()

        if self.strategy == DefenseStrategy.BASELINE:
            intensities, step_cost = {}, 0.0
        elif self.strategy == DefenseStrategy.STATIC_MTD:
            intensities, step_cost = self._static()
        elif self.strategy == DefenseStrategy.HEURISTIC_CTI:
            intensities, step_cost = self._heuristic()
        else:
            intensities, step_cost = self._execute_mtd_actions((self.last_action + 1.0) / 2.0)
        self.total_cost += step_cost

        cdi = self.mtd.get_cdi()
        cti_effects = self._calculate_cti_effects() if self.use_cti else {}
        p_def = self.defense_calc.compute(intensities, cdi, self.seeker_level, self.step_count)

        attack_result = self.seeker.step({
            'defense_probability': p_def, 'cdi': cdi, 'mtd_active': len(intensities) > 0,
            'is_shuffle': 'shuffle' in intensities, 'shuffle_intensity': intensities.get('shuffle', 0),
            'is_swap': 'swap' in intensities, 'swap_intensity': intensities.get('swap', 0),
            'decoy_ratio': intensities.get('decoy', 0),
        })
        next_state = self._state(self.step_count)

        breach = self.seeker.phase == AttackPhase.BREACH or attack_result.get('breach', False)
        defended = self.seeker.phase == AttackPhase.DEFENDED
        reward, parts = self._reward_v11(attack_result, step_cost, cdi, breach, defended)

        terminated = bool(breach or defended)
        truncated = (not terminated) and self.step_count >= self.max_steps

        self._update_metrics(attack_result, cti_effects)
        self.episode_metrics['defense_probability_history'].append(p_def)
        info = self._build_info(attack_result, intensities, p_def, step_cost, cti_effects)
        info['reward_parts'] = parts
        info['p_def'] = p_def
        return next_state, float(reward), terminated, truncated, info

    def _reward_v11(self, attack_result, step_cost, cdi, breach, defended):
        idx = PHASE_INDEX.get(self.seeker.phase, 0)
        r_def = 0.0
        if idx > self._prev_phase_idx and 1 <= idx <= 4:
            r_def = -5.0 * idx
        elif (0 <= idx < self._prev_phase_idx) or attack_result.get('defended', False):
            r_def = 3.0
        if idx >= 0:
            self._prev_phase_idx = idx
        b_mtd = W_D * cdi + W_R * self.mtd.get_redundancy()
        parts = {'surv': R_SURV, 'def': r_def, 'cost': -LAMBDA_C * step_cost, 'mtd': b_mtd, 'terminal': 0.0}
        if breach:
            parts['terminal'] = R_BREACH
        elif defended:
            parts['terminal'] = R_SURVIVE
        return sum(parts.values()), parts

    # ------------------------------------------------------------------ baselines
    def _static(self):
        """Static MTD: shuffle + port hop + decoy every `static_period` steps (manuscript: 8)."""
        if self.step_count % self.static_period != 0:
            return {}, 0.0
        x = {'shuffle': 0.7, 'port_hop': 0.6, 'decoy': 0.5}
        cost = self.mtd.shuffle(0.7) + self.mtd.port_hop(0.6) + self.mtd.activate_decoys(0.5)
        return x, cost

    def _heuristic(self):
        """Heuristic+CTI: full response when the CTI threat estimate exceeds the threshold (manuscript: 0.7)."""
        threat = self._state(self.step_count)[5] if self.use_cti else 0.0
        if threat < self.heuristic_threshold:
            return {}, 0.0
        a = np.full(ACTION_DIM, 0.8, dtype=np.float32)
        return self._execute_mtd_actions(a)


__all__ = ["MTDEnvironmentV11", "DefenseProbabilityV11", "kappa", "STATE_DIM", "ACTION_DIM",
           "DefenseStrategy", "T_MAX", "DVD_MISSION_TIME_S"]
