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
    R = rp.RateEnv
    o_reset, o_win, o_stale, o_retry = R.reset, R._on_window, R.timing_stale, R._retry_ok

    def active(self):
        return getattr(self, "atype", None) in types and self.timing is not None

    def reset(self, run=None):
        self._rho_recon = {}
        return o_reset(self, run)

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
        return o_stale(self, i, k, tech)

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
