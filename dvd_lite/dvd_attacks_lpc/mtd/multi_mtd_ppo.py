#!/usr/bin/env python3
"""
MTD intensity as resource-constrained optimisation on a drone, solved with multi-constraint Lagrangian PPO.
Everything the environment uses is measured on the testbed; nothing is a hand-set weight.

Problem
  The drone has limited resources: companion-computer (CC) CPU, C2 link capacity, C2 continuity (the autopilot's
  GCS failsafe fires after FS_GCS_TIMEOUT = 5 s of silence), autopilot parameter-write load, and availability
  of the published endpoints to legitimate operator tools.  Every MTD mechanism, at every intensity, consumes
  some of each.  The defender chooses, every second, an intensity level for EVERY mechanism at once:

      max_pi   - P(objective of the running scenario is reached)
      s.t.     E[ mean_t u_k(a_t) ] <= B_k      for each resource k           (soft, Lagrangian)
               c2_gap(a_t) < FS_GCS_TIMEOUT    in flight                      (hard, action mask)

  a_t = (l_1 .. l_M), l_i in LEVELS = {0 (off), 0.5, 0.75, 1.0}; policy = product of independent categoricals,
  so any combination of mechanisms and intensities can be active together (no single choice).
  The Lagrange multiplier lambda_k of resource k is its SHADOW PRICE: how much breach probability one more unit
  of that resource would buy.  Reported per budget setting -> which resource is the binding constraint.

Measured inputs
  results/mtd_resource_costs.json   (mtd_internal/measure_mtd_resources.py)  u_k(m, level) per resource,
                                    minus the no-MTD reference; additive over mechanisms
  results/mtd_effect_matrix.json    (mtd_internal/measure_mtd_effect.py)     P(t achieves | m at level) vs no MTD
  results/cti_scenario_eval/P3_predictions.csv  out-of-fold CTI outputs on real scenario runs (the state)

Intensity -> effect
  Static mechanisms (rate_limit strictness, quarantine, decoy): stop probability measured per level
  ("rate_limit@0.5" rows) where available, else the level-1.0 value.
  Moving mechanisms (address / port / PSK / channel / stream re-randomisation): intensity sets the period
  T(l) = 220 - 200 l seconds.  An attacker that re-discovers the asset every h seconds is stopped only if a move
  happens between its discovery and its use: P = 1 - exp(-h / T(l)).  The scripted DVD attacker never
  re-discovers moved endpoints (its recon covers the published ports only), i.e. h = inf: any activation stops it
  and intensity buys nothing but cost.  --rediscover-s h evaluates attackers that do re-discover.

Budgets B_k are fractions of what every mechanism at full intensity consumes (measured), reported as a grid.

Environment and evaluation details (algorithm review, 2026-12-15)
  - decision after window t acts on window t+1; breach needs every kill-chain step to succeed; a mechanism is
    drawn once per step at the highest level it was used at (no re-draw per level change)
  - resources and C2 gaps are per context (flight / ground); the flight mask uses flight gaps
  - per-step cost u / horizon, so lambda is in breach probability per unit of time-averaged use; dual step does
    not depend on the budget; the reported shadow price is the mean of the last 50 iterations (mean +- CI over seeds)
  - evaluation on held-out runs (30 % per scenario), common random numbers across policies, greedy (deployed)
    and stochastic policy, with per-resource feasibility flags
  - baselines include the best budget-feasible static intensity vector (greedy search on training runs) and the
    CTI threshold rule restricted to that vector

usage (system python with torch):
  multi_mtd_ppo.py --pred P3.csv --effect effect.json --resources resources.json --out DIR
                   [--budgets 0.1,0.25,0.5] [--rediscover-s 60]
"""
import argparse
import json
import math
import random
import re
import sys
import zlib
from pathlib import Path

import numpy as np
import pandas as pd
import torch
import torch.nn as nn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.config import FS_GCS_TIMEOUT_S as FS_GCS_TIMEOUT, LEVELS, MECHS, RESOURCES  # noqa: E402
from tifs.config import MOVING_MECHS as MOVING, NETWORK_MECHS as NETWORK, WIFI_MECHS as WIFI  # noqa: E402
from tifs.config import move_period_s as period  # noqa: E402,F401

M = len(MECHS)
L = len(LEVELS)
LEVELS_A = np.array(LEVELS)


# ----------------------------------------------------------------------------------------- measured model
CONTEXTS = ("flight", "ground")


def load_resources(path):
    """Per context: extra usage per second over that context's no-MTD reference, U[ctx][m, level, k], and the
    worst C2 heartbeat gap with the mechanism at that level, gap[ctx][m, level].  A context that was not measured
    borrows the other one (recorded in `measured_in`)."""
    rows = pd.DataFrame(json.loads(Path(path).read_text())["rows"])
    if MECH_ROWS:
        rows["mech"] = rows["mech"].map(_map_mech)
        rows = rows[rows["mech"].notna()]
    U = {c: np.zeros((M, L, len(RESOURCES))) for c in CONTEXTS}
    gap = {c: np.zeros((M, L)) for c in CONTEXTS}
    have = {c: np.zeros((M, L), dtype=bool) for c in CONTEXTS}
    for ctx in CONTEXTS:
        ref = rows[(rows.mech == "none") & (rows.context == ctx)]
        if ref.empty:
            continue
        r0 = ref[RESOURCES].astype(float).median()
        for i, m in enumerate(MECHS):
            g = rows[(rows.mech == m) & (rows.context == ctx)]
            for j, l in enumerate(LEVELS[1:], start=1):
                gl = g[np.isclose(g.level.astype(float), l)]
                if gl.empty:
                    continue
                U[ctx][i, j] = np.clip(gl[RESOURCES].astype(float).median().values - r0.values, 0, None)
                gap[ctx][i, j] = float(gl["c2_gap_s"].astype(float).max())
                have[ctx][i, j] = True
    for a, b in (("flight", "ground"), ("ground", "flight")):
        fill = ~have[a] & have[b]
        U[a][fill] = U[b][fill]
        gap[a][fill] = gap[b][fill]
    measured_in = {m: {str(l): [c for c in CONTEXTS if have[c][i, j]] for j, l in enumerate(LEVELS)}
                   for i, m in enumerate(MECHS)}
    return U, gap, measured_in


# socket errors that mean "the target the attacker knew is gone": under an active mechanism this is the
# mechanism's effect (moved port -> refused, moved address / rotated key -> no route), not a broken tool
NET_BLOCK = re.compile(r"Connection refused|No route to host|Network is unreachable|Errno 11[013]\b|\(11[013],|"
                       r"\(101,|Connection timed out", re.I)


def effect_row_use(r):
    """'use' | 'blocked' | 'drop' for one effect row (EVAL_CRITERIA §4 rule 3, as amended 2026-12-17 §11.6).
    env errors never ran -> drop.  tool_error whose error is a socket refusal / no-route under an active
    mechanism -> blocked (the technique did not achieve because the mechanism moved its target).  Any other
    tool_error, and a socket error under no MTD, says nothing about the mechanism -> drop."""
    if r.get("superseded") or r.get("achieved") is None:
        return "drop"
    st = r.get("status", "ok")
    if st in ("ok", "attack_timeout"):
        return "use"
    if st == "tool_error" and r.get("mech") != "none":
        lg = r.get("attacker_log") if isinstance(r.get("attacker_log"), dict) else {}
        if NET_BLOCK.search(str(lg.get("error", ""))) or NET_BLOCK.search(str(r.get("err") or "")):
            return "blocked"
    return "drop"


# measured variants of a mechanism (2026-12-24, docs/MTD_MECHANISM_REDESIGN.md): {slot: row name}.  Effect and
# resource rows named after the variant (e.g. ip_shuffle_move@1.0) are used for the slot (ip_shuffle@1.0) and the
# slot's own rows are dropped, so one action slot can be re-measured under a corrected design without changing
# the action space.  Set by --mech-rows.
MECH_ROWS = {}
# effect rows can carry the attacker's recon capability ("capability": "topports" | "fullscan" | ...); rows of
# another capability are dropped, untagged rows are kept (shared).  Set by --effect-capability.
EFFECT_CAPABILITY = None
# effect rows can carry the attacker's standing on the link ("standing": "outsider" | "member"): an allow-listed
# member is not stopped by the source ACL, so rows measured against one standing must not be used for the other.
# Same rule as capability: rows of another standing are dropped, untagged rows are kept.  Set by --effect-standing.
EFFECT_STANDING = None


def _map_mech(name):
    """row mechanism name -> slot name, or None to drop the row (a slot whose rows come from a variant)"""
    base, at, lvl = str(name).partition("@")
    for slot, var in MECH_ROWS.items():
        if base == var:
            return slot + at + lvl
        if base == slot:
            return None
    return name


def _effect_df(path):
    rows = []
    for r in json.loads(Path(path).read_text())["rows"]:
        mech = _map_mech(r["mech"])
        if mech is None:
            continue
        cap = r.get("capability")
        if EFFECT_CAPABILITY is not None and cap is not None and cap != EFFECT_CAPABILITY:
            continue
        st = r.get("standing")
        if EFFECT_STANDING is not None and st is not None and st != EFFECT_STANDING:
            continue
        r = {**r, "mech": mech}
        u = effect_row_use(r)
        if u == "blocked":
            r = {**r, "achieved": False}
        if u != "drop":
            rows.append(r)
    return pd.DataFrame([{"mech": r["mech"], "tech": r["tech"], "ach": float(r["achieved"]),
                          "ctx": r.get("context") or ""} for r in rows])


def load_effect_base_ctx(path):
    """no-MTD success rate per (technique, context), from the 'none' rows that carry a context (effect_v2,
    tools/effect_corrected.py).  E.g. flight_termination succeeds in flight but 0/3 on the ground (disarmed)."""
    df = _effect_df(path)
    nb = df[(df.mech == "none") & (df.ctx != "")]
    return {(t, c): float(g["ach"].mean()) for (t, c), g in nb.groupby(["tech", "ctx"])}


def load_effect(path):
    """stop probability per (mechanism, level, technique) against the no-MTD rate of the cell's own context when
    the matrix has one (else the pooled no-MTD rate); returns (S, pooled no-MTD rate per technique)"""
    df = _effect_df(path)
    base = df[df.mech == "none"].groupby("tech")["ach"].mean()
    bctx = load_effect_base_ctx(path)
    S = {}
    for spec, g in df[df.mech != "none"].groupby("mech"):
        name, _, lvl = spec.partition("@")
        lvl = float(lvl) if lvl else 1.0
        for t, gt in g.groupby("tech"):
            c = gt["ctx"].mode().iloc[0] if (gt["ctx"] != "").any() else ""
            b = bctx.get((t, c), base.get(t, np.nan))
            S[(name, lvl, t)] = float(np.clip(1 - gt["ach"].mean() / b, 0, 1)) if b and b > 0 else 0.0
    return S, base.to_dict()


def missing_effect_cells(S, base, techs, masks, base_ctx=None, top_only=()):
    """(mechanism@level, technique) pairs a policy can choose (allowed by a context mask) whose stop probability
    stop_p() would take as 0 without a measurement: no cell at that level or at 1.0, or no no-MTD rate.  A
    technique whose measured no-MTD rate is 0 never succeeds in the replay (step draw < base), so its cells cannot
    change any outcome and are not listed.  2026-12-23, §17: these must be flagged, not read as 'no effect'."""
    out = set()
    for t in sorted(techs):
        for ctx, mk in masks.items():
            b = (base_ctx or {}).get((t, ctx), base.get(t, np.nan))   # per-context no-MTD rate when measured
            if b == 0:
                continue
            for i, m in enumerate(MECHS):
                top = max([j for j in range(1, L) if mk[i, j]] or [0])
                for j in range(1, L):
                    if not mk[i, j] or (m in top_only and j != top):
                        continue                       # rate action: a mover always runs at its top level
                    lv = LEVELS[j]
                    if not (b > 0) or ((m, lv, t) not in S and (m, 1.0, t) not in S):
                        out.add((f"{m}@{lv:g}", t, "no usable no-MTD rate" if not (b > 0) else "not measured"))
    return sorted(out)


def rp_movers():
    """the mechanisms the rate action moves (rate_policy.MOVING_CANDIDATES), without importing torch here"""
    return ("ip_shuffle", "mav_port_hop", "web_port_hop")


def complete_runs(pred):
    """Replayable runs: every step of the scenario path appears with attack-labelled windows.  A run whose
    final step never shows up cannot be scored for breach and is dropped (listed in the report)."""
    keep, dropped = [], []
    for rid, g in pred.groupby("run_id"):
        g = g.sort_values("w").reset_index(drop=True)
        n = len(g["path"].iloc[0].split(">"))
        att = g[(g["label"] != "benign") & (g["latest_step"] >= 0)]
        if set(att["latest_step"].astype(int)) >= set(range(n)):
            keep.append(g)
        else:
            dropped.append(str(rid))
    return keep, dropped


def split_runs(runs, test_frac=0.3, seed=0, n_folds=0, fold=0):
    """Held-out evaluation: per scenario, a fixed share of the runs is never seen in training.
    n_folds > 0 (cross-fitting, EVAL_CRITERIA §2): per (scenario, context) stratum the runs are shuffled with `seed`
    and dealt round-robin into n_folds folds; fold `fold` is the test set.  Running every fold puts every measured
    run (flight trajectory) in a test set exactly once, so the held-out evaluation covers all trajectories."""
    rng = random.Random(seed)
    by = {}
    for g in runs:
        key = (run_scenario(g), str(g["context"].iloc[0])) if n_folds else run_scenario(g)
        by.setdefault(key, []).append(g)
    tr, te = [], []
    for s in sorted(by):
        rs = sorted(by[s], key=lambda g: str(g["run_id"].iloc[0]))
        rng.shuffle(rs)
        if n_folds:
            off = rng.randrange(n_folds)              # strata with fewer runs than folds do not all land in fold 0
            for j, g in enumerate(rs):
                (te if (j + off) % n_folds == fold else tr).append(g)
            continue
        n_te = int(round(test_frac * len(rs))) if len(rs) >= 3 else 0
        te += rs[:n_te]
        tr += rs[n_te:]
    return tr, (te or tr)


def run_key(g):
    """stable integer id of a run (common random numbers are keyed by run, not by its position in a list)"""
    return zlib.crc32(str(g["run_id"].iloc[0]).encode())


class TraceEnv:
    """Replays the CTI outputs of measured scenario runs.  The decision taken after window t (from the CTI
    output of window t) acts on window t+1 (one decision period of delay, as in the closed loop)."""

    def __init__(self, pred, S, base, U, gap, rediscover_s=None, seed=0):
        self.rng = random.Random(seed)
        self.S, self.base, self.U, self.gap, self.h = S, base, U, gap, rediscover_s
        self.stop_rule = "until_end"
        self.reward_kind = "breach"          # breach: -1 at a breached end; R: the episode's resilience index
        self.pt = sorted(c for c in pred if c.startswith("pt_"))
        self.ps = sorted(c for c in pred if c.startswith("ps_"))
        self.pn = sorted(c for c in pred if c.startswith("pn_"))
        self.all_runs, self.dropped = complete_runs(pred)
        self.train_runs, self.test_runs = split_runs(self.all_runs, seed=seed)
        self.runs = self.train_runs                       # episodes are drawn from these
        self.obs_dim = len(self.pt) + len(self.ps) + len(self.pn) + 1 + M
        # all mechanisms at their largest measured use, per resource (the larger of the two contexts).  Until
        # 2026-12-18 this took the use at level 1.0; a resource measured above zero only at an intermediate level
        # (e2e_20261217: legit_unavail 0.02 at web_port_hop 0.75, 0 at 1.0) then had a 1e-9 scale, and its use
        # became ~1e7 times the budget (EVAL_CRITERIA §11.8).  Identical whenever use does not fall with level.
        self.scale = np.maximum(np.maximum(U["flight"].max(1).sum(0), U["ground"].max(1).sum(0)), 1e-9)
        self._cache = {}
        self._masks = {"flight": self.mask(True), "ground": self.mask(False)}
        self.timing = None                   # timing-race model of the endpoint-moving mechanisms (load_timing)
        # attacker-level comparison (2026-12-17 15:10, OVERNIGHT_LOG): obs_mask "cti" replaces the CTI part of the
        # observation by zeros (PPO without CTI); profile "A2" = adaptive attacker that retries a blocked step
        # (see _retry_ok).  Defaults reproduce the earlier behaviour exactly.
        self.obs_mask = None
        self.profile, self.retries = "A1", 2
        # review 2026-12-23: before this, A2 never retried a base failure (breach too low for every arm);
        # --legacy-a2-base restores the registered behaviour for reproduction
        self.retry_base_failures = True
        self.forced = None                   # --force-on: minimum level per mechanism in every arm (None: none)
        self.crn, self._draw = None, {}
        # simulator-testbed fidelity options (2026-12-20, docs/SIM_FIDELITY_FIXES.md).  Defaults reproduce every
        # registered number; each option corrects one structural difference found in docs/SIM_REAL_GAP_A2.md.
        #   breach_rule  "all_steps": breach iff every kill-chain step succeeded (registered simulator rule);
        #                "last_step": breach iff the final step succeeded, the attacker going on after a failed step
        #                (the testbed rule: tifs/scenario_runner.run_steps never stops the chain, EVAL_CRITERIA §12)
        #   decoy_model  "independent": the effect-matrix stop of mav_decoy applies whatever else is on;
        #                "needs_default_port": mav_decoy only redirects the default MAVLink port
        #                (mtd_internal/multi_mtd.py, REDIRECT --dport MAV_PORT), so it has no contact with a MAVLink
        #                step during which mav_port_hop was on (the attacker then uses a hopped port)
        #   ambiguity    None, or the endpoint-identification model fitted by tools/fit_endpoint_ambiguity.py:
        #                {"q_misid": P(a scan with both port hops on returns the web hop port as MAVLink),
        #                 "p_web_relearn": P(a scan lets the attacker learn a moved web port)}
        self.breach_rule = "all_steps"
        self.decoy_model = "independent"
        self.ambiguity = None
        # attack-surface / reconnaissance profile (2026-12-23, tifs/attack_surface.py, docs/ATTACK_SURFACE_MODEL.md):
        # None = the registered attacker.  A profile fixes how the attacker learns the endpoints (active scan with a
        # port range and fingerprint identification, or passive capture with a measured observe delay), what it
        # knows before any recon (published default endpoints), whether a re-scan must find the moved endpoint, and
        # whether the CTI sees the recon windows.
        self.surface = None
        # mixed attacker population (--attack-surface-mix): per-type surface, timing and effect rows; None = one type
        self.types, self.mix_w, self.typed, self.type_rep, self.atype = None, None, False, {}, None

    # --------------------------------------------------------------- common random numbers (2026-12-17)
    # Every random decision of an episode is a uniform draw named by (site, step k, mechanism i, retry r).  In
    # evaluation self.crn = (eval seed, run key, rep) and the draw is a pure function of (crn, name): two policies
    # on the same (run, rep) see the same attacker base success, the same per-(step, mechanism) stop draw, the same
    # phases and the same retries, whatever order they consume them in (EXPERIMENT_AUDIT finding 2).  One draw per
    # name per episode: a mechanism raised from p0 to p stops the step iff u < p, the same law as the old
    # conditional redraw.  In training (crn None) the names are drawn from self.rng.
    U_BASE, U_STOP, U_RETRY, U_PHASE, U_LEARN, U_RX, U_AMB, U_WEB, U_AMB_RECON = 1, 2, 3, 4, 5, 6, 7, 8, 9
    U_RELEARN, U_D, U_RX_RETRY = 10, 11, 12         # attack-surface profile only
    U_MOVE, U_EXPO = 13, 14                         # move-rate policy only (mtd/rate_policy.py)
    U_RELEARN_S = 15                                # measured per-mechanism relearn time (timing "relearn_s")
    U_DITHER = 16                                   # continuous static intensity: time-sharing draw (rate_policy)
    U_TYPE, U_RDIRECT, U_RDIRECT_RETRY = 17, 18, 19  # mixed population: attacker type; measured recon duration

    def _u(self, *name):
        v = self._draw.get(name)
        if v is None:
            v = (float(np.random.default_rng([*self.crn, *name]).random()) if self.crn is not None
                 else self.rng.random())
            self._draw[name] = v
        return v

    # --------------------------------------------------------------- adaptive attacker A2 (2026-12-17)
    def _retry_ok(self, i=None, k=None, tech=None, p=None):
        """A2: after a blocked step the attacker tries again, up to self.retries times.  A step blocked by an
        endpoint move (timing race): it re-runs its recon (scanner: connection (1 - a) x recon duration after the
        new sight; observer: follows the traffic, retry after the observe delay D) and the retry fails again iff the
        mechanism moves within that gap: P = min(1, gap / T) at the level in force now.  A step blocked by another
        mechanism (effect matrix, stop probability p): each retry is stopped again independently with p.  The
        retries are assumed to fit in the recorded step (the replay does not lengthen the run).  A1: no retry."""
        if self.profile == "A1":
            return False
        if p is None and self.ambiguity is not None and MECHS[i] == "web_port_hop" and self.endpoint(tech) == "web":
            # the attacker's endpoint rule accepts the web UI only on its published port (tifs/testbed.py
            # learned_endpoints): a re-scan finds the moved web port only with the fitted p_web_relearn (per scan),
            # and the retry must still win the timing race
            # Each retry is a full re-scan (scenario_runner.run_steps re-runs recon_scan), which also replaces the
            # MAVLink identification: update amb_ident with the same rule as _ambiguity_stop.
            pw, p_t = float(self.ambiguity["p_web_relearn"]), self._timing_retry_fail_p(i)
            q = float(self.ambiguity["q_misid"])
            both_now = bool(self.lv[MECHS.index("mav_port_hop")] > 0 and self.lv[MECHS.index("web_port_hop")] > 0)
            for r in range(self.retries):
                self.amb_ident = (self._u(self.U_AMB, k, r + 1) >= q) if both_now else True
                if self._u(self.U_WEB, k, r) < pw and self._u(self.U_RETRY, k, i, r) >= p_t:
                    return True
            return False
        if p is None:
            p = self._timing_retry_fail_p(i)
            if self.surface is not None and self.surface.get("retry_relearn"):
                # the re-scan rescues the step only if it finds the moved endpoint (P(learn) at the re-scan's
                # port range) AND the retry wins the timing race
                pr = self.timing.get("p_learn_retry", {}).get(MECHS[i], 1.0)
                return any(self._u(self.U_RELEARN, k, i, r) < pr and self._u(self.U_RETRY, k, i, r) >= p
                           for r in range(self.retries))
        return any(self._u(self.U_RETRY, k, i, r) >= p for r in range(self.retries))

    def _timing_retry_fail_p(self, i):
        """timing race: P(a retry after a re-scan meets a moved endpoint again) = P(move within the retry gap)"""
        return self._p_move_within(i, self._retry_gap(i))

    def _retry_gap(self, i):
        """seconds between the attacker's new sight of the endpoint (re-scan / observation) and its retry"""
        D = self._D()
        if D is not None:
            gap = D
        elif MECHS[i] in getattr(self, "_relearn_ep", {}):
            gap = self._relearn_ep[MECHS[i]]
        else:
            rt = self._recon_times()
            a = self.timing["a"]["address" if MECHS[i] == "ip_shuffle" else "port"]
            if self.surface is not None and rt is None:
                rt = (0.0, self._recon_median)        # no recon in the run: the re-scan takes a median recon
            extra = self.recon_extra_retry if self.surface is not None else self.recon_extra
            gap = (1 - a) * ((rt[1] - rt[0]) + extra) if rt else 0.0
        return gap

    # --------------------------------------------------------------- timing race (2026-12-17)
    # Endpoint-moving mechanisms defeat this attacker by making its recon knowledge stale: it learns the CC address
    # and ports once, in recon, and uses them in every later step (scenario_runner.run_steps).  A step's connection
    # fails iff the mechanism moved the endpoint between the attacker's sight of it and the connection.  Moves happen
    # at switch-on (apply) and every T = period(level) after; with a uniform phase, the time from the sight to the
    # next move is u*T, u ~ U(0, 1), drawn once per episode (staleness only grows, so the later steps are nested).
    # Sight time = recon start + a * recon duration, a fitted on the measured timing race (fit_timing.py):
    # address (ip_shuffle) early in the recon, port (port hops) at its end.
    ENDPOINT_MOVING = {"ip_shuffle": ("router", "web"), "mav_port_hop": ("router",), "web_port_hop": ("web",)}
    WEB_TECHS = {"cc_bruteforce"}

    def endpoint(self, tech):
        return None if tech == "recon_scan" else ("web" if tech in self.WEB_TECHS else "router")

    def timing_stale(self, i, k, tech):
        """deterministic given the episode's phase draw: True if mechanism i (in force now, at step k's first
        window) has made the attacker's endpoint knowledge for this technique stale"""
        m = MECHS[i]
        rt = self._recon_times()
        if self.endpoint(tech) not in self.ENDPOINT_MOVING[m]:
            return False
        if rt is None and not (self.surface is not None and self.surface.get("prior_default_endpoints")):
            return False
        if self.on_since[i] is None:
            return False
        D = self._D()
        if D is not None:
            # member that observes the GCS <-> CC traffic (PSK holder on the same BSS): its port knowledge follows
            # the GCS with delay D; the old port keeps working for the overlap O after a move, so a connection
            # fails iff the latest move is at least O and less than D seconds old
            O = self.timing.get("overlap_s", 0.0)
            return O <= self._time_since_move(i) < D
        a = self.timing["a"]["address" if m == "ip_shuffle" else "port"]
        # full-scan attacker: its recon is longer by x (measured, drawn per episode); every later step is shifted by
        # x too, so in trace time the sight moves to rs + a (re + x - rs) - x
        x = self.recon_extra
        # no recon in the run (attack-surface profile): the attacker uses the published default endpoints, known
        # before the episode, so any mechanism in force has moved them
        sight = rt[0] + a * (rt[1] + x - rt[0]) - x if rt is not None else -1e9
        if self.on_since[i] > sight and (self.timing.get("move_model", "slot") == "apply" or not self._on_at(i, sight)):
            # switched on after a sight of the published endpoint: the apply moved it.  move_model "slot"
            # (2026-12-17): the hop schedule (tifs/hop.py) draws the port from the time slot only, so a mechanism
            # that was on at the sight and is switched off and on again serves the same slot port - re-activation
            # is not a move.  "apply" (sweeps before 2026-12-17 14:30) counted every re-activation as a move, which
            # a stochastic policy that flickers the hops exploited in training (and its decoded policy cannot).
            return True
        if self._moved_since(i, sight):                  # a move event after the sight (rate policy)
            return True
        if not self.learned[i]:                          # in force through the recon, which missed the moved endpoint
            return True
        return self._schedule_moved(i, sight)

    # hooks for the move-rate action space (mtd/rate_policy.py); the defaults are the registered level-vector model
    # with its random-phase periodic schedule
    def _T(self, i):
        """re-randomisation period in force for mechanism i"""
        return period(LEVELS[self.lv[i]])

    def _p_move_within(self, i, gap):
        """P(the schedule of mechanism i moves within `gap` seconds): random-phase periodic, min(1, gap / T)"""
        return min(1.0, gap / self._T(i))

    def _schedule_moved(self, i, sight):
        """has the schedule moved mechanism i between the sight and now (episode phase draw, periodic)"""
        return (self._w[self.t] - sight) >= self.phase[i] * self._T(i)

    def _time_since_move(self, i):
        """seconds since the latest move of mechanism i (periodic schedule from switch-on, phase drawn per episode)"""
        T = self._T(i)
        age_on = self._w[self.t] - self.on_since[i]
        return age_on if age_on < self.phase[i] * T else (age_on - self.phase[i] * T) % T

    def _use(self, lv):
        return self.U[self.ctx][np.arange(M), lv].sum(0) / self.scale    # resource use, fraction of the maximum

    def _on_window(self, lv):
        """called once per window after the on/off bookkeeping, before the attack step is scored"""

    def _moved_since(self, i, s):
        """an explicit move of mechanism i after trace time s and in force now"""
        return False

    def _last_move(self, i):
        """trace time of the latest explicit move of mechanism i in force now, or None"""
        return None

    def _recon_times(self):
        return self.timing["recon"].get(str(self.g["run_id"].iloc[0]))

    def _D(self):
        """observe delay of an observing attacker: drawn per episode from the measured samples (attack-surface
        profile) or the fixed --observe-delay"""
        return self._D_ep if getattr(self, "_D_ep", None) is not None else self.timing.get("observe_delay_s")

    def _no_decoy_contact(self, i, k, tech):
        """decoy_model 'needs_default_port': the decoy redirects only the default MAVLink port, so it cannot stop
        a MAVLink step during which mav_port_hop was on (closed loop 2: 0 of 280 runs deceived with both on)"""
        return (self.decoy_model == "needs_default_port" and MECHS[i] == "mav_decoy"
                and self.endpoint(tech) == "router" and self.hop_seen.get(k, False))

    def _ambiguity_stop(self, k, tech, lv):
        """endpoint ambiguity (closed loop 2, docs/SIM_REAL_GAP_A2.md §1.3): with both port hops on, the attacker
        sees two unknown high ports and its rule (tifs/testbed.py unknown_mav_port: the lowest) takes the web hop
        port for MAVLink with probability q per SCAN.  As in the testbed (scenario_runner.run_steps carries `known`
        across steps and changes it only after a recon), the identification is drawn only at a scan and persists
        until the next one: the episode's recon (first MAVLink step with both hops on) and every A2 re-scan.
        Attempt j (0 = first, j >= 1 = retry after a re-scan) reaches the real endpoint iff the identification in
        force is right AND the port is not stale (first attempt: timing_stale; retry j: the same U_RETRY(k, i, j-1)
        draw as _retry_ok), decided jointly per attempt; the timing branch of step() then skips mav_port_hop for
        this step (amb_done).  Only with the timing model and stop_rule first_contact (checked in main): the
        timing race is a first-contact model, and an until_end step would need the decision deferred."""
        if self.ambiguity is None or self.timing is None or self.endpoint(tech) != "router":
            return
        if self.timing.get("observe_delay_s") is not None:
            return                           # an observer learns the real port from the GCS traffic: no scan rule
        q = float(self.ambiguity["q_misid"])
        ih = MECHS.index("mav_port_hop")
        both_now = bool(lv[ih] > 0 and lv[MECHS.index("web_port_hop")] > 0)   # what a NEW scan would see
        n_retry = 0 if self.profile == "A1" else self.retries
        timed = "mav_port_hop" in self.timing.get("moving", self.ENDPOINT_MOVING)
        p_t = self._timing_retry_fail_p(ih) if timed else 0.0
        if self.amb_ident is None:            # the scan before the step: the episode's recon
            # the recon saw two unknown high ports only if both hops were on at its sight of the ports (same sight
            # time as timing_stale); otherwise it identified MAVLink correctly and the later web hop changes nothing
            rt = self.timing["recon"].get(str(self.g["run_id"].iloc[0]))
            if rt is not None:
                x = self.recon_extra
                sight = rt[0] + self.timing["a"]["port"] * (rt[1] + x - rt[0]) - x
                both = self._on_at(ih, sight) and self._on_at(MECHS.index("web_port_hop"), sight)
            else:
                both = both_now
            if not both and not both_now:
                return                       # nothing ambiguous so far: plain timing race
            self.amb_ident = (self._u(self.U_AMB_RECON) >= q) if both else True
        if self.amb_ident and not both_now:
            return                           # correct identification and no new ambiguity: plain timing race
        # a wrong identification is kept until a re-scan replaces it, whatever the hops do meanwhile
        ok = False
        for j in range(n_retry + 1):
            if j == 0:
                stale = timed and self.timing_stale(ih, k, tech)
            else:
                # re-scan: new identification, ambiguous only if both hops are on now
                self.amb_ident = (self._u(self.U_AMB, k, j) >= q) if both_now else True
                stale = timed and self._u(self.U_RETRY, k, ih, j - 1) < p_t
            if self.amb_ident and not stale:
                ok = True
                break
        self.amb_first_ok = ok and j == 0    # decided without a retry (for instrumentation)
        self.amb_done.add(k)
        if not ok:
            self.alive[k] = False

    def _on_at(self, i, s):
        """was mechanism i on at trace time s (from the on/off transitions of this episode)"""
        st = False
        for w, on in self.on_hist[i]:
            if w > s:
                break
            st = on
        return st

    def _base(self, tech):
        """no-MTD success rate of a step: per (technique, context) when the effect matrix measured it, else pooled"""
        return getattr(self, "base_ctx", {}).get((tech, self.ctx), self.base.get(tech, 1.0))

    def stop_p(self, m, l, t):
        if (m, l, t) in self.S:
            p = self.S[(m, l, t)]
        else:
            p = self.S.get((m, 1.0, t), 0.0)
        if m in MOVING and self.h is not None:
            p *= 1 - math.exp(-self.h / period(l))
        return p

    def mean_stop(self, i, j):
        """mean stop probability of mechanism i at level index j over the techniques of the current kill chain"""
        if j <= 0:
            return 0.0
        return float(np.mean([self.stop_p(MECHS[i], LEVELS[j], t) for t in self.path]))

    def mask(self, flight):
        """allowed levels per mechanism: in flight, no Wi-Fi mechanism and no level whose C2 gap, measured in
        flight, reaches the failsafe timeout"""
        mk = np.ones((M, L), dtype=bool)
        lm = getattr(self, "level_measured", None)     # --unmeasured-levels mask: only levels with effect rows
        if lm is not None:
            mk[:, 1:] &= lm[:, 1:]
        for i, m in enumerate(MECHS):                  # ablation: mechanisms removed from the catalogue
            if m in getattr(self, "exclude", ()):
                mk[i, 1:] = False
        if flight:
            for i, m in enumerate(MECHS):
                for j in range(1, L):
                    if m in WIFI or self.gap["flight"][i, j] >= FS_GCS_TIMEOUT:
                        mk[i, j] = False
        return mk

    def set_type(self, name):
        """switch the episode's attacker type (mixed population): its surface, timing race and effect rows"""
        t = self.types[name]
        self.atype = name
        self.surface, self.timing, self.S, self.base, self.base_ctx = (t["surface"], t["timing"], t["S"], t["base"],
                                                                       t["base_ctx"])

    def _draw_type(self):
        """attacker type of an untyped episode: a common-random-number draw against the mix weights"""
        u, c = self._u(self.U_TYPE), 0.0
        for name, w in self.mix_w:
            c += w
            if u < c:
                return name
        return self.mix_w[-1][0]

    def reset(self, run=None):
        if run is None and self.types and self.typed:
            # typed traces: draw the type from the mix weights, then one of its training runs
            u, c, name = self.rng.random(), 0.0, self.mix_w[-1][0]
            for nm, w in self.mix_w:
                c += w
                if u < c:
                    name = nm
                    break
            pool = [g for g in self.runs if str(g["attacker_type"].iloc[0]) == name] or self.runs
            run = pool[self.rng.randrange(len(pool))]
        self.g = self.runs[self.rng.randrange(len(self.runs))] if run is None else run
        self.t, self.lv = 0, np.zeros(M, dtype=int)
        self.path = self.g["path"].iloc[0].split(">")
        self.ctx = "flight" if self.g["context"].iloc[0] == "flight" else "ground"
        self.flight = float(self.ctx == "flight")
        self.horizon = len(self.g) - 1                    # decisions per episode (the last window has no successor)
        key = id(self.g)
        if key not in self._cache:                        # numpy views of the run (pandas row access is slow)
            self._cache[key] = (self.g[self.pt + self.ps + self.pn].to_numpy(np.float32),
                                self.g["label"].to_numpy(), self.g["latest_step"].astype(int).to_numpy(),
                                self.g["w"].to_numpy(float))
        self._X, self._lab, self._ks, self._w = self._cache[key]
        if self.surface is not None:
            b = self._lab == "benign"
            self._Xb = self._X[b].mean(0) if b.any() else np.zeros_like(self._X[0])
        self._mk = self._masks[self.ctx]
        # alive[k]: step k of the kill chain still succeeds; drawn[k][i]: stop probability of mechanism i already
        # applied to step k (one draw per mechanism per step, at the highest level it was used at)
        self.alive, self.drawn = {}, {}
        self.run, self.tech_k = {}, {}       # until_end: level each mechanism has held without a break, per step
        self.on_since = [None] * M           # window from which each mechanism has been on without a break
        self.on_hist = [[] for _ in range(M)]  # (window, on) at every on/off transition
        self._draw = {}
        if self.types:
            self.set_type(str(self.g["attacker_type"].iloc[0]) if self.typed else self._draw_type())
        self.phase = [self._u(self.U_PHASE, i) for i in range(M)] if self.timing else None
        if self.timing:
            pl = self.timing["p_learn_used"]
            self.learned = [self._u(self.U_LEARN, i) < pl.get(m, 1.0) for i, m in enumerate(MECHS)]
            if self.ambiguity is not None:            # same rule as the retry (see _retry_ok)
                iw = MECHS.index("web_port_hop")
                self.learned[iw] = self._u(self.U_LEARN, iw) < float(self.ambiguity["p_web_relearn"])
            ex = self.timing.get("recon_extra_samples") or [0.0]
            self.recon_extra = ex[min(len(ex) - 1, int(self._u(self.U_RX) * len(ex)))]
            self._D_ep = None
            # measured time to relearn a moved endpoint, per mechanism (e.g. the /24 alias sweep for ip_shuffle,
            # MTD_MECHANISM_REDESIGN §4 M3): replaces the port re-scan in the retry gap of that mechanism
            self._relearn_ep = {}
            for j, (m, d) in enumerate(sorted((self.timing.get("relearn_s") or {}).items())):
                smp = d["samples"] if isinstance(d, dict) else d
                if smp:
                    self._relearn_ep[m] = float(smp[min(len(smp) - 1, int(self._u(self.U_RELEARN_S, j) * len(smp)))])
            if self.surface is not None:
                exr = self.timing.get("recon_extra_retry_samples") or [0.0]
                self.recon_extra_retry = exr[min(len(exr) - 1, int(self._u(self.U_RX_RETRY) * len(exr)))]
                ds = self.timing.get("observe_delay_samples")
                if ds:
                    self._D_ep = float(ds[min(len(ds) - 1, int(self._u(self.U_D) * len(ds)))])
                durs = [b - a for a, b in self.timing["recon"].values()] or [0.0]
                self._recon_median = float(np.median(durs))
                dr = self.timing.get("recon_direct_samples")
                if dr:
                    # measured duration of this attacker's own scan: the recorded recon window is replaced by it
                    # (the extra is the difference, negative for a scan shorter than the recorded one)
                    rt = self._recon_times()
                    rd = (rt[1] - rt[0]) if rt else self._recon_median
                    pick = lambda u: float(dr[min(len(dr) - 1, int(u * len(dr)))])      # noqa: E731
                    self.recon_extra = pick(self._u(self.U_RDIRECT)) - rd
                    self.recon_extra_retry = pick(self._u(self.U_RDIRECT_RETRY)) - rd
        self.hop_seen = {}                   # step k -> mav_port_hop was on in some window of the step
        self.amb_done = set()                # steps whose port-hop outcome _ambiguity_stop decided
        self.amb_ident = None                # last scan's MAVLink identification: None (no scan yet), True, False
        return self._obs()

    def _obs(self):
        X = self._X[self.t]
        if (self.surface is not None and self.surface.get("cti_during_recon") == "invisible"
                and self._lab[self.t] == "recon_scan"):
            # passive recon sends nothing to the monitored segment: the CTI sees what it sees on a benign window
            X = self._Xb
        if self.obs_mask == "cti":
            X = np.zeros_like(X)
        return np.concatenate([X, [self.flight], LEVELS_A[self.lv]]).astype(np.float32)

    def step(self, lv):
        lv = np.where(self._mk[np.arange(M), lv], lv, 0)
        if self.forced is not None:                        # --force-on: a posture every arm has (e.g. the ACL)
            lv = np.maximum(lv, np.where(self._mk[np.arange(M), self.forced], self.forced, 0))
        self.lv = lv
        use = self._use(lv)
        self.t += 1                                        # the action acts on the NEXT window
        for i in range(M):
            if lv[i] == 0:
                if self.on_since[i] is not None:
                    self.on_hist[i].append((self._w[self.t], False))
                self.on_since[i] = None
            elif self.on_since[i] is None:
                self.on_since[i] = self._w[self.t]
                self.on_hist[i].append((self._w[self.t], True))
        self._on_window(lv)
        tech, k = self._lab[self.t], int(self._ks[self.t])
        self._tech_now, self._k_now = tech, k
        if tech != "benign" and k >= 0:
            first = k not in self.alive
            if first:
                self.alive[k] = self._u(self.U_BASE, k) < self._base(tech)
                if not self.alive[k] and self.profile != "A1" and self.retry_base_failures:
                    # A2 retries a step that failed on its own too (no mechanism involved), as the testbed attacker
                    # (scenario_runner.run_steps) and ProfileEnv do; each retry succeeds with the no-MTD rate
                    self.alive[k] = any(self._u(self.U_BASE, k, r + 1) < self._base(tech)
                                        for r in range(self.retries))
                self.drawn[k] = np.zeros(M)
                self.run[k], self.tech_k[k] = np.zeros(M, dtype=int), tech
            i_hop = MECHS.index("mav_port_hop")
            self.hop_seen[k] = self.hop_seen.get(k, False) or bool(lv[i_hop] > 0)
            if first and self.alive[k]:
                self._ambiguity_stop(k, tech, lv)
            # stop rules (2026-12-17):
            #   until_end (default): a mechanism counts if it stays on without a break from some window of the step
            #     to the step's last window, at the lowest level of that stretch; drawn when the episode ends.
            #     Reactive switching (on after detection, kept on) is credited; flickering is not.
            #   first_contact: only mechanisms in force at the step's first attack window (what the effect matrix
            #     measures: the mechanism is applied before the technique starts); pessimistic for reactive rules.
            #   any_window (runs before 2026-12-17): one window anywhere in the step earns the full stop
            #     probability, which a policy that flickers mechanisms exploits.
            if self.stop_rule == "until_end":
                r = self.run[k]
                self.run[k] = np.where(lv > 0, np.where(r > 0, np.minimum(r, lv), lv), 0)
            for i in (np.flatnonzero(lv > 0) if self.stop_rule == "any_window" or
                      (first and self.stop_rule == "first_contact") else []):
                if self._no_decoy_contact(i, k, tech):
                    continue
                if self.timing and MECHS[i] in self.timing.get("moving", self.ENDPOINT_MOVING) and tech != "recon_scan":
                    # timing-race model replaces the effect-matrix draw for this mechanism (first contact only)
                    if k in self.amb_done and MECHS[i] == "mav_port_hop":
                        continue
                    if first and self.alive[k] and self.timing_stale(i, k, tech) and not self._retry_ok(i, k, tech):
                        self.alive[k] = False
                    continue
                p = self.stop_p(MECHS[i], LEVELS[lv[i]], tech)
                p0 = self.drawn[k][i]
                if p > p0:
                    # stopped at the highest level used with probability p overall: one draw u per (step, mechanism)
                    if self.alive[k] and self._u(self.U_STOP, k, i) < p and not self._retry_ok(i=i, k=k, p=p):
                        self.alive[k] = False
                    self.drawn[k][i] = p
        done = self.t >= self.horizon
        if done and self.stop_rule == "until_end":
            for k in sorted(self.run):
                for i in np.flatnonzero(self.run[k] > 0):
                    if self._no_decoy_contact(i, k, self.tech_k[k]):
                        continue
                    if self.alive[k] and self._u(self.U_STOP, k, i) < self.stop_p(MECHS[i], LEVELS[self.run[k][i]], self.tech_k[k]):
                        self.alive[k] = False
        # kill chain: the objective is reached only if every step succeeded
        if self.breach_rule == "last_step":
            # testbed rule: the effect of the final step decides; earlier failed steps do not end the attack
            breach = float(self.alive.get(len(self.path) - 1, False)) if done else 0.0
        else:
            breach = float(len(self.alive) == len(self.path) and all(self.alive.values())) if done else 0.0
        if self.reward_kind == "R":
            # reward = the resilience index R of the episode (same definition as evaluate()), paid at the end:
            # mean over the attack horizon of Q(t) = (1 - legit unavailable) x [objective not yet reached]
            if self.t == 1:
                self._q, self._t_att, self._t_last = [], None, None
            if tech != "benign" and self._t_att is None:
                self._t_att = self.t
            if self._t_last is None and k == len(self.path) - 1:
                self._t_last = self.t
            if self._t_att is not None:
                li = RESOURCES.index("legit_unavail")     # raw fraction, not normalised by env.scale (review)
                self._q.append(1.0 - min(1.0, float(use[li] * self.scale[li])))
            rew = 0.0
            if done:
                q = np.array(self._q) if self._q else np.ones(1)
                if breach and self._t_last is not None and self._t_att is not None:
                    q[max(0, self._t_last - self._t_att):] = 0.0
                rew = float(q.mean())
            return (None if done else self._obs()), rew, use, done, {"breach": breach}
        return (None if done else self._obs()), -breach, use, done, {"breach": breach}


# ----------------------------------------------------------------------------------------- policy
class Net(nn.Module):
    def __init__(self, d, K, h=128):
        super().__init__()
        self.body = nn.Sequential(nn.Linear(d, h), nn.Tanh(), nn.Linear(h, h), nn.Tanh())
        self.pi, self.v, self.vc = nn.Linear(h, M * L), nn.Linear(h, 1), nn.Linear(h, K)

    def forward(self, x):
        z = self.body(x)
        return self.pi(z).view(*x.shape[:-1], M, L), self.v(z).squeeze(-1), self.vc(z)


def gae(rew, val, done, gamma=0.995, lam=0.95):
    adv, last = np.zeros_like(rew), np.zeros_like(rew[0])
    for t in reversed(range(len(rew))):
        nv = 0.0 if done[t] else val[t + 1]
        delta = rew[t] + gamma * nv - val[t]
        last = delta + gamma * lam * (0.0 if done[t] else last)
        adv[t] = last
    return adv, adv + val[:len(rew)]


def train(env, budgets, iters=300, eps_per_iter=16, seed=0, lr=3e-4, eta=2.0, avg_last=50, warm=None, warm_bias=3.0,
          use_price=0.0, dual_det_every=0, gamma=0.995):
    """Returns the net, the per-iteration history and the shadow prices averaged over the last `avg_last`
    iterations (the last iterate of a dual ascent oscillates).  warm: level indices per mechanism (the best
    budget-feasible static vector); the policy head's bias then starts at +warm_bias on those levels, so the
    initial policy is close to that static policy and PPO starts from it instead of from uniform.
    use_price: a fixed price per unit of (fraction of max) use of every resource, added to the dual prices.  Without
    it a slack budget has price 0 and resources are free, so the policy has no reason to keep anything off (at
    budget 1.0 every seed held legit unavailability at ~1.0); the static baseline stops raising mechanisms once
    breach stops falling, i.e. it prefers less use at equal breach, and the price gives PPO the same preference."""
    torch.manual_seed(seed)
    K = len(RESOURCES)
    net = Net(env.obs_dim, K)
    if warm is not None:
        with torch.no_grad():
            b = torch.zeros(M, L)
            b[np.arange(M), np.asarray(warm)] = warm_bias
            net.pi.bias.copy_(b.view(-1))
    opt = torch.optim.Adam(net.parameters(), lr=lr)
    lam, hist, lam_hist = np.zeros(K), [], []
    for it in range(iters):
        O, A, LP, R, C, D, MK = [], [], [], [], [], [], []
        br, use_ep = [], []
        for _ in range(eps_per_iter):
            o, done, u_sum, n = env.reset(), False, np.zeros(K), 0
            mk = torch.as_tensor(env.mask(env.flight))
            while not done:
                with torch.no_grad():
                    logit, _, _ = net(torch.as_tensor(o))
                    dist = torch.distributions.Categorical(logits=logit.masked_fill(~mk, -1e9))
                    a = dist.sample()
                o2, r, u, done, info = env.step(a.numpy())
                O.append(o); A.append(a.numpy()); LP.append(float(dist.log_prob(a).sum())); MK.append(mk.numpy())
                # per-step cost u / horizon: its episode sum is the time-averaged use, the quantity the budget
                # bounds, so lambda is in breach-probability per unit of (fraction of max) resource use
                R.append(r); C.append(u / env.horizon); D.append(done)
                u_sum += u; n += 1
                o = o2
            br.append(info["breach"]); use_ep.append(u_sum / n)
        O, A, LP, MKt = (torch.as_tensor(np.array(O)), torch.as_tensor(np.array(A)), torch.as_tensor(LP),
                         torch.as_tensor(np.array(MK)))
        R, C, D = np.array(R, dtype=np.float32), np.array(C, dtype=np.float32), np.array(D)
        with torch.no_grad():
            _, V, VC = net(O)
        V = np.append(V.numpy(), 0)
        VC = np.vstack([VC.numpy(), np.zeros(K)])
        adv_r, ret_r = gae(R, V, D, gamma=gamma)
        adv_c, ret_c = gae(C, VC, D, gamma=gamma)
        use = np.mean(use_ep, 0)
        if dual_det_every and it % dual_det_every == 0:
            # constraint on the DEPLOYED (decoded, deterministic) policy: measure its use on training episodes
            # and let the dual ascent see the larger of the two uses (2026-12-17)
            st = env.rng.getstate()
            pol = net_policy(net, True)
            ud = []
            for _ in range(eps_per_iter):
                o, done, us, nn_ = env.reset(), False, np.zeros(K), 0
                while not done:
                    o, _, u_, done, _ = env.step(pol(o, env, None))
                    us += u_; nn_ += 1
                ud.append(us / nn_)
            env.rng.setstate(st)
            use_det = np.mean(ud, 0)
        if dual_det_every:
            use_dual = np.maximum(use, use_det)
        else:
            use_dual = use
        # dual ascent; the step does not depend on the budget, so shadow prices are comparable across budgets
        lam = np.maximum(0.0, lam + eta * (use_dual - budgets))
        lam_hist.append(lam.copy())
        lam_eff = lam + use_price
        adv = (adv_r - (adv_c * lam_eff).sum(1)) / (1.0 + lam_eff.sum())
        adv = torch.as_tensor((adv - adv.mean()) / (adv.std() + 1e-8))
        ret_r, ret_c = torch.as_tensor(ret_r), torch.as_tensor(ret_c)
        for _ in range(4):
            for idx in torch.randperm(len(O)).split(512):
                logit, v, vc = net(O[idx])
                dist = torch.distributions.Categorical(logits=logit.masked_fill(~MKt[idx], -1e9))
                lp = dist.log_prob(A[idx]).sum(-1)
                ratio = torch.exp(lp - LP[idx])
                l_pi = -torch.min(ratio * adv[idx], ratio.clamp(0.8, 1.2) * adv[idx]).mean()
                l_v = ((v - ret_r[idx]) ** 2).mean() + ((vc - ret_c[idx]) ** 2).mean()
                opt.zero_grad()
                (l_pi + 0.5 * l_v - 0.01 * dist.entropy().sum(-1).mean()).backward()
                nn.utils.clip_grad_norm_(net.parameters(), 0.5)
                opt.step()
        hist.append({"it": it, "breach": float(np.mean(br)), **{f"use_{k}": float(x) for k, x in zip(RESOURCES, use)},
                     **({f"use_det_{k}": float(x) for k, x in zip(RESOURCES, use_det)} if dual_det_every else {}),
                     **{f"lambda_{k}": float(x) for k, x in zip(RESOURCES, lam)}})
    return net, hist, np.mean(lam_hist[-avg_last:], 0)


def evaluate(env, policy, runs=None, reps=20, seed=123, budgets=None, tol=0.02):
    """Mean breach and resource use over `runs` (default: the held-out runs).  Common random numbers: episode
    (run, rep) uses the same attacker / mechanism draws for every policy.  With `budgets`, each resource gets a
    feasibility flag (mean use <= budget + tol)."""
    rng = np.random.default_rng(seed)
    out, lvl = [], []
    if runs is None and getattr(env, "eval_reps", None):   # held-out evaluation: --eval-reps per trajectory
        reps = env.eval_reps
    for ri, run in enumerate(env.test_runs if runs is None else runs):
        rk = run_key(run)
        reps_r = reps
        if getattr(env, "typed", False) and env.type_rep:
            # typed traces: replays per run scaled so that the episodes of each type match the mix weights
            reps_r = max(1, int(round(reps * env.type_rep[str(run["attacker_type"].iloc[0])])))
        for rep in range(reps_r):
            env.rng.seed(seed * 100003 + rk % 100003 * 1009 + rep)
            env.crn = (seed, rk, rep)                      # CRN table: draws named per episode (TraceEnv._u)
            env._tg = torch.Generator().manual_seed(seed * 7919 + rk * 31 + rep)   # stochastic-policy sampling
            o, done, u, n, lv_sum = env.reset(run), False, np.zeros(len(RESOURCES)), 0, np.zeros(M)
            # resilience index (as mtd/attacker_env.py): R = mean over the attack horizon (first attack window ..
            # end) of Q(t) = (1 - legitimate requests unavailable at t) x [objective not yet reached]; the
            # objective counts as reached from the first window of the kill chain's last step when the episode breaches
            q_legit, t_att, t_last = [], None, None
            n_steps = len(env.path)
            while not done:
                o2, r, uu, done, info = env.step(policy(o, env, rng))
                u += uu; n += 1; lv_sum += np.array(LEVELS)[env.lv]
                if env._lab[env.t] != "benign" and t_att is None:
                    t_att = env.t
                if t_last is None and int(env._ks[env.t]) == n_steps - 1:
                    t_last = env.t
                if t_att is not None:
                    li = RESOURCES.index("legit_unavail")   # raw fraction (uu is normalised by env.scale)
                    q_legit.append(1.0 - min(1.0, float(uu[li] * env.scale[li])))
                o = o2
            q = np.array(q_legit) if q_legit else np.ones(1)
            if info["breach"] and t_last is not None and t_att is not None:
                q[max(0, t_last - t_att):] = 0.0
            out.append({"run": str(run["run_id"].iloc[0]), "scenario": run_scenario(run), "context": env.ctx,
                        "type": env.atype or "",
                        "breach": info["breach"],
                        "R": float(q.mean()), **dict(zip(RESOURCES, u / n))})
            lvl.append(lv_sum / n)
    env.crn, env._tg = None, None
    df = pd.DataFrame(out)
    use = {k: float(df[k].mean()) for k in RESOURCES}
    res = {"breach": float(df.breach.mean()), "resource_use": use, "n_episodes": int(len(df)),
           "breach_by_scenario": df.groupby("scenario").breach.mean().round(3).to_dict(),
           "R": float(df.R.mean()),
           "by_context": {c: {"n": int(len(g)), "breach": float(g.breach.mean()), "R": float(g.R.mean()),
                              "resource_use": {k: float(g[k].mean()) for k in RESOURCES}}
                          for c, g in df.groupby("context")},
           "mean_intensity": dict(zip(MECHS, np.mean(lvl, 0).round(3).tolist())),
           # mixed population: results per attacker type (reported per type, MTD_MECHANISM_REDESIGN §9)
           "by_type": ({t: {"n": int(len(g)), "breach": float(g.breach.mean()), "R": float(g.R.mean())}
                        for t, g in df.groupby("type")} if (df["type"] != "").any() else None),
           "type_ep": df["type"].tolist() if (df["type"] != "").any() else None,
           # per episode, in a fixed (run, rep) order with common random numbers: for paired comparisons
           "breach_ep": df.breach.astype(int).tolist(),
           "R_ep": df.R.astype(float).tolist(),              # per-episode resilience, same order (paired R)
           # the trajectory (measured run) of each episode: clusters for the trajectory bootstrap (EVAL_CRITERIA §3)
           "run_ep": df.run.tolist(), "context_ep": df.context.tolist()}
    if budgets is not None:
        res["feasible"] = {k: bool(use[k] <= b + tol) for k, b in zip(RESOURCES, budgets)}
        res["feasible_all"] = all(res["feasible"].values())
    return res


def type_rep_factors(env):
    """typed traces: replay factor per type so that each type's share of the evaluated episodes equals its mix
    weight (factor = w_t N / n_t over the held-out runs; rounded per run, max(1, .))"""
    if not env.typed:
        return {}
    ts = [str(g["attacker_type"].iloc[0]) for g in env.test_runs]
    n = {t: ts.count(t) for t in set(ts)}
    missing = [t for t, _ in env.mix_w if not n.get(t)]
    if missing:
        raise SystemExit(f"--attack-surface-mix: no held-out run of type {missing}")
    return {t: w * len(ts) / n[t] for t, w in env.mix_w}


def ppo_init_point(x, rep, frac, env):
    """(rho, static intensities) of the constant baseline for --ppo-init constant: from this run's baselines, or
    from --ppo-init-report (a report of the same inputs, for --skip-baselines seed processes)"""
    src = rep
    if x.ppo_init_report:
        src = json.loads(Path(x.ppo_init_report).read_text())
    b = (src.get("baselines") or {}).get(f"constant_rate_f{frac}")
    if not b:
        raise SystemExit(f"--ppo-init constant: no constant_rate_f{frac} baseline "
                         f"({'in ' + x.ppo_init_report if x.ppo_init_report else 'run the baselines or pass --ppo-init-report'})")
    rho = [b["rho"].get(MECHS[i]) for i in env.mov]
    st = np.zeros(M)
    for i in env.stat:
        v = b["static_levels"][MECHS[i]]
        st[i] = float(v) if env.cont else LEVELS.index(float(v))
    return rho, st


def surface_timing(surf, tm, base_timing, x):
    """timing of the race for one attack-surface profile: a copy of base_timing with the profile's P(learn), recon
    duration (extra over the recorded recon, or a measured duration of its own), retry re-scan, observe delay and
    relearn times.  Returns (timing, report entry)."""
    from tifs import attack_surface as asf
    t = dict(base_timing)
    name = surf.get("file") or surf.get("name") or x.attack_surface
    if x.attack_surface_mix:                        # mixed population: each type's standing decides its moving set
        mv = dict(TraceEnv.ENDPOINT_MOVING)
        if surf["standing"] == "member" and x.ip_shuffle_design == "legacy":
            mv.pop("ip_shuffle")
        t["moving"] = mv
    rk = asf.timing_key(surf, "recon_extra")
    dk = asf.timing_key(surf, "recon_s")
    direct = dk is not None and dk in tm
    if surf["recon"] == "active" and not direct and rk not in tm:
        raise SystemExit(f"timing model has no {rk}" + (f" or {dk}" if dk else "") + f" (needed by {name})")
    full_x = tm[rk]["samples"] if rk in tm else []
    n_ports = lambda r: r[1] - r[0]                         # noqa: E731
    # recon time of an active scan grows with the ports it covers: the measured full-scan extra (65535 ports,
    # over the recorded top-251 recon) scaled by the share of ports scanned (assumption, stated in the report)
    scale = lambda r: max(0.0, (n_ports(r) - 251) / (65535 - 251))   # noqa: E731
    t["recon_direct_samples"] = None
    if surf["recon"] == "active":
        t["p_learn_used"] = asf.p_learn(surf, tm, "scan_ports")
        t["p_learn_retry"] = asf.p_learn(surf, tm, "rescan_ports")
        if direct:
            # a measured duration of this attacker's own full scan (e.g. the member's Wi-Fi scan, shorter than the
            # recorded wired recon): replaces recorded recon + extra, for the first scan and every re-scan
            if asf.capability(surf) != "fullscan" or not port_overlap_full(surf["rescan_ports"]):
                raise SystemExit(f"{dk}: a measured full-scan duration needs full-range scans and re-scans ({name})")
            t["recon_direct_samples"] = [float(v) for v in tm[dk]["samples"]]
            t["recon_extra_samples"] = t["recon_extra_retry_samples"] = [0.0]
        else:
            t["recon_extra_samples"] = [scale(surf["scan_ports"]) * v for v in full_x]
            t["recon_extra_retry_samples"] = [scale(surf["rescan_ports"]) * v for v in full_x]
    else:
        t["p_learn_used"] = asf.p_learn(surf, tm)
        t["p_learn_retry"] = asf.p_learn(surf, tm)
        if not x.observe_delay_samples:
            raise SystemExit("a passive --attack-surface needs --observe-delay-samples (measured delays)")
        ds = json.loads(Path(x.observe_delay_samples).read_text())
        if isinstance(ds, dict) and "samples" not in ds and "hops" in ds:
            # raw observe-delay measurement (tools/measure_observe_delay: one record per hop): the delay from
            # the hop to the member seeing the new port on the wire
            ds = [h["d_wire_s"] for h in ds["hops"] if h.get("d_wire_s") is not None]
        elif isinstance(ds, dict):
            if "samples" not in ds:
                raise SystemExit(f"{x.observe_delay_samples}: expected a list, {{'samples': [...]}} or "
                                 f"{{'hops': [{{'d_wire_s': ...}}]}}")
            ds = ds["samples"]
        surf["observe_delay_samples"] = [float(v) for v in ds]
        t["observe_delay_samples"] = surf["observe_delay_samples"]
        t["observe_delay_s"] = float(np.median(ds))
    # measured relearn time per mechanism, of THIS attacker's standing (relearn_s / relearn_s_member): never pooled
    t["relearn_s"] = tm.get(asf.timing_key(surf, "relearn"))
    rep_ = {**{k: v for k, v in surf.items() if k != "observe_delay_samples"},
            "p_learn_used": t["p_learn_used"], "p_learn_retry": t["p_learn_retry"],
            "recon_duration": (f"measured {dk}" if direct else f"recorded recon + {rk} x port share"),
            "relearn_field": asf.timing_key(surf, "relearn") if t["relearn_s"] else None,
            "observe_delay_file": x.observe_delay_samples or None,
            "n_observe_delay_samples": len(surf.get("observe_delay_samples") or [])}
    return t, rep_


def port_overlap_full(r):
    return r[0] <= 1 and r[1] >= 65536


def build_mix(env, mix, tm, x, h_src, pred):
    """mixed attacker population (MTD_MECHANISM_REDESIGN §9 (d)): each episode's attacker type is drawn from the
    mix weights (or is the trace's own type, pred column attacker_type) and hidden from every policy.  Per type:
    the profile's timing race and the effect rows of its own standing (never pooled across standings)."""
    global EFFECT_STANDING
    types = {}
    for name, w, prof in mix:
        EFFECT_STANDING = prof["standing"]
        S_t, base_t = load_effect(x.effect)
        bctx_t = load_effect_base_ctx(x.effect)
        tim, rep_ = surface_timing(prof, tm, env.timing, x)
        types[name] = {"w": w, "surface": prof, "timing": tim, "S": S_t, "base": base_t, "base_ctx": bctx_t}
        h_src.setdefault("attack_surface_mix", {})[name] = {"weight": w, **rep_}
    EFFECT_STANDING = None
    env.types = types
    env.mix_w = [(n, w) for n, w, _ in mix]
    env.typed = "attacker_type" in pred.columns
    if env.typed:
        bad = sorted(set(pred["attacker_type"].astype(str)) - set(types))
        if bad:
            raise SystemExit(f"pred column attacker_type has types {bad} not in --attack-surface-mix")
    # the setup below (masks, missing-cell checks) sees the union of the types' moving sets
    mv = {}
    for t in types.values():
        mv.update(t["timing"]["moving"])
    env.timing = {**env.timing, "moving": mv}
    env.surface = types[mix[0][0]]["surface"]
    env.set_type(mix[0][0])


def run_scenario(g):
    s = g.loc[g["scenario"] != "none", "scenario"]
    return s.iloc[0] if len(s) else g["path"].iloc[0]


def static_policy(levels):
    return lambda o, env, rng: np.where(env._mk[np.arange(M), levels], levels, 0)


def best_static(env, budgets, reps=4, make=None):
    """Best budget-feasible STATIC intensity vector (no CTI), by greedy search on the training runs: repeatedly
    raise the one (mechanism, level) that lowers breach the most while all budgets still hold.  This is the
    baseline a learned policy has to beat at the same budget.  `make(levels)` builds the policy (default static;
    with the threshold rule this gives the best budget-feasible reactive rule, which can afford mechanisms that are
    too expensive to keep on all the time)."""
    static_policy_ = make or static_policy
    cur = np.zeros(M, dtype=int)
    best = evaluate(env, static_policy_(cur), runs=env.train_runs, reps=reps, budgets=budgets)
    while True:
        cand = None
        for i in range(M):
            if MECHS[i] in getattr(env, "exclude", ()):
                continue
            for j in range(cur[i] + 1, L):
                lv = cur.copy(); lv[i] = j
                ev = evaluate(env, static_policy_(lv), runs=env.train_runs, reps=reps, budgets=budgets)
                if ev["feasible_all"] and ev["breach"] < (cand or best)["breach"] - 1e-9:
                    cand, cand_lv = ev, lv
        if cand is None:
            return cur, best
        cur, best = cand_lv, cand


def threshold_policy(levels, pt_b, on_after=2):
    """the deployed rule, exactly as mtd/closed_loop.py (THR_ON = 2, latched): an alarm window is one whose most
    probable technique class is an attack AND P(benign) < 0.5; `on_after` alarm windows IN A ROW switch the given
    levels on for the rest of the episode.  Before 2026-12-17 16:00 the simulator counted any windows (not in a row)
    with P(benign) < 0.5 only (EXPERIMENT_AUDIT finding 8)."""
    n_pt = None

    def pol(o, env, rng):
        nonlocal n_pt
        if n_pt is None:
            n_pt = len(env.pt)
        if env.t == 0:
            env._thr_run, env._thr_on = 0, False
        alarm = o[pt_b] < 0.5 and int(np.argmax(o[:n_pt])) != pt_b
        env._thr_run = env._thr_run + 1 if alarm else 0
        env._thr_on = env._thr_on or env._thr_run >= on_after
        return static_policy(levels * int(env._thr_on))(o, env, rng)
    return pol


def urs_policy(epoch_s=1):
    """Uniform random strategy (URS), the state-agnostic randomised baseline of the MTD game literature (Sengupta &
    Kambhampati 2020, BSMG, arXiv:2007.10457; Viswanathan et al. 2023, arXiv:2301.09892, Sec. 5).  Every `epoch_s`
    decision periods each mechanism takes a level drawn uniformly from the levels the context mask allows.  If the
    vector exceeds the budget, it is projected using resource costs and the policy's own randomness only: while a
    resource is over budget, one active mechanism that uses it, picked uniformly at random, is lowered one level
    (switched off if the lower level saves nothing).  Unlike project_budget (used for the deployed PPO), this never
    looks at the stop probabilities of the episode's attack path, so the baseline gets no information about the
    trace.  Budget-feasible in every window.  Draws come from the evaluation's per-call generator, so the attacker's
    common random numbers are unaffected."""
    def pol(o, env, rng):
        if env.t == 0 or env.t % max(1, int(epoch_s)) == 0 or getattr(env, "_urs_lv", None) is None:
            allowed = [np.flatnonzero(env._mk[i]) for i in range(M)]
            lv = np.array([a[int(rng.integers(len(a)))] for a in allowed])
            fz = env.forced if env.forced is not None else np.zeros(M, dtype=int)
            lv = np.maximum(lv, np.where(env._mk[np.arange(M), fz], fz, 0))
            B = getattr(env, "budgets", None)
            Uc = env.U[env.ctx]
            while B is not None:
                use = Uc[np.arange(M), lv].sum(0) / env.scale
                over = np.flatnonzero(use > B + 1e-9)
                if not len(over):
                    break
                k = over[np.argmax(use[over] - B[over])]
                act = [i for i in np.flatnonzero(lv > fz) if Uc[i, lv[i], k] > 0]
                if not act:
                    break
                i = act[int(rng.integers(len(act)))]
                # next lower level the context mask allows (allowed levels need not be contiguous) that saves on k
                lower = [j for j in range(lv[i] - 1, 0, -1) if env._mk[i, j] and Uc[i, j, k] < Uc[i, lv[i], k]]
                lv[i] = max(lower[0] if lower else 0, int(fz[i]))
            env._urs_lv = lv
        return env._urs_lv
    return pol


def export_numpy(net, path):
    Path(path).write_text(json.dumps({k: v.detach().numpy().tolist() for k, v in net.state_dict().items()}))


DECODE = "argmax"


def decode_levels(probs, rule):
    """Deterministic level per mechanism from its level distribution (rows: mechanisms, cols: LEVELS).
    argmax: the most probable level.  on_mass (2026-12-17): on if P(any level > 0) > 0.5, at the most probable
    non-zero level.  argmax switches a mechanism off whenever its 'on' mass is split over the three non-zero levels
    (e.g. P = 0.4 off / 0.2 / 0.2 / 0.2: on with probability 0.6, decoded off) - which is how the budget-0.5 PPO,
    on ~half the time in training, ended up with mav_port_hop at mean level 0.02-0.23 when deployed."""
    probs = np.asarray(probs)
    if rule == "argmax":
        return probs.argmax(-1)
    on = probs[:, 1:].sum(-1) > 0.5
    return np.where(on, 1 + probs[:, 1:].argmax(-1), 0)


def project_budget(env, lv):
    """Deploy-time budget projection (2026-12-17): while the decoded action's use exceeds the budget of some
    resource, lower one mechanism by one level - the one with the smallest loss of mean stop probability per unit of
    that resource saved.  Per-window use <= budget implies time-averaged use <= budget (the budget's quantity)."""
    B = getattr(env, "budgets", None)
    if B is None:
        return lv
    lv = np.array(lv)
    for _ in range(M * L):
        use = env.U[env.ctx][np.arange(M), lv].sum(0) / env.scale
        over = np.flatnonzero(use > B + 1e-9)
        if not len(over):
            break
        k = over[np.argmax(use[over] - B[over])]
        best, arg = None, None
        for i in np.flatnonzero(lv > 0):
            save = (env.U[env.ctx][i, lv[i], k] - env.U[env.ctx][i, lv[i] - 1, k]) / env.scale[k]
            if save <= 1e-12:
                continue
            loss = env.mean_stop(i, lv[i]) - (env.mean_stop(i, lv[i] - 1) if lv[i] > 1 else 0.0)
            ratio = loss / save
            if best is None or ratio < best:
                best, arg = ratio, i
        if arg is None:
            break
        lv[arg] -= 1
    return lv


def net_policy(net, greedy):
    """greedy: deterministic decoding per mechanism (DECODE; what the closed loop deploys); else sample the learned
    distribution (the randomised policy the Lagrangian optimises: its constraint guarantee holds in expectation only)"""
    def pol(o, env, rng):
        with torch.no_grad():
            logit = net(torch.as_tensor(o))[0]
        logit = logit.masked_fill(~torch.as_tensor(env._mk), -1e9)
        if greedy:
            lv = decode_levels(torch.softmax(logit, -1).numpy(), DECODE.replace("_proj", ""))
            if DECODE.endswith("_proj"):
                lv = project_budget(env, lv)
            return lv
        g = getattr(env, "_tg", None)
        if g is not None:                             # seeded per evaluation episode (EXPERIMENT_AUDIT, line 669)
            return torch.multinomial(torch.softmax(logit, -1), 1, generator=g).squeeze(-1).numpy()
        return torch.distributions.Categorical(logits=logit).sample().numpy()
    return pol


def mean_ci(v):
    v = np.asarray(v, dtype=float)
    h = 1.96 * v.std(ddof=1) / np.sqrt(len(v)) if len(v) > 1 else float("nan")
    out = {"mean": float(v.mean()), "ci95": float(h), "values": v.round(4).tolist()}
    if len(v) > 1:                                  # small seed counts: Student t interval as well
        from scipy.stats import t as _t
        out["ci95_t"] = float(_t.ppf(0.975, len(v) - 1) * v.std(ddof=1) / np.sqrt(len(v)))
    return out


def paired(a, b, n_boot=5000, seed=0, clusters=None):
    """paired comparison of two per-episode breach vectors evaluated with common random numbers (same episode
    order): mean difference a - b, bootstrap 95 % CI over episodes, discordant pairs and exact McNemar p.
    clusters (the trajectory of each episode): also the trajectory-cluster bootstrap CI, the primary interval of
    EVAL_CRITERIA §3 (replays of one trajectory are not independent)."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    d = a - b
    rng = np.random.default_rng(seed)
    bs = d[rng.integers(0, len(d), (n_boot, len(d)))].mean(1)
    n01, n10 = int(((a == 0) & (b == 1)).sum()), int(((a == 1) & (b == 0)).sum())
    from scipy.stats import binomtest
    p = float(binomtest(min(n01, n10), n01 + n10, 0.5).pvalue) if n01 + n10 else 1.0
    out = {"n": int(len(d)), "mean_diff": float(d.mean()), "ci95": [float(np.percentile(bs, 2.5)),
           float(np.percentile(bs, 97.5))], "a_only_stopped": n01, "b_only_stopped": n10, "mcnemar_p": p}
    if clusters is not None:
        out.update(cluster_boot(d, clusters, n_boot, seed))
    return out


def cluster_boot(d, clusters, n_boot=5000, seed=0):
    """bootstrap over clusters (trajectories): resample clusters with replacement, mean of all their episodes"""
    d = np.asarray(d, dtype=float)
    keys = sorted(set(clusters))
    idx = {k: np.flatnonzero(np.asarray(clusters) == k) for k in keys}
    s = np.array([d[idx[k]].sum() for k in keys]); c = np.array([len(idx[k]) for k in keys])
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(keys), (n_boot, len(keys)))
    bs = s[pick].sum(1) / c[pick].sum(1)
    return {"n_clusters": len(keys), "ci95_cluster": [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))]}


def paired_R(a, b, clusters, n_boot=5000, seed=0):
    """paired comparison of two per-episode R vectors (common random numbers): the same paired() call as for
    breach (episode and trajectory-cluster bootstrap, 5000 resamples), plus the two-sided trajectory-cluster
    bootstrap p-value of the mean difference and the 97.5 % cluster interval (alpha 0.025, the Holm step for two
    primary comparisons, RATE_RETRAIN_PLAN §5).  The McNemar fields of paired() do not apply to R and are dropped."""
    out = {k: v for k, v in paired(a, b, n_boot=n_boot, seed=seed, clusters=clusters).items()
           if k not in ("a_only_stopped", "b_only_stopped", "mcnemar_p")}
    d = np.asarray(a, dtype=float) - np.asarray(b, dtype=float)
    keys = sorted(set(clusters))
    idx = {k: np.flatnonzero(np.asarray(clusters) == k) for k in keys}
    sm = np.array([d[idx[k]].sum() for k in keys]); c = np.array([len(idx[k]) for k in keys])
    rng = np.random.default_rng(seed)              # same draws as cluster_boot (same seed)
    pick = rng.integers(0, len(keys), (n_boot, len(keys)))
    bs = sm[pick].sum(1) / c[pick].sum(1)
    out["p_cluster"] = float(min(1.0, 2 * min((bs <= 0).mean(), (bs >= 0).mean())))
    out["ci975_cluster"] = [float(np.percentile(bs, 1.25)), float(np.percentile(bs, 98.75))]
    return out


def holm(ps):
    """Holm step-down adjusted p-values (dict name -> p)"""
    order = sorted(ps, key=ps.get)
    adj, run = {}, 0.0
    for i, k in enumerate(order):
        run = max(run, min(1.0, (len(order) - i) * ps[k]))
        adj[k] = run
    return adj


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", required=True)
    ap.add_argument("--effect", required=True)
    ap.add_argument("--resources", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--budgets", default="0.1,0.25,0.5", help="fractions of the all-mechanisms-at-max use")
    ap.add_argument("--rediscover-s", type=float, default=None)
    ap.add_argument("--iters", type=int, default=300)
    ap.add_argument("--seeds", type=int, default=3)
    # parallel seeds (2026-12-23, EVAL_CRITERIA §20): train only some seeds in this process and save each one's
    # network and evaluation; a later run with --from-seed-dirs loads them in place of training and does the seed
    # selection and the comparisons unchanged.  Seeds are independent (env.rng.seed(s) before each training).
    ap.add_argument("--skip-baselines", action="store_true",
                    help="with --seed-list: train and save the seeds only; the baselines are computed once in the "
                         "--from-seed-dirs merge (identical results, tests/test_seed_parallel.py)")
    ap.add_argument("--seed-list", default="", help="train only these seeds (comma list); saves seed_f{b}_s{s}.pt")
    ap.add_argument("--from-seed-dirs", default="",
                    help="comma list of output dirs of --seed-list runs: load seed s from the dir that has it")
    ap.add_argument("--static-check", default="",
                    help="evaluate static vectors 'mech=level,...;...' and/or 'search' (wider static search), then exit")
    ap.add_argument("--static-samples", type=int, default=400)
    ap.add_argument("--timing-model", default="",
                    help="tools/fit_timing.py output: endpoint-moving mechanisms by the timing race, not the matrix")
    ap.add_argument("--attacker-standing", default="member", choices=["member", "outsider"],
                    help="timing model: member = allow-listed Wi-Fi station (ip_shuffle exempts it); outsider = not "
                         "allow-listed (races ip_shuffle too)")
    ap.add_argument("--observe-delay", type=float, default=None,
                    help="timing model: the attacker observes the GCS traffic and follows moved ports with this delay (s)")
    ap.add_argument("--attacker-levels", action="store_true",
                    help="also evaluate the deployed PPO and the baselines against attacker profiles A1 / A2 / A3")
    ap.add_argument("--retries", type=int, default=2, help="A2 / A3: retries of a blocked step")
    ap.add_argument("--obs-mask", default="none", choices=["none", "cti"],
                    help="cti: the policy sees zeros instead of the CTI outputs (PPO without CTI; the threshold "
                         "baseline in such a report is not meaningful)")
    ap.add_argument("--move-model", default="slot", choices=["slot", "apply"],
                    help="timing model: does re-activating a hop that was on at the attacker's sight move the endpoint? "
                         "slot (schedule ports depend on the time slot only): no; apply (before 2026-12-17 14:30): yes")
    ap.add_argument("--hop-overlap", type=float, default=None,
                    help="old port kept after a hop (s); default tifs/hop.py HOP_OVERLAP_S")
    ap.add_argument("--recon-capability", default="topports", choices=["topports", "fullscan"],
                    help="recon capability used for P(recon learns a moved endpoint) (timing model only)")
    ap.add_argument("--reward", default=None, choices=["breach", "R"],
                    help="breach: -1 at a breached end; R: the episode's resilience index (legit availability x not "
                         "reached), so wasted legit availability costs reward.  Default: R with --action-space rate "
                         "(resilience is the paper's primary objective, decided 2026-12-23), breach otherwise (the "
                         "registered runs); evaluation always reports both")
    ap.add_argument("--dual-det-every", type=int, default=0,
                    help="every N iterations measure the decoded policy's use; dual ascent on max(stochastic, decoded)")
    ap.add_argument("--decode", default="argmax", choices=["argmax", "on_mass", "on_mass_proj"],
                    help="deterministic decoding of the deployed policy (see decode_levels)")
    ap.add_argument("--warm-start", default="none", choices=["none", "static"],
                    help="start PPO from the best budget-feasible static vector (policy-head bias)")
    ap.add_argument("--use-price", type=float, default=0.0,
                    help="fixed price per unit resource use added to the dual prices (see train)")
    ap.add_argument("--val-frac", type=float, default=0.0,
                    help="share of the training runs (per scenario) held out to select the deployed seed")
    ap.add_argument("--attacker", default="A1", choices=["A1", "A2"],
                    help="A1: TraceEnv scripted attacker; A2: branch-switching attacker of mtd/attacker_env.py")
    ap.add_argument("--attack-budget-s", type=float, default=600.0, help="A2 only")
    ap.add_argument("--stop-rule", default="until_end", choices=["until_end", "first_contact", "any_window"],
                    help="which windows of a step can stop it (A1 trace env): see TraceEnv.step")
    ap.add_argument("--scenarios", default="", help="comma-separated scenarios to keep (e.g. the ones measured "
                                                   "over the Wi-Fi path)")
    ap.add_argument("--missing-effect", default="refuse", choices=["refuse", "zero"],
                    help="a choosable mechanism x technique cell with no measured effect: refuse to run (default) or "
                         "take effect 0 (listed under attacker_model.missing_effect_cells)")
    ap.add_argument("--effect-capability", default="",
                    help="use only effect rows whose 'capability' tag is this (e.g. fullscan) plus untagged rows; "
                         "rows measured with another recon capability (e.g. topports) are not pooled in")
    ap.add_argument("--effect-standing", default="", choices=["", "outsider", "member"],
                    help="use only effect rows whose 'standing' tag is this plus untagged rows (an allow-listed "
                         "member is not stopped by the source ACL; rows of the two standings are not pooled)")
    ap.add_argument("--mech-rows", default="",
                    help="slot=variant,...: use the effect and resource rows of a measured variant for a mechanism "
                         "slot, e.g. ip_shuffle=ip_shuffle_move (docs/MTD_MECHANISM_REDESIGN.md)")
    ap.add_argument("--ip-shuffle-design", default="legacy", choices=["legacy", "keyed"],
                    help="legacy: as registered (allow-listed sources exempt, keep the published address; non-members "
                         "refused there). keyed: every client follows a key-derived address (MT6D-style), no exemption, "
                         "old address kept for the overlap; needs --mech-rows ip_shuffle=<measured variant>")
    ap.add_argument("--force-on", default="",
                    help="mech@level,...: a posture every arm has and no policy can lower (cost charged to every "
                         "arm), e.g. src_quarantine@1.0 for the allow-list ACL baseline")
    ap.add_argument("--unmeasured-levels", default=None, choices=["mask", "fallback"],
                    help="a mechanism level with no effect row of its own: mask it (default with the continuous rate "
                         "action: intensity then time-shares between measured levels) or fall back to the level-1.0 "
                         "cell (registered behaviour, default otherwise)")
    ap.add_argument("--only", default="",
                    help="single-mechanism comparison: exclude every mechanism but these (comma list); combines with "
                         "--exclude (MTD_MECHANISM_REDESIGN §6)")
    ap.add_argument("--exclude", default="", help="ablation: comma-separated mechanisms the policy may not use")
    ap.add_argument("--countermoves", default="", help="A2 only: results/mtd_countermoves.json")
    ap.add_argument("--rediscover-from", default="",
                    help="comma-separated run dirs: h = median measured recon time (overrides --rediscover-s)")
    ap.add_argument("--n-folds", type=int, default=0,
                    help="cross-fitting (EVAL_CRITERIA §2): split the runs into this many folds per (scenario, context)")
    ap.add_argument("--fold", type=int, default=0, help="with --n-folds: the fold used as the held-out test set")
    ap.add_argument("--split-seed", type=int, default=0, help="seed of the train/test (fold) assignment")
    ap.add_argument("--eval-reps", type=int, default=20, help="held-out evaluation replays per trajectory")
    # simulator-testbed fidelity (2026-12-20, docs/SIM_FIDELITY_FIXES.md); defaults reproduce the registered runs
    ap.add_argument("--breach-rule", default="all_steps", choices=["all_steps", "last_step"],
                    help="all_steps: every kill-chain step must succeed (registered simulator rule); last_step: the "
                         "final step's effect decides and the attacker goes on after a failed step (testbed rule)")
    ap.add_argument("--decoy-model", default="independent", choices=["independent", "needs_default_port"],
                    help="needs_default_port: mav_decoy has no contact with a MAVLink step while mav_port_hop is on")
    ap.add_argument("--endpoint-ambiguity", default="",
                    help="tools/fit_endpoint_ambiguity.py output (q_misid, p_web_relearn); needs --timing-model")
    ap.add_argument("--eval-context", default="", choices=["", "flight", "ground"],
                    help="restrict the held-out evaluation runs to one context (the condition a campaign will run)")
    ap.add_argument("--eval-scenarios", default="",
                    help="comma-separated scenarios: restrict the held-out evaluation runs (training is unchanged)")
    ap.add_argument("--attack-surface", default="",
                    help="attack-surface / recon profile (tifs/attack_surface.py): outsider_active, member_passive, "
                         "or a JSON file; empty or 'registered' = the registered attacker. Needs --timing-model")
    ap.add_argument("--rate-logprob", default="gaussian", choices=["gaussian", "clipped"],
                    help="log-prob of the rate / intensity action: gaussian (registered, pre-clip density) or clipped "
                         "(Fujita & Maeda, ICML 2018: bound actions carry the Gaussian tail mass)")
    ap.add_argument("--gae-lambda", type=float, default=0.95,
                    help="GAE lambda of the rate PPO (registered 0.95).  The R reward is paid once, at the episode's "
                         "end, while costs accrue at every decision: with 1 s decisions, lambda^n carries the breach "
                         "signal back n decisions (0.95^40 = 0.13), so 1.0 (Monte-Carlo advantage, unbiased; Schulman "
                         "et al., ICLR 2016) is the principled choice for a terminal reward")
    ap.add_argument("--eps-per-iter", type=int, default=16, help="episodes per PPO iteration (registered 16)")
    ap.add_argument("--rate-init-std", type=float, default=None,
                    help="initial std of the rate / intensity head (registered: exp(-1) = 0.37)")
    ap.add_argument("--ppo-init", default="none", choices=["none", "constant"],
                    help="diagnostic: start the rate policy AT the tuned constant baseline (mean head = its rates and "
                         "intensities, bounds pushed 2 sd past 0/1); reports the start point's own evaluation")
    ap.add_argument("--ppo-init-report", default="",
                    help="with --ppo-init constant and --skip-baselines: a report of the same inputs holding "
                         "constant_rate_f<budget>")
    ap.add_argument("--attack-surface-mix", default="",
                    help="mixed attacker population, e.g. outsider_active:0.5,member_active:0.5: each episode's type "
                         "is drawn from these weights (or read from pred column attacker_type) and hidden from the "
                         "policy; each type uses its own timing race and the effect rows of its own standing")
    ap.add_argument("--observe-delay-samples", default="",
                    help="with a passive --attack-surface: JSON list (or {'samples': [...]}) of measured observe delays")
    # move-rate action and decision epochs (2026-12-23, mtd/rate_policy.py, docs/PPO_RATE_POLICY.md)
    ap.add_argument("--action-space", default="levels", choices=["levels", "rate"],
                    help="levels: one intensity level per mechanism per window (registered); rate: continuous move "
                         "rate per endpoint-moving mechanism + levels for the others; needs --timing-model")
    ap.add_argument("--rate-schedule", default="poisson", choices=["poisson", "periodic"],
                    help="rate: Poisson move times (P(move in g) = 1 - exp(-rho g)) or random-phase periodic (T = 1/rho)")
    ap.add_argument("--rho-max", type=float, default=0.05,
                    help="rate: fastest move rate (1/s). 0.05 = the fastest measured level (20 s); higher values "
                         "extrapolate the cost line until the fast-hop measurement is in")
    ap.add_argument("--decision", default="tick", choices=["tick", "event"],
                    help="rate: decide every --tick-s windows, or also on a confirmed CTI change (event)")
    ap.add_argument("--const-rate-search", default="fine", choices=["fine", "grid"],
                    help="constant-rate and myopic baselines: fine (grid + largest feasible rate / smallest feasible "
                         "price mu by bisection + golden section; constant-rate static levels tuned jointly; default since "
                         "2026-12-24) or grid (6-point rate grid / 13-point mu grid, static levels fixed at the best "
                         "static vector: EVAL_CRITERIA §20 as registered)")
    ap.add_argument("--static-intensity", default="continuous", choices=["continuous", "levels"],
                    help="rate action: static mechanisms (rate_limit, src_quarantine, mav_decoy, ...) take a continuous "
                         "intensity in [0, 1], realised by time-sharing between the measured levels around it "
                         "(default since 2026-12-24, MTD_MECHANISM_REDESIGN §7), or categorical levels (§20 registered)")
    ap.add_argument("--tick-s", type=int, default=None,
                    help="rate: decision period in windows. Default 1 with --decision tick; with --decision event the "
                         "fallback period between CTI-triggered decisions, default 12 (mean measured inter-stage wait "
                         "12.5 s, docs/RECON_AS_IMPLEMENTED.md). With event, tick-s must exceed --confirm, else every "
                         "window is a decision and event = tick (EVAL_CRITERIA §20 event variant, 2026-12-23)")
    ap.add_argument("--confirm", type=int, default=2, help="rate event: windows a CTI change must hold")
    ap.add_argument("--p-conf", type=float, default=0.5, help="rate event: probability the changed class needs")
    ap.add_argument("--exposure-techs", default="cc_bruteforce",
                    help="rate: techniques that keep opening connections (exposed to moves for their whole step)")
    ap.add_argument("--gamma", type=float, default=None,
                    help="discount. Default 1.0 with --action-space rate (the budget is an undiscounted time average and "
                         "the breach is terminal: gamma < 1 under-weights early defence), 0.995 otherwise (registered)")
    ap.add_argument("--train-profile", default="A1", choices=["A1", "A2"],
                    help="TraceEnv attacker profile used in training and the main evaluation (A2: retries)")
    ap.add_argument("--legacy-a2-base", action="store_true",
                    help="A2 does not retry a step that failed on its own (registered runs before 2026-12-23)")
    ap.add_argument("--urs-epoch", type=int, default=1,
                    help="URS baseline: decision periods between re-draws of the random level vector")
    x = ap.parse_args()
    if x.attacker == "A2" and (x.breach_rule != "all_steps" or x.decoy_model != "independent" or x.endpoint_ambiguity):
        raise SystemExit("--breach-rule / --decoy-model / --endpoint-ambiguity are implemented for TraceEnv "
                         "(--attacker A1 with --attacker-levels), not for the branch-switching ProfileEnv")
    if x.endpoint_ambiguity and not x.timing_model:
        raise SystemExit("--endpoint-ambiguity needs --timing-model (it refines the timing race of the port hops)")
    if x.endpoint_ambiguity and x.observe_delay is not None:
        raise SystemExit("--endpoint-ambiguity models a scanning attacker; an observer (--observe-delay) learns the "
                         "real port from the traffic")
    if x.endpoint_ambiguity and x.stop_rule != "first_contact":
        raise SystemExit("--endpoint-ambiguity needs --stop-rule first_contact (the timing race it refines is a "
                         "first-contact model; the registered A2 evaluation used first_contact)")
    surf = None
    if x.attack_surface:
        from tifs import attack_surface as asf
        surf = asf.load(x.attack_surface)
        if surf is not None:
            asf.validate(surf, x)
            x.attacker_standing = surf["standing"]
    mix = None
    if x.attack_surface_mix:
        from tifs import attack_surface as asf
        if x.attack_surface or x.effect_standing:
            raise SystemExit("--attack-surface-mix sets the profiles and their standings itself: drop "
                             "--attack-surface / --effect-standing")
        mix = []
        for kv in x.attack_surface_mix.split(","):
            name, _, w = kv.partition(":")
            prof = asf.load(name)
            if prof is None:
                raise SystemExit(f"--attack-surface-mix: {name} is not a profile")
            asf.validate(prof, x)
            prof["name"] = name
            mix.append((name, float(w or "nan"), prof))
        ws = [w for _, w, _ in mix]
        if len({n for n, _, _ in mix}) != len(mix) or not all(w > 0 for w in ws) or abs(sum(ws) - 1) > 1e-6:
            raise SystemExit("--attack-surface-mix: distinct profiles with positive weights summing to 1")
        if len({asf.capability(p) for _, _, p in mix}) > 1:
            raise SystemExit("--attack-surface-mix: the profiles must share one recon capability (one set of "
                             "capability-tagged effect rows)")
    if x.skip_baselines and (not x.seed_list or x.warm_start == "static"):
        raise SystemExit("--skip-baselines is for --seed-list training processes without --warm-start static")
    if x.stop_rule == "until_end" and (x.timing_model or x.train_profile == "A2" or x.attacker_levels):
        raise SystemExit("--stop-rule until_end ignores the timing model and the A2 retries: use first_contact "
                         "with --timing-model / --train-profile A2 / --attacker-levels")
    if x.attacker == "A2" and (x.timing_model or x.stop_rule != "until_end" or x.reward == "R" or x.action_space != "levels"):
        raise SystemExit("ProfileEnv (--attacker A2) ignores --timing-model, --stop-rule, --reward R and the rate "
                         "action; use --attacker A1 with --train-profile A2")
    if x.action_space == "rate" and (not x.timing_model or x.attacker == "A2" or x.warm_start != "none"):
        raise SystemExit("--action-space rate needs --timing-model, the trace env (--attacker A1) and no warm start")
    if x.hop_overlap is None:
        from tifs.hop import HOP_OVERLAP_S
        x.hop_overlap = float(HOP_OVERLAP_S)
    torch.set_num_threads(1)                      # small net; leave the other cores to the testbed
    out = Path(x.out)
    out.mkdir(parents=True, exist_ok=True)
    pred = pd.read_csv(x.pred)
    if x.scenarios:                                # only scenarios whose every technique the effect file measured
        keep = set(x.scenarios.split(","))
        sc = pred.groupby("run_id").apply(run_scenario)
        pred = pred[pred["run_id"].map(sc).isin(keep)].reset_index(drop=True)
    global MECH_ROWS
    MECH_ROWS = dict(kv.split("=", 1) for kv in x.mech_rows.split(",") if kv)
    if x.ip_shuffle_design == "keyed" and "ip_shuffle" not in MECH_ROWS:
        raise SystemExit("--ip-shuffle-design keyed needs --mech-rows ip_shuffle=<variant>: the registered ip_shuffle "
                         "rows embed the allow-list block (docs/MTD_MECHANISM_REDESIGN.md §1)")
    if any(k not in MECHS for k in MECH_ROWS):
        raise SystemExit(f"--mech-rows: unknown slot in {x.mech_rows} (slots: {MECHS})")
    global EFFECT_CAPABILITY
    EFFECT_CAPABILITY = x.effect_capability or None
    caps = {r.get("capability") for r in json.loads(Path(x.effect).read_text())["rows"]} - {None}
    if len(caps) > 1 and EFFECT_CAPABILITY is None:
        raise SystemExit(f"effect file has rows of several recon capabilities {sorted(caps)}: choose one with "
                         f"--effect-capability (they must not be pooled)")
    from tifs import attack_surface as _asf
    if mix is not None:
        cap_eff = _asf.capability(mix[0][2])
    elif x.attack_surface and x.attack_surface != "registered":
        cap_eff = _asf.capability(_asf.load(x.attack_surface))      # the profile sets the capability itself
    else:
        cap_eff = x.recon_capability
    if EFFECT_CAPABILITY and x.timing_model and EFFECT_CAPABILITY != cap_eff:
        raise SystemExit(f"--effect-capability {EFFECT_CAPABILITY} but the attacker's recon capability is {cap_eff}"
                         f" ({'--attack-surface ' + x.attack_surface if x.attack_surface else '--recon-capability'}): "
                         "the timing race and the effect rows would assume different attackers")
    global EFFECT_STANDING
    EFFECT_STANDING = x.effect_standing or None
    stands = {r.get("standing") for r in json.loads(Path(x.effect).read_text())["rows"]} - {None}
    if mix is not None:
        EFFECT_STANDING = mix[0][2]["standing"]        # setup only; build_mix loads every type's own rows
    if len(stands) > 1 and EFFECT_STANDING is None:
        raise SystemExit(f"effect file has rows of several attacker standings {sorted(stands)}: choose one with "
                         f"--effect-standing (they must not be pooled)")
    if EFFECT_STANDING and x.attack_surface and x.attack_surface != "registered":
        st_prof = _asf.load(x.attack_surface)["standing"]
        if st_prof != EFFECT_STANDING:
            raise SystemExit(f"--effect-standing {EFFECT_STANDING} but --attack-surface {x.attack_surface} is a "
                             f"{st_prof}: the effect rows and the attacker would differ")
    S, base = load_effect(x.effect)
    if mix is not None:
        EFFECT_STANDING = None
    if x.scenarios:
        missing = sorted({t for r in pred["path"].unique() for t in r.split(">")} - set(base))
        if missing:
            raise SystemExit(f"effect file has no no-MTD reference for {missing}; drop those scenarios")
    U, gap, measured_in = load_resources(x.resources)
    h_src = {"rediscover_s": x.rediscover_s, "source": "argument" if x.rediscover_s is not None else "none"}
    if x.rediscover_from:
        from tifs.attacker.profiles import rediscover_from_runs
        hm = rediscover_from_runs(x.rediscover_from.split(","))
        if hm:
            x.rediscover_s = hm["median_s"]
            h_src = {"rediscover_s": hm["median_s"], "source": "measured", "p95_s": hm["p95_s"], "n": hm["n"],
                     "dirs": x.rediscover_from}
        else:
            h_src["note"] = "no measured recon runs found; kept --rediscover-s"
    if x.attacker == "A2":
        from attacker_env import ProfileEnv, load_countermoves
        counter = load_countermoves(x.countermoves)
        env = ProfileEnv(pred, S, base, U, gap, profile="A2", rediscover_s=x.rediscover_s,
                         attack_budget_s=x.attack_budget_s, counter=counter)
        h_src.update(attacker="A2", attack_budget_s=x.attack_budget_s, countermoves=counter,
                     countermoves_file=x.countermoves or None)
    else:
        env = TraceEnv(pred, S, base, U, gap, rediscover_s=x.rediscover_s)
        h_src["attacker"] = "A1"
    env.stop_rule = x.stop_rule
    if x.attacker == "A1":
        env.profile = x.train_profile
        env.retry_base_failures = not x.legacy_a2_base
    h_src["train_profile"], h_src["a2_retries_base_failures"] = x.train_profile, not x.legacy_a2_base
    if x.reward is None:
        x.reward = "R" if x.action_space == "rate" else "breach"
    env.reward_kind = x.reward
    env.eval_reps = x.eval_reps
    if x.n_folds or x.split_seed:
        env.train_runs, env.test_runs = split_runs(env.all_runs, seed=x.split_seed, n_folds=x.n_folds, fold=x.fold)
        env.runs = env.train_runs
    h_src["split"] = {"n_folds": x.n_folds, "fold": x.fold, "split_seed": x.split_seed, "eval_reps": x.eval_reps,
                      "crn": "named-draw table (TraceEnv._u)"}
    env.obs_mask = None if x.obs_mask == "none" else x.obs_mask
    env.retries = x.retries
    h_src["obs_mask"] = x.obs_mask
    if mix is not None and not x.timing_model:
        raise SystemExit("--attack-surface-mix needs --timing-model")
    if x.timing_model:
        tm = json.loads(Path(x.timing_model).read_text())
        pl = {m: v["p"] for m, v in tm["p_learn"]["topports"].items()}
        extra = [0.0]
        if x.recon_capability == "fullscan":
            pl.update({m: v["p"] for m, v in tm["p_learn"]["fullscan"].items()})
            extra = tm["recon_extra_fullscan_s"]["samples"]
        # attacker standing: an allow-listed Wi-Fi member (PSK holder; the effect matrix's attacker) keeps reaching
        # the CC's published address, which ip_shuffle exempts members from, so ip_shuffle keeps its measured effect
        # (none: wifi_path_v3_allowdev, 7/7 achieved) and only the port hops follow the timing race; an outsider
        # (not allow-listed, the timing race's wired attacker) also races ip_shuffle
        moving = dict(TraceEnv.ENDPOINT_MOVING)
        if x.attacker_standing == "member" and x.ip_shuffle_design == "legacy":
            moving.pop("ip_shuffle")                   # keyed design: no exemption, the member races it too
        if x.observe_delay is not None:
            pl.update({m: 1.0 for m in moving})        # an observer learns the moved endpoint from the traffic
        miss = sorted(str(g["run_id"].iloc[0]) for g in env.all_runs
                      if "recon_scan" in g["path"].iloc[0].split(">") and str(g["run_id"].iloc[0]) not in tm["recon"])
        if miss:
            raise SystemExit(f"timing model has no recon times for {len(miss)} runs with a recon step "
                             f"(e.g. {miss[:3]}): their port hops would never work")
        env.timing = {"a": tm["a"], "recon": tm["recon"], "p_learn_used": pl, "recon_extra_samples": extra,
                      "moving": moving, "observe_delay_s": x.observe_delay, "overlap_s": x.hop_overlap,
                      "move_model": x.move_model, "relearn_s": tm.get("relearn_s")}
        h_src["timing_model"] = {"file": x.timing_model, "a": tm["a"], "recon_capability": x.recon_capability,
                                 "p_learn": pl, "attacker_standing": x.attacker_standing,
                                 "timing_mechanisms": sorted(moving), "observe_delay_s": x.observe_delay,
                                 "overlap_s": x.hop_overlap, "move_model": x.move_model}
    if surf is not None:
        env.timing, h_src["attack_surface"] = surface_timing(surf, tm, env.timing, x)
        env.surface = surf
    if mix is not None:
        build_mix(env, mix, tm, x, h_src, pred)
    env.breach_rule, env.decoy_model = x.breach_rule, x.decoy_model
    h_src["fidelity"] = {"breach_rule": x.breach_rule, "decoy_model": x.decoy_model}
    if x.endpoint_ambiguity:
        amb = json.loads(Path(x.endpoint_ambiguity).read_text())
        env.ambiguity = {"q_misid": float(amb["q_misid"]["p"]), "p_web_relearn": float(amb["p_web_relearn"]["p"])}
        h_src["fidelity"]["endpoint_ambiguity"] = {"file": x.endpoint_ambiguity, **env.ambiguity,
                                                   "fitted_on": amb.get("fitted_on")}
    if x.eval_context or x.eval_scenarios:
        keep_sc = set(x.eval_scenarios.split(",")) if x.eval_scenarios else None
        sel = [g for g in env.test_runs if (not x.eval_context or str(g["context"].iloc[0]) == x.eval_context)
               and (keep_sc is None or run_scenario(g) in keep_sc)]
        if not sel:
            raise SystemExit("--eval-context / --eval-scenarios leave no held-out run")
        h_src["eval_filter"] = {"context": x.eval_context or None, "scenarios": sorted(keep_sc) if keep_sc else None,
                                "n_test_runs_before": len(env.test_runs), "n_test_runs_after": len(sel)}
        env.test_runs = sel
    global DECODE
    DECODE = x.decode
    h_src["stop_rule"] = x.stop_rule
    env.exclude = set(m for m in x.exclude.split(",") if m)
    if x.only:
        keep = set(m for m in x.only.split(",") if m)
        if keep - set(MECHS):
            raise SystemExit(f"--only: unknown mechanisms {sorted(keep - set(MECHS))}")
        env.exclude |= set(MECHS) - keep
    if x.force_on:
        env.forced = np.zeros(M, dtype=int)
        for spec in x.force_on.split(","):
            m, _, l = spec.partition("@")
            if m not in MECHS or float(l or 1.0) not in LEVELS or m in env.exclude:
                raise SystemExit(f"--force-on {spec}: unknown or excluded mechanism / level")
            env.forced[MECHS.index(m)] = LEVELS.index(float(l or 1.0))
    h_src["forced_on"] = x.force_on or None
    h_src["mech_rows"] = MECH_ROWS or None
    h_src["ip_shuffle_design"] = x.ip_shuffle_design
    h_src["effect_capability"] = x.effect_capability or None
    h_src["effect_standing"] = x.effect_standing or None
    if x.unmeasured_levels is None:
        x.unmeasured_levels = "mask" if (x.action_space == "rate" and x.static_intensity == "continuous") else "fallback"
    if x.unmeasured_levels == "mask":
        # a level with no effect row of its own is not used (continuous intensity then time-shares between the
        # measured levels around it); timing-race mechanisms are judged by the race, not by effect rows
        timed = set((env.timing or {}).get("moving", {})) if x.action_space == "rate" else set()
        lm = np.ones((M, L), dtype=bool)
        for i, m in enumerate(MECHS):
            if m in timed:
                continue
            for j in range(1, L):
                lm[i, j] = any(k[0] == m and k[1] == LEVELS[j] for k in env.S)
        env.level_measured = lm
        h_src["unmeasured_levels_masked"] = {MECHS[i]: [LEVELS[j] for j in range(1, L) if not lm[i, j]]
                                             for i in range(M) if not lm[i, 1:].all()}
    h_src["unmeasured_levels"] = x.unmeasured_levels
    env._masks = {"flight": env.mask(True), "ground": env.mask(False)}
    techs = {t for g in env.all_runs for t in g["path"].iloc[0].split(">")}
    env.base_ctx = load_effect_base_ctx(x.effect)
    if getattr(env, "types", None):
        env.set_type(env.mix_w[0][0])
        for nm, t in env.types.items():                # every type's own rows must cover the cells
            # typed traces: only the techniques this type's own traces contain (a member trace has no link_flood)
            techs_t = ({tc for g in env.all_runs if str(g["attacker_type"].iloc[0]) == nm
                        for tc in g["path"].iloc[0].split(">")} if env.typed else techs)
            miss_t = missing_effect_cells(t["S"], t["base"], techs_t, env._masks, t["base_ctx"],
                                          top_only=(set(t["timing"]["moving"]) & set(rp_movers()))
                                          if x.action_space == "rate" else set())
            if miss_t and x.missing_effect == "refuse":
                raise SystemExit(f"--attack-surface-mix {nm}: {len(miss_t)} cells have no measured effect of this "
                                 f"standing (e.g. {miss_t[:4]})")
        env.type_rep = type_rep_factors(env)
        h_src["attack_surface_mix_eval_rep_factor"] = env.type_rep
    h_src["no_mtd_rate_per_context"] = {f"{t}|{c}": v for (t, c), v in sorted(env.base_ctx.items())}
    # rate action: the movers' effect rows are read at their top allowed level only (RateEnv.step sets it; the
    # rate itself acts through the timing race and the per-level COST rows, rate_policy._use_at)
    movers = (set((env.timing or {}).get("moving", {})) & set(rp_movers())) if x.action_space == "rate" else set()
    # mixed population: checked per type above (each type's rows, each type's techniques)
    miss = ([] if getattr(env, "types", None) else
            missing_effect_cells(env.S, env.base, techs, env._masks, env.base_ctx, top_only=movers))
    h_src["missing_effect_cells"] = {"policy": x.missing_effect, "cells": [list(c) for c in miss]}
    # the rate action's cost line interpolates the movers' per-level cost rows (rate_policy._use_at): a level with
    # no cost row reads as 0 use there and would understate the cost of mid rates
    miss_cost = sorted(f"{m}@{l:g}" for m in movers for j, l in enumerate(LEVELS) if j > 0
                       and not measured_in.get(m, {}).get(str(l)))
    h_src["missing_cost_rows"] = miss_cost
    if miss_cost and x.missing_effect == "refuse":
        raise SystemExit(f"rate action: no cost row for {miss_cost} (the move-rate cost is interpolated through every "
                         f"level). Measure them, or pass --missing-effect zero to accept 0 use there")
    if miss and x.missing_effect == "refuse":
        raise SystemExit(f"{len(miss)} choosable mechanism x technique cells have no measured effect and would be read "
                         f"as 0 (e.g. {miss[:4]}). Re-measure them, --exclude the mechanism, or pass "
                         f"--missing-effect zero to accept effect 0 (listed in the report)")
    h_src["excluded_mechanisms"] = sorted(env.exclude)
    env.val_runs = []
    if x.val_frac > 0:
        # validation runs split off the training runs (per scenario): used only to pick the seed to deploy, so the
        # held-out test runs stay untouched by any selection
        env.train_runs, env.val_runs = split_runs(env.train_runs, test_frac=x.val_frac, seed=1)
        env.runs = env.train_runs
    rate = x.action_space == "rate"
    if x.tick_s is None:
        x.tick_s = 12 if x.decision == "event" else 1
    if rate and env.forced is not None and any(env.forced[i] > 0 and MECHS[i] in MOVING for i in range(M)):
        raise SystemExit("--force-on with --action-space rate: only static mechanisms can be forced (a moving one "
                         "takes its rate from the policy)")
    if rate and x.decision == "event" and x.tick_s <= x.confirm:
        raise SystemExit(f"--decision event with --tick-s {x.tick_s} <= --confirm {x.confirm}: the fallback tick fires "
                         "before any CTI change can be confirmed, so event decisions equal tick decisions")
    if rate:
        import rate_policy as rp
        env = rp.RateEnv.wrap(env, rho_max=x.rho_max, schedule=x.rate_schedule, decision=x.decision,
                              tick_s=x.tick_s, confirm=x.confirm, p_conf=x.p_conf,
                              exposure_techs=[t for t in x.exposure_techs.split(",") if t],
                              static=x.static_intensity)
        h_src["action_space"] = {
            "kind": "rate", "moving": [MECHS[i] for i in env.mov], "schedule": x.rate_schedule,
            "rho_max": x.rho_max, "rho_max_source": ("measured range (fastest level 20 s)" if x.rho_max <= 0.05 + 1e-12
                                                     else "extrapolated beyond the fastest measured level (assumption)"),
            "static_intensity": x.static_intensity, "decision": x.decision, "tick_s": x.tick_s, "confirm": x.confirm, "p_conf": x.p_conf,
            "exposure_techs": sorted(env.exposure_techs),
            "myopic_constants": {"rescan_s": rp.RESCAN_S, "retry_s": rp.RETRY_S, "stage_wait_s": rp.STAGE_WAIT_S,
                                 "source": "docs/RECON_AS_IMPLEMENTED.md (closed loop 2), tifs/scenario_runner.py"}}
    else:
        h_src["action_space"] = {"kind": "levels"}
    if x.gamma is None:
        x.gamma = 1.0 if rate else 0.995
    h_src["gamma"] = x.gamma
    h_src["rate_training"] = {"logprob": x.rate_logprob, "init_std": x.rate_init_std, "init": x.ppo_init,
                              "gae_lambda": x.gae_lambda, "eps_per_iter": x.eps_per_iter}
    trainer = ((lambda env_, B_, **kw: rp.train_rate(env_, B_, iters=kw["iters"], seed=kw["seed"],
                                                     use_price=kw["use_price"], gamma=x.gamma,
                                                     init=kw.get("init"), logprob=x.rate_logprob,
                                                     init_std=x.rate_init_std, lam_gae=x.gae_lambda,
                                                     eps_per_iter=x.eps_per_iter)) if rate else
               (lambda env_, B_, **kw: train(env_, B_, gamma=x.gamma, **kw)))
    policy_of = rp.rate_policy if rate else net_policy
    keep =np.array([m not in env.exclude for m in MECHS])
    corr = np.corrcoef(np.vstack([U[c][:, 1:].reshape(-1, len(RESOURCES)) for c in CONTEXTS]).T)
    rep = {"measured": {"resource_use_per_level": {c: {m: {str(l): dict(zip(RESOURCES, U[c][i, j].round(5).tolist()))
                                                           for j, l in enumerate(LEVELS)} for i, m in enumerate(MECHS)}
                                                   for c in CONTEXTS},
                        # flight values: the closed loop builds its flight mask from this field
                        "c2_gap_s": {m: dict(zip(map(str, LEVELS), gap["flight"][i].round(2).tolist()))
                                     for i, m in enumerate(MECHS)},
                        "c2_gap_s_ground": {m: dict(zip(map(str, LEVELS), gap["ground"][i].round(2).tolist()))
                                            for i, m in enumerate(MECHS)},
                        "measured_in_context": measured_in,
                        "resource_correlation": {a: dict(zip(RESOURCES, np.nan_to_num(corr[i]).round(3).tolist()))
                                                 for i, a in enumerate(RESOURCES)},
                        "max_use_all_mechanisms": dict(zip(RESOURCES, env.scale.tolist())),
                        "stop_prob": {f"{m}@{l}|{t}": v for (m, l, t), v in S.items()}, "achieve_no_mtd": base},
           "rediscover_s": x.rediscover_s, "attacker_model": h_src, "levels": LEVELS, "resources": RESOURCES,
           "decode": x.decode, "warm_start": x.warm_start, "stop_rule": x.stop_rule, "use_price": x.use_price,
           "reward": x.reward, "dual_det_every": x.dual_det_every,
           "runs": {"train": [str(g["run_id"].iloc[0]) for g in env.train_runs],
                    "test": [str(g["run_id"].iloc[0]) for g in env.test_runs],
                    "val": [str(g["run_id"].iloc[0]) for g in env.val_runs],
                    "dropped_incomplete": env.dropped},
           "notes": ["decision after window t acts on window t+1",
                     ("breach = every kill-chain step succeeded" if x.breach_rule == "all_steps" else
                      "breach = the final kill-chain step succeeded (testbed rule)")
                     + "; one stop draw per mechanism per step",
                     "evaluation on held-out runs with common random numbers across policies",
                     "with rediscover_s = None the moving-mechanism effect does not depend on intensity "
                     "(the scripted attacker never re-discovers), so the lowest affordable level is optimal: "
                     "intensity trade-offs are meaningful in the --rediscover-s runs",
                     "shadow price = averaged lambda of the last 50 iterations, in breach probability per unit "
                     "of time-averaged use (fraction of the all-mechanisms-at-max use)"]}
    pt_b = env.pt.index("pt_benign")
    net_i = np.array([L - 1 if m in NETWORK else 0 for m in MECHS]) * keep
    rep["baselines"] = {
        "no_mtd": evaluate(env, static_policy(np.zeros(M, dtype=int))),
        "static_all_0.5": evaluate(env, static_policy(np.full(M, 1) * keep)),
        "static_all_1.0": evaluate(env, static_policy(np.full(M, L - 1) * keep)),
        "static_network_1.0": evaluate(env, static_policy(net_i)),
        "threshold_rule_1.0": evaluate(env, threshold_policy(np.full(M, L - 1) * keep, pt_b))}
    if x.static_check:
        # is a learned policy's gain only a better STATIC vector than the greedy search found?  Evaluate given vectors
        # ("mech=level,..." separated by ';') and a wider search: random feasible vectors on the training runs, the
        # best then improved one coordinate at a time (any level, up or down); held-out evaluation of the winners
        out_s = {}
        for frac in [float(v) for v in x.budgets.split(",")]:
            B = np.full(len(RESOURCES), frac)
            res_f = {}
            for spec in [s for s in x.static_check.split(";") if s and s != "search"]:
                lv = np.zeros(M, dtype=int)
                for kv in spec.split(","):
                    k, v = kv.split("=")
                    lv[MECHS.index(k)] = int(np.argmin(np.abs(np.array(LEVELS) - float(v))))
                res_f[spec] = evaluate(env, static_policy(lv * keep), budgets=B)
            if "search" in x.static_check.split(";"):
                rng = np.random.default_rng(0)
                best_lv, best_ev = None, None
                for _ in range(x.static_samples):
                    lv = rng.integers(0, L, M) * keep * (rng.random(M) < 0.5)
                    ev = evaluate(env, static_policy(lv), runs=env.train_runs, reps=2, budgets=B)
                    if ev["feasible_all"] and (best_ev is None or ev["breach"] < best_ev["breach"]):
                        best_lv, best_ev = lv, ev
                improved = best_lv is not None
                while improved:
                    improved = False
                    for i in range(M):
                        for j in range(L):
                            if j == best_lv[i] or not keep[i]:
                                continue
                            lv = best_lv.copy(); lv[i] = j
                            ev = evaluate(env, static_policy(lv), runs=env.train_runs, reps=2, budgets=B)
                            if ev["feasible_all"] and ev["breach"] < best_ev["breach"] - 1e-9:
                                best_lv, best_ev, improved = lv, ev, True
                if best_lv is not None:
                    res_f["search_best"] = {"levels": dict(zip(MECHS, np.array(LEVELS)[best_lv].tolist())),
                                            "train": {k: best_ev[k] for k in ("breach", "resource_use")},
                                            "heldout": evaluate(env, static_policy(best_lv), budgets=B)}
            out_s[str(frac)] = res_f
            for k, v in res_f.items():
                h = v.get("heldout", v)
                print(frac, k, "breach", h["breach"], "feasible", h.get("feasible_all"),
                      {a: round(b, 3) for a, b in h["resource_use"].items()}, flush=True)
        (out / "static_check.json").write_text(json.dumps(out_s, indent=1))
        return
    rep["ppo"] = {}
    for frac in [float(v) for v in x.budgets.split(",")]:
        B = np.full(len(RESOURCES), frac)
        env.budgets = B                       # used only by the on_mass_proj decoding of the PPO policy
        skip = bool(x.seed_list and x.skip_baselines)
        # training-only process (--skip-baselines): the baselines do not depend on the seed (training reseeds
        # env.rng and torch; evaluations use their own generators), so the --from-seed-dirs merge computes them
        lv_s = None
        if not skip:
            lv_s, _ = best_static(env, B)
            best = {"levels": dict(zip(MECHS, np.array(LEVELS)[lv_s].tolist()))}
            best["static"] = evaluate(env, static_policy(lv_s), budgets=B)
            best["threshold"] = evaluate(env, threshold_policy(lv_s, pt_b), budgets=B)
            rep["baselines"][f"best_feasible_static_f{frac}"] = best
            lv_t, _ = best_static(env, B, make=lambda lv: threshold_policy(lv, pt_b))
            rep["baselines"][f"best_feasible_threshold_f{frac}"] = {
                "levels": dict(zip(MECHS, np.array(LEVELS)[lv_t].tolist())),
                "threshold": evaluate(env, threshold_policy(lv_t, pt_b), budgets=B)}
            rep["baselines"][f"urs_f{frac}"] = {"epoch_s": x.urs_epoch,
                                                "urs": evaluate(env, urs_policy(x.urs_epoch), budgets=B)}
            if rate:
                # best constant rates (FlipIt-style, no CTI) and the closed-form myopic CTI rate policy, static mechanisms
                # at the best static vector; both chosen on the training runs
                fine = x.const_rate_search == "fine"
                rho_c, _, lv_c = rp.best_constant_rate(env, B, lv_s, fine=fine, tune_static=fine)
                rep["baselines"][f"constant_rate_f{frac}"] = {
                    "rho": dict(zip([MECHS[i] for i in env.mov], rho_c)), "search": x.const_rate_search,
                    "static_levels": {MECHS[i]: (float(lv_c[i]) if env.cont else LEVELS[int(lv_c[i])]) for i in env.stat},
                    "constant_rate": evaluate(env, rp.constant_rate_policy(rho_c, lv_c), budgets=B)}
                # continuous static intensity: the myopic rule's static part is the constant baseline's tuned intensities
                # (the closed form covers the moving mechanisms only); levels mode keeps the registered best static
                st_my = lv_c if env.cont else lv_s
                mu_my, _ = rp.best_myopic(env, B, st_my, fine=fine)
                rep["baselines"][f"myopic_rate_f{frac}"] = {
                    "mu": mu_my, "search": x.const_rate_search, "mu_trace": getattr(env, "_myopic_trace", None),
                    "myopic_rate": (evaluate(env, rp.myopic_rate_policy(mu_my, st_my), budgets=B)
                                                 if mu_my is not None else None)}
        res, nets = [], []
        seed_list = [int(v) for v in x.seed_list.split(",")] if x.seed_list else range(x.seeds)
        seed_dirs = [Path(v) for v in x.from_seed_dirs.split(",") if v]
        for s in seed_list:
            saved = next((d / f"seed_f{frac}_s{s}.pt" for d in seed_dirs if (d / f"seed_f{frac}_s{s}.pt").exists()),
                         None)
            if seed_dirs and saved is None:
                raise SystemExit(f"--from-seed-dirs: no seed_f{frac}_s{s}.pt in {x.from_seed_dirs}")
            if saved is not None:
                sv = torch.load(saved, weights_only=False)
                net, ev = sv["net"], sv["ev"]
                res.append(ev)
                nets.append(net)
                for f in (f"hist_f{frac}_s{s}.csv", f"policy_f{frac}_s{s}.json",
                          f"rate_policy_f{frac}_s{s}.pt", f"rate_policy_f{frac}_s{s}.json"):
                    if (saved.parent / f).exists():
                        (out / f).write_bytes((saved.parent / f).read_bytes())
                continue
            env.rng.seed(s)
            init = ppo_init_point(x, rep, frac, env) if rate and x.ppo_init == "constant" else None
            net, hist, lam = trainer(env, B, iters=x.iters, seed=s,
                                   warm=lv_s if x.warm_start == "static" else None, use_price=x.use_price,
                                   dual_det_every=x.dual_det_every, **({"init": init} if init else {}))
            ev = {"stochastic": evaluate(env, policy_of(net, False), budgets=B),
                  "greedy": evaluate(env, policy_of(net, True), budgets=B),
                  "train_runs_stochastic": evaluate(env, policy_of(net, False), runs=env.train_runs, reps=5, budgets=B),
                  "train_runs_greedy": evaluate(env, policy_of(net, True), runs=env.train_runs, reps=5, budgets=B),
                  "val_greedy": (evaluate(env, policy_of(net, True), runs=env.val_runs, reps=10, budgets=B)
                                 if env.val_runs else None),
                  "shadow_price": dict(zip(RESOURCES, lam.round(4).tolist()))}
            if rate:                                  # representability: is a bound (u = 1) reached when chosen?
                ev["z_stats"] = rp.z_stats(net, env, env.test_runs)
            if init is not None:                      # the start point itself, evaluated like the trained policy
                net0 = rp.RateNet(env.obs_dim, len(RESOURCES), len(env.cat), len(env.mov) + len(env.cont))
                rp.init_at(net0, env, *init)
                ev["init_greedy"] = {k: v for k, v in evaluate(env, policy_of(net0, True), budgets=B).items()
                                     if k in ("R", "breach", "resource_use", "feasible_all", "mean_intensity")}
            ev.update({k: ev["greedy"][k] for k in ("breach", "resource_use")})   # deployed policy, as before
            res.append(ev)
            pd.DataFrame(hist).to_csv(out / f"hist_f{frac}_s{s}.csv", index=False)
            export_numpy(net, out / f"policy_f{frac}_s{s}.json")
            if rate:                                  # weights + layout for the testbed controller (rate_runtime.py)
                import rate_runtime as rr
                rr.export_rate_policy(env, net, out / f"rate_policy_f{frac}_s{s}")
            nets.append(net)
            if x.seed_list:
                torch.save({"net": net, "ev": ev, "seed": s, "budget": frac}, out / f"seed_f{frac}_s{s}.pt")
        if x.seed_list:
            continue                          # selection and comparisons need every seed: done by --from-seed-dirs
        rep["ppo"][str(frac)] = {
            "seeds": res,
            "breach_mean": float(np.mean([r["breach"] for r in res])),
            "breach_stochastic": mean_ci([r["stochastic"]["breach"] for r in res]),
            "breach_greedy": mean_ci([r["greedy"]["breach"] for r in res]),
            "feasible_share_stochastic": float(np.mean([r["stochastic"]["feasible_all"] for r in res])),
            "feasible_share_greedy": float(np.mean([r["greedy"]["feasible_all"] for r in res])),
            "resource_use_mean": {k: float(np.mean([r["resource_use"][k] for r in res])) for k in RESOURCES},
            "shadow_price": {k: mean_ci([r["shadow_price"][k] for r in res]) for k in RESOURCES},
            "shadow_price_mean": {k: float(np.mean([r["shadow_price"][k] for r in res])) for k in RESOURCES},
            "vs_best_feasible_static": float(np.mean([r["greedy"]["breach"] for r in res]) - best["static"]["breach"])}
        # deployable seed selection, fixed before looking at test results (training seeds are unstable): among the
        # seeds whose greedy policy is budget-feasible on the selection runs (validation runs if --val-frac, else the
        # training runs), the one with the MEDIAN selection breach (lower median for an even count); its held-out
        # result is the one to report.  The best-on-selection seed is reported alongside.
        key = "val_greedy" if env.val_runs else "train_runs_greedy"
        # ties (frequent: few selection episodes) are broken by the lower mean resource use on the selection runs,
        # then by the seed number; the number of seeds tied with the pick is reported (EXPERIMENT_AUDIT finding 6)
        # the selection metric follows the training objective: breach, or 1 - R when R is the reward (R primary)
        sel = "breach" if env.reward_kind != "R" else "1-R"
        crit = (lambda e: e["breach"]) if sel == "breach" else (lambda e: 1.0 - e["R"])
        cand = sorted((crit(r[key]), float(np.mean(list(r[key]["resource_use"].values()))), i)
                      for i, r in enumerate(res) if r[key]["feasible_all"])
        P = rep["ppo"][str(frac)]
        P["selection"] = {"rule": f"median {key} {sel} among {key}-feasible seeds; ties: lower mean use, then seed",
                          "n_candidates": len(cand)}
        if cand:
            med = cand[(len(cand) - 1) // 2]
            P["selection"]["n_tied_with_median"] = int(sum(abs(c[0] - med[0]) < 1e-12 for c in cand))
            P["selection"]["n_tied_with_best"] = int(sum(abs(c[0] - cand[0][0]) < 1e-12 for c in cand))
            for tag, (_, _, i_sel) in (("selected_median", med), ("selected_best", cand[0])):
                P[tag] = {"seed": i_sel, "selection_breach": res[i_sel][key]["breach"],
                          "selection_R": res[i_sel][key].get("R"),
                          "heldout_greedy": res[i_sel]["greedy"]["breach"],
                          "heldout_greedy_feasible": res[i_sel]["greedy"]["feasible_all"],
                          "mean_intensity": res[i_sel]["greedy"]["mean_intensity"],
                          "heldout_eval": {k: v for k, v in res[i_sel]["greedy"].items() if k != "breach_ep"},
                          "policy": f"policy_f{frac}_s{i_sel}.json",
                          "paired_vs": {nm: paired(res[i_sel]["greedy"]["breach_ep"], ref["breach_ep"],
                                                   clusters=ref["run_ep"])
                                        for nm, ref in (("best_static", best["static"]),
                                                        ("best_threshold", rep["baselines"][f"best_feasible_threshold_f{frac}"]["threshold"]),
                                                        ("urs", rep["baselines"][f"urs_f{frac}"]["urs"]))
                                        + ((("constant_rate", rep["baselines"][f"constant_rate_f{frac}"]["constant_rate"]),)
                                           + ((("myopic_rate", rep["baselines"][f"myopic_rate_f{frac}"]["myopic_rate"]),)
                                              if rep["baselines"][f"myopic_rate_f{frac}"]["myopic_rate"] else ())
                                           if rate else ())}}
        if cand and rate:
            # paired R (primary endpoint, RATE_RETRAIN_PLAN §5; added 2026-12-23 before any outcome was viewed):
            # PPO minus each baseline on the held-out episodes, trajectory-cluster bootstrap; Holm over the two
            # primary comparisons (constant_rate, myopic_rate) only; best_static and urs are secondary, unadjusted
            for tag in ("selected_median", "selected_best"):
                i_sel = P[tag]["seed"]
                gq = res[i_sel]["greedy"]
                if "R_ep" not in gq:          # seed loaded from a run without R_ep: same CRN evaluation, recomputed
                    gq = evaluate(env, policy_of(nets[i_sel], True), budgets=B)
                    assert abs(gq["R"] - res[i_sel]["greedy"]["R"]) < 1e-12 and gq["breach"] == res[i_sel]["greedy"]["breach"]
                refs = {"constant_rate": rep["baselines"][f"constant_rate_f{frac}"]["constant_rate"],
                        "myopic_rate": rep["baselines"][f"myopic_rate_f{frac}"]["myopic_rate"],
                        "best_static": best["static"], "urs": rep["baselines"][f"urs_f{frac}"]["urs"]}
                pr = {nm: paired_R(gq["R_ep"], ref["R_ep"], clusters=ref["run_ep"])
                      for nm, ref in refs.items() if ref is not None}
                for nm, ref in refs.items():
                    if ref is not None:
                        pr[nm]["breach_diff"] = paired(gq["breach_ep"], ref["breach_ep"], clusters=ref["run_ep"])
                        pr[nm]["ppo_R"], pr[nm]["baseline_R"] = gq["R"], ref["R"]
                prim = {nm: pr[nm]["p_cluster"] for nm in ("constant_rate", "myopic_rate") if nm in pr}
                for nm, pa in holm(prim).items():
                    pr[nm]["p_holm"] = pa
                    pr[nm]["primary"] = True
                P[tag]["paired_R_vs"] = pr
                P[tag]["ppo_feasible_all"] = gq["feasible_all"]
        if x.attacker_levels and cand:
            # attacker levels (pre-registered 2026-12-17 15:10): the deployed (selected-median) PPO and the baselines
            # against A1 (scripted), A2 (retries a blocked step, see TraceEnv._retry_ok) and A3 (A2 + the scenario
            # with the highest breach against that policy on the training runs, reported on its held-out runs)
            i_sel = P["selected_median"]["seed"]
            pols = {"no_mtd": static_policy(np.zeros(M, dtype=int)), "best_static": static_policy(lv_s),
                    "ppo": policy_of(nets[i_sel], True), "urs": urs_policy(x.urs_epoch)}
            if rate:
                pols["constant_rate"] = rp.constant_rate_policy(rho_c, lv_c)
                if mu_my is not None:
                    pols["myopic_rate"] = rp.myopic_rate_policy(mu_my, st_my)
            if env.obs_mask is None:
                pols["best_threshold"] = threshold_policy(lv_t, pt_b)
            AL = {}
            for prof in ("A1", "A2", "A3"):
                env.profile = "A1" if prof == "A1" else "A2"
                AL[prof] = {}
                for nm, pol in pols.items():
                    if prof == "A3":
                        tr = evaluate(env, pol, runs=env.train_runs, reps=5)
                        # best response chosen on training outcomes, among the scenarios this fold holds out (a
                        # flow with 3 runs has no held-out run in some folds; it cannot be evaluated there)
                        held = {run_scenario(g) for g in env.test_runs}
                        cand = sorted(s for s in tr["breach_by_scenario"] if s in held) or sorted(held)
                        sc = max(cand, key=lambda s: tr["breach_by_scenario"].get(s, -1.0))
                        ev = evaluate(env, pol, runs=[g for g in env.test_runs if run_scenario(g) == sc], budgets=B)
                        ev.update(best_response_scenario=sc, train_breach_by_scenario=tr["breach_by_scenario"],
                                  # attacker that knows the held-out outcome (upper bound, selection on test)
                                  heldout_breach_by_scenario=AL["A2"][nm]["breach_by_scenario"])
                    else:
                        ev = evaluate(env, pol, budgets=B)
                    AL[prof][nm] = ev
            env.profile = x.train_profile                 # back to the training profile for the next budget
            P["attacker_levels"] = AL
        # all seeds against the static optimum (seed-level, one-sample on the differences)
        d = np.array([r["greedy"]["breach"] for r in res]) - best["static"]["breach"]
        P["seeds_minus_best_static"] = {"values": d.round(4).tolist(), **mean_ci(d.tolist()),
                                        "n_below": int((d < 0).sum()), "n": int(len(d))}
        print(frac, json.dumps({k: rep["ppo"][str(frac)][k] for k in ("breach_greedy", "feasible_share_greedy",
                                                                       "vs_best_feasible_static")}), flush=True)
    rep["obs_layout"] = {"pt": env.pt, "ps": env.ps, "pn": env.pn,
                         "then": ["flight"] + [f"level_{m}" for m in MECHS], "levels": LEVELS}
    (out / "multi_mtd_ppo_report.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps({k: rep[k] for k in ("baselines", "ppo")}, indent=1)[:5000])


if __name__ == "__main__":
    main()
