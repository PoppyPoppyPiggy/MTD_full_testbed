#!/usr/bin/env python3
"""
EW-aware extension of the paper environment (mtd/rl_environment_v10.MTDEnvironment).

The paper environment keeps its 17-dim state, 7-dim action and Eq. 8 reward. This
subclass adds the C2 link and GNSS layer from ``ew_channel.py``:

state  += [sinr_norm, c2_loss, link_up, gnss_ok, ew_detected]          (17 -> 22)
action += [channel_hop]  (optional, ``ew_action=True``; 802.11h CSA)    (7 -> 8)

Couplings (each is a separate, switchable mechanism):
1. Command plane: MTD reconfiguration of UAV-side services is sent over the uplink.
   The share that arrives is 1 - app_loss^3 (three application retries per step);
   the cost is paid whether or not it arrived.
2. Sensing plane: CTI evidence comes from UAV telemetry on the downlink, so CTI
   confidence is scaled by 1 - app_loss(downlink).
3. Cyber-EW entry: a deauth flood without 802.11w lets the attacker capture the
   WPA2 4-way handshake; DVD's PSK is a dictionary word, so the attacker gains a
   WLAN foothold that bypasses the IP-layer MTD on the wired bridge (p_def x 0.65).
4. Navigation: GNSS jamming / spoofing (J/S at L1) degrades the mission.
5. Reward add-on (``ew_reward=True``): - 20 x P(GCS failsafe) - 10 x [GNSS lost]
   - 5 x [GNSS spoofed undetected]; reported separately as info['EW/penalty'].
6. Channel hop: moves the AP to another non-overlapping channel (1/6/11). It
   defeats a spot or reactive jammer until the jammer re-acquires (2 steps), does
   nothing against barrage/sweep, and costs a 0.1 s outage plus 0.03 cost units.

Each episode samples a scenario (with probability ``ew_prob``), geometry, onset and
duration, and uses a fresh seed (the base env re-uses one seed per reset).
"""
from __future__ import annotations

import io
import contextlib
import math
import sys
from dataclasses import replace
from pathlib import Path
from typing import Dict, Optional

import numpy as np

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "mtd"))
with contextlib.redirect_stdout(io.StringIO()):
    import rl_environment_v10 as base  # noqa: E402
from ew_channel import EWChannelModel, EWScenario, Jammer, presets  # noqa: E402

EW_OBS_DIM = 5
STATE_DIM = base.STATE_DIM + EW_OBS_DIM
ACTION_DIM = base.ACTION_DIM + 1          # used only with ew_action=True

EW_KINDS = ["barrage", "spot", "sweep", "reactive", "deauth", "gnss_jam", "gnss_spoof"]
WIFI_CHANNELS = (1, 6, 11)


class EWMTDEnvironment(base.MTDEnvironment):
    def __init__(self, *args, ew_prob: float = 0.7, ew_action: bool = False, ew_reward: bool = True,
                 pmf_required: bool = False, fresh_seed_each_reset: bool = True, **kw):
        super().__init__(*args, **kw)
        self.ew_prob, self.ew_action, self.ew_reward = ew_prob, ew_action, ew_reward
        self.pmf_required = pmf_required
        self.fresh_seed_each_reset = fresh_seed_each_reset
        self._episode = 0
        self._base_seed = int(self.seed)
        self.model = EWChannelModel(np.random.default_rng(self.seed + 7))
        self.obs_dim = STATE_DIM
        self.act_dim = ACTION_DIM if ew_action else base.ACTION_DIM
        if base.GYM_AVAILABLE:
            self.observation_space = base.spaces.Box(0.0, 1.0, (self.obs_dim,), np.float32)
            self.action_space = base.spaces.Box(-1.0, 1.0, (self.act_dim,), np.float32)
        self._orig_compute = self.defense_calc.compute
        self.defense_calc.compute = self._ew_compute

    # ------------------------------------------------------------------ scenario sampling
    def _sample_scenario(self) -> Dict:
        r = self.ew_rng
        sc = EWScenario(name="clean", uav_gcs_distance_m=float(r.uniform(150, 600)),
                        pmf_required=self.pmf_required)
        kind = "none"
        if r.random() < self.ew_prob:
            kind = str(r.choice(EW_KINDS))
        pj = float(r.choice([30.0, 37.0, 40.0]))           # 1 W, 5 W, 10 W
        dj_uav, dj_gcs = float(r.uniform(300, 2500)), float(r.uniform(500, 3000))
        if kind in ("barrage", "spot", "sweep", "reactive"):
            sc = replace(sc, name=kind, jammer=Jammer(kind, pj, 6.0, dj_uav, dj_gcs,
                                                     band_hz=20e6 if kind == "spot" else 80e6,
                                                     channel=sc.wifi_channel))
        elif kind == "deauth":
            sc = replace(sc, name=kind, deauth_flood=True)
        elif kind == "gnss_jam":
            sc = replace(sc, name=kind, gnss_jam_dbm=pj, gnss_jam_distance_m=float(r.uniform(500, 5000)))
        elif kind == "gnss_spoof":
            sc = replace(sc, name=kind, gnss_spoof=True)
        onset = int(r.integers(0, max(1, self.max_steps // 2)))
        duration = int(r.integers(10, max(11, self.max_steps // 2)))
        return {"kind": kind, "scenario": sc, "onset": onset, "end": onset + duration,
                "d_max": float(r.uniform(800, 3000))}

    # ------------------------------------------------------------------ gym API
    def reset(self, seed: Optional[int] = None):
        if seed is None and self.fresh_seed_each_reset:
            seed = int(self._base_seed * 100_000 + self._episode)
        self._episode += 1
        state, info = super().reset(seed=seed)
        self.ew_rng = np.random.default_rng((self.seed, 0xE0))
        self.ep = self._sample_scenario()
        self.channel = 6
        self.jammer_channel = 6
        self.reacquire_in = 0
        self.foothold = 0.0
        self.handshake = False
        self.hop_cooldown = 0
        self.link = self._link_state(0)
        info.update({"EW/kind": self.ep["kind"]})
        return self._aug(state), info

    def _active(self, step: int) -> bool:
        return self.ep["kind"] != "none" and self.ep["onset"] <= step < self.ep["end"]

    def _link_state(self, step: int) -> Dict:
        ep = self.ep
        # out-and-back mission profile
        d = ep["scenario"].uav_gcs_distance_m + (ep["d_max"] - ep["scenario"].uav_gcs_distance_m) * \
            math.sin(math.pi * min(1.0, step / max(1, self.max_steps)))
        sc = replace(ep["scenario"], uav_gcs_distance_m=d, wifi_channel=self.channel)
        if not self._active(step):
            sc = replace(sc, jammer=Jammer(), deauth_flood=False, gnss_jam_dbm=None, gnss_spoof=False)
        elif sc.jammer.kind in ("spot", "reactive"):
            sc = replace(sc, jammer=replace(sc.jammer, channel=self.jammer_channel))
        ls = self.model.both(sc)
        return {"up": ls["uplink_to_uav"], "down": ls["downlink_to_gcs"], "d": d}

    def _ew_compute(self, action_intensities, cdi, attacker_level, step, cti_effects=None):
        up, down = self.link["up"], self.link["down"]
        delivery = 1.0 - up.app_loss ** 3
        intens = {k: v * delivery for k, v in action_intensities.items()}
        if cti_effects:
            cti_effects = {k: v * (1.0 - down.app_loss) for k, v in cti_effects.items()}
        p = self._orig_compute(intens, cdi, attacker_level, step, cti_effects)
        if self.foothold > 0:
            p *= 1.0 - 0.35 * self.foothold
        if up.gnss_spoofed:
            p *= 0.85
        self._last_delivery = delivery
        return float(np.clip(p, 0.05, 0.95))

    def step(self, action: np.ndarray):
        action = np.asarray(action, dtype=np.float32)
        hop_cost, hop = 0.0, False
        if self.ew_action and action.shape[0] > base.ACTION_DIM:
            hop = (action[base.ACTION_DIM] + 1) / 2 > 0.5 and self.hop_cooldown == 0
            action = action[: base.ACTION_DIM]
        if hop:
            self.channel = int(self.ew_rng.choice([c for c in WIFI_CHANNELS if c != self.channel]))
            self.hop_cooldown, self.reacquire_in, hop_cost = 3, 2, 0.03
        self.hop_cooldown = max(0, self.hop_cooldown - 1)
        if self.reacquire_in > 0:
            self.reacquire_in -= 1
            if self.reacquire_in == 0:
                self.jammer_channel = self.channel        # follower jammer finds the new channel
        self.link = self._link_state(self.step_count + 1)

        # deauth without PMF -> handshake capture -> dictionary PSK -> WLAN foothold
        if self._active(self.step_count + 1) and self.ep["kind"] == "deauth" and not self.pmf_required:
            if not self.handshake and self.ew_rng.random() < 0.9:
                self.handshake = True
            if self.handshake:
                self.foothold = min(1.0, self.foothold + 0.25)

        state, reward, term, trunc, info = super().step(action)
        self.total_cost += hop_cost
        up, down = self.link["up"], self.link["down"]
        pen = 0.0
        if self.ew_reward:
            fs = max(up.gcs_failsafe_p, down.gcs_failsafe_p)
            pen = -20.0 * fs - 10.0 * (not up.gnss_ok) - 5.0 * up.gnss_spoofed - 4.0 * hop_cost
            reward += pen
        info.update({
            "EW/kind": self.ep["kind"], "EW/active": self._active(self.step_count),
            "EW/sinr_up_db": up.sinr_db, "EW/c2_loss_up": up.app_loss, "EW/c2_loss_down": down.app_loss,
            "EW/link_up": up.link_up and down.link_up, "EW/failsafe_p": max(up.gcs_failsafe_p, down.gcs_failsafe_p),
            "EW/gnss_ok": up.gnss_ok, "EW/gnss_spoofed": up.gnss_spoofed, "EW/foothold": self.foothold,
            "EW/mtd_delivery": getattr(self, "_last_delivery", 1.0), "EW/channel": self.channel,
            "EW/hop": hop, "EW/penalty": pen, "EW/distance_m": round(self.link["d"], 1),
        })
        return self._aug(state), float(reward), term, trunc, info

    def _aug(self, state: np.ndarray) -> np.ndarray:
        up, down = self.link["up"], self.link["down"]
        noise = -174 + 10 * math.log10(20e6) + 7
        ew_detected = float(max(up.jam_rx_dbm, down.jam_rx_dbm) > noise + 3 or self.ep["kind"] == "deauth"
                            and self._active(self.step_count))
        extra = np.array([
            np.clip((min(up.sinr_db, down.sinr_db) + 10) / 40, 0, 1),
            max(up.app_loss, down.app_loss),
            float(up.link_up and down.link_up),
            float(up.gnss_ok),
            ew_detected,
        ], dtype=np.float32)
        return np.concatenate([np.asarray(state, dtype=np.float32), extra])


# ---------------------------------------------------------------------- sanity rollout
if __name__ == "__main__":
    from collections import defaultdict
    rows = defaultdict(lambda: defaultdict(list))
    for hop_policy in (False, True):
        env = EWMTDEnvironment(seed=5, max_steps=150, ew_prob=1.0, ew_action=True)
        for ep in range(140):
            env.seeker_level = ep % 5
            s, info = env.reset()
            kind = env.ep["kind"]
            loss, fs, deliv, R = [], [], [], 0.0
            for t in range(150):
                # a fixed mid-intensity MTD policy (shuffle disabled: see seeker_agent_v09.py:793 issue)
                a = np.array([-1, 0.2, 0.2, 0.2, 0.2, 0.0, 0.0, -1], dtype=np.float32)
                a[-1] = 1.0 if (hop_policy and s[-1] > 0.5) else -1.0   # hop when jamming is sensed
                s, r, te, tr, info = env.step(a)
                R += info["EW/penalty"]
                if info["EW/active"]:
                    loss.append(info["EW/c2_loss_up"]); fs.append(info["EW/failsafe_p"]); deliv.append(info["EW/mtd_delivery"])
                if te or tr:
                    break
            d = rows[(kind, hop_policy)]
            d["loss"].append(np.mean(loss) if loss else 0); d["fs"].append(np.mean(fs) if fs else 0)
            d["deliv"].append(np.mean(deliv) if deliv else 1); d["breach"].append(info["breach_occurred"]); d["R"].append(R)
    print(f"{'EW kind':11s} {'hop':>4s} {'n':>3s} {'C2 loss':>8s} {'FS_p':>6s} {'MTD deliv':>9s} {'breach':>7s} {'EW pen':>9s}")
    for (k, h), d in sorted(rows.items()):
        print(f"{k:11s} {str(h):>4s} {len(d['R']):3d} {np.mean(d['loss']):8.3f} {np.mean(d['fs']):6.3f} "
              f"{np.mean(d['deliv']):9.3f} {np.mean(d['breach']):7.2f} {np.mean(d['R']):9.0f}")
