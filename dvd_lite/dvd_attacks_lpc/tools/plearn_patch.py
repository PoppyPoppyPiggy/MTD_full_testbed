#!/usr/bin/env python3
"""
EVAL_CRITERIA §36: the member's p_learn of a keyed mover as a function of the move rate in force during its recon,
installed into PR 4's rate environment without editing PR 4 (mtd/rate_policy.RateEnv methods are wrapped here).

Rule (TraceEnv.timing_stale): a step is stale if the endpoint moved after the attacker's sight of it (_moved_since,
unchanged) OR the recon missed the endpoint although it did not move (learned ~ p_learn).  The registered p_learn
was measured at one rate (level 1.0, 20 s) and used at every rate; here learned[i] is redrawn on the same common
random number U_LEARN against p_learn_c(rho_recon), rho_recon = the rate of mechanism i in force at the episode's
recon windows (0 = off: no draw, as before), and every re-scan of a retry uses p_learn_c(rho now).
p_learn_c is the §36 measured CONDITIONAL rate (no move between sight and recon end), piecewise linear in rho
between the measured rates (PAVA-monotone when the levels differ), never extrapolated (rho is capped at rho_max).

  plearn_patch.py CODE_DIR PATCH_JSON -- <multi_mtd_ppo.py arguments>
PATCH_JSON: {"types": ["member_active"], "mech": {"ip_shuffle": {"rho": [0, ...], "p": [...]}}, "source": "..."}
"""
import json
import sys
from pathlib import Path

import numpy as np


def install(rp, mm, patch):
    types = set(patch["types"])
    fns = {}
    for m, d in patch["mech"].items():
        x, y = np.asarray(d["rho"], float), np.asarray(d["p"], float)
        if np.any(np.diff(x) <= 0) or np.any(np.diff(y) > 1e-12):
            raise SystemExit(f"{m}: p_learn_c points must be increasing in rho and non-increasing in p")
        lo, hi = x[0], x[-1]

        def f(r, x=x, y=y, lo=lo, hi=hi, m=m):
            if r < lo - 1e-12 or r > hi + 1e-9:
                raise SystemExit(f"{m}: rho {r} outside the measured range [{lo}, {hi}]")
            return float(np.interp(r, x, y))
        fns[mm.MECHS.index(m)] = (m, f)
    # §39 break term (only if the patch has one): a member step of the listed techniques, made while mechanism i
    # moves at rho > 0, that connected to the current endpoint ends without its effect with probability p_break(rho)
    # (a move during the technique); its own common random number U_BREAK(k, i)
    U_BREAK = 39
    brk = {}
    for m, d in (patch.get("break") or {}).items():
        x, y = np.asarray(d["rho"], float), np.asarray(d["p_break"], float)
        brk[mm.MECHS.index(m)] = (set(d["techniques"]), lambda r, x=x, y=y: float(np.interp(r, x, y)))
    R = rp.RateEnv
    o_reset, o_win, o_stale, o_retry = R.reset, R._on_window, R.timing_stale, R._retry_ok

    def active(self):
        return getattr(self, "atype", None) in types and self.timing is not None

    # §39b endpoint ambiguity of the member (only if the patch has one): with both port hops on, the member's scan
    # sees two unknown high ports and takes the web hop port for MAVLink with the measured q_misid (TraceEnv's
    # _ambiguity_stop rule, unchanged); its moved-web-port relearn is its own measured rate.  Other types keep the
    # environment's own setting (registered: off).
    amb = patch.get("ambiguity")
    amb_types = set(amb["types"]) if amb else set()

    def reset(self, run=None):
        self._rho_recon = {}
        if amb is not None and not hasattr(self, "_amb0"):
            self._amb0 = self.ambiguity
        out = o_reset(self, run)
        if amb is not None:
            self.ambiguity = ({"q_misid": amb["q_misid"], "p_web_relearn": amb["p_web_relearn"]}
                              if getattr(self, "atype", None) in amb_types and self.timing is not None else self._amb0)
        return out

    def _on_window(self, lv):
        o_win(self, lv)
        if active(self) and self._lab[self.t] == "recon_scan":
            for i in fns:
                if lv[i] > 0:
                    self._rho_recon[i] = float(self.rho[i])

    def timing_stale(self, i, k, tech):
        if active(self) and i in fns and self.on_since[i] is not None:
            r = self._rho_recon.get(i, float(self.rho[i]))
            self.learned[i] = self._u(self.U_LEARN, i) < fns[i][1](r)
        st = o_stale(self, i, k, tech)
        if not st and active(self) and i in brk and tech in brk[i][0] and self.on_since[i] is not None \
                and float(self.rho[i]) > 0:
            st = self._u(U_BREAK, k, i) < brk[i][1](float(self.rho[i]))
        return st

    def _retry_ok(self, i=None, k=None, tech=None, p=None):
        if not (active(self) and i in fns):
            return o_retry(self, i=i, k=k, tech=tech, p=p)
        m, f = fns[i]
        pr = self.timing.setdefault("p_learn_retry", {})
        old = pr.get(m)
        pr[m] = f(float(self.rho[i]))
        try:
            return o_retry(self, i=i, k=k, tech=tech, p=p)
        finally:
            if old is None:
                pr.pop(m, None)
            else:
                pr[m] = old

    R.reset, R._on_window, R.timing_stale, R._retry_ok = reset, _on_window, timing_stale, _retry_ok

    # §39d decoy x MAVLink hop (only if the patch has one): the member's endpoint rule takes the lowest port that
    # answered MAVLink in its last recon; with mav_port_hop on the real port is in 20000-59999 (tifs/hop.py) and the
    # decoy (5770) is the lowest.  So a member MAVLink step whose last recon window had mav_decoy > 0 AND mav_port_hop
    # on goes to the decoy with the measured p_dec if the decoy is still on at the step's first window (decoy off:
    # connection refused -> re-scan -> real port, as scenario_runner), and then fails with s_dec = 1 - P(reach |
    # decoy contact) / P(reach | no contact) on its own common random number U_DEC(k).  The effect-matrix decoy stop
    # (measured without a hop) is not drawn for such a step (no double count).
    dh = patch.get("decoy_hop")
    if dh is not None:
        U_DEC = 41
        dh_types = set(dh["types"])
        i_dec, i_hop = mm.MECHS.index("mav_decoy"), mm.MECHS.index("mav_port_hop")
        o_win2, o_reset2, o_amb, o_ndc = R._on_window, R.reset, R._ambiguity_stop, R._no_decoy_contact

        def dh_on(self):
            return getattr(self, "atype", None) in dh_types

        def reset2(self, run=None):
            self._dec_recon, self._dec_steps = False, set()
            return o_reset2(self, run)

        def win2(self, lv):
            o_win2(self, lv)
            if dh_on(self) and self._lab[self.t] == "recon_scan":
                self._dec_recon = bool(lv[i_dec] > 0 and lv[i_hop] > 0)    # the last recon window decides

        def amb2(self, k, tech, lv):
            o_amb(self, k, tech, lv)
            if dh_on(self) and self.endpoint(tech) == "router" and self._dec_recon and lv[i_dec] > 0:
                self._dec_steps.add(k)
                if self.alive.get(k) and self._u(U_DEC, k) < dh["p_dec"] * dh["s_dec"]:
                    self.alive[k] = False

        def ndc2(self, i, k, tech):
            if dh_on(self) and i == i_dec and k in getattr(self, "_dec_steps", ()):
                return True
            return o_ndc(self, i, k, tech)

        R._on_window, R.reset, R._ambiguity_stop, R._no_decoy_contact = win2, reset2, amb2, ndc2
    return fns


def main():
    code, pj = Path(sys.argv[1]), Path(sys.argv[2])
    argv = sys.argv[sys.argv.index("--") + 1:]
    sys.path[:0] = [str(code / "mtd"), str(code)]
    import multi_mtd_ppo as mm
    import rate_policy as rp
    patch = json.loads(pj.read_text())
    install(rp, mm, patch)
    print(f"plearn_patch: {pj} installed: {json.dumps(patch['mech'])}", flush=True)
    sys.argv = ["multi_mtd_ppo.py"] + argv
    mm.main()


if __name__ == "__main__":
    main()
