#!/usr/bin/env python3
"""
Upper bound for an event-triggered move (coordinator question, 2026-12-23; EXPLORATORY, no training, no testbed run).

Question: could a defender that moves an endpoint right after the attacker's scan ends (instead of on the periodic
hop schedule) beat the best static vector on the corrected simulator?  Replay of the saved fold-0 policies with the
timing race replaced by an oracle, for the endpoint-moving mechanisms that are on:

  oracle_first   every first attempt after a sight is stale (a move lands between the sight and the connection,
                 whatever the dwell).  Retries after an A2 re-scan keep the measured race: the re-scan ends and the
                 retry connects 0.16 s later (median, closed loop 2, 629 re-scans), shorter than the 1 s CTI window
                 + 0.4 s grace in which the defender could even see the scan end, so a reactive move cannot reach it.
  oracle_all     also every retry is stale (P = 1): a defender with zero detection delay; not realisable here, the
                 largest effect endpoint moving can have against this attacker in this simulator.

Prints breach (last-step rule, all recorded flight runs of the closed-loop-2 flows) for PPO and the best static
vector under: the corrected simulator, oracle_first, oracle_all.  usage: oracle_event_move.py RUN_ROOT AMB.json OUT.json
[--cell MEASURED.json]
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "mtd"), str(HERE.parent)]
import multi_mtd_ppo as mm  # noqa: E402
import sim_fidelity_checks as chk  # noqa: E402
import sim_real_gap_a2 as gap  # noqa: E402

KEY = chk.KEY
ORIG_STALE = mm.TraceEnv.timing_stale
ORIG_RETRY = mm.TraceEnv._timing_retry_fail_p


def oracle_stale(self, i, k, tech):
    m = mm.MECHS[i]
    if self.endpoint(tech) not in self.ENDPOINT_MOVING[m] or self.on_since[i] is None:
        return False
    if self.timing["recon"].get(str(self.g["run_id"].iloc[0])) is None:
        return ORIG_STALE(self, i, k, tech)
    return True


def run(tag):
    out = gap.sim_analysis(Path(sys.argv[1]), Path(sys.argv[2]))
    r = {a: round(out[a][KEY]["breach"], 4) for a in chk.ARMS}
    r["ppo_minus_static"] = round(r["ppo"] - r["static_all"], 4)
    print(tag, r, flush=True)
    return r


def main():
    if "--cell" in sys.argv:
        chk._patch_effect()
        cells, _ = chk.measured_cells(sys.argv[sys.argv.index("--cell") + 1])
        chk.CELL_OVERRIDE.update(cells)
    res = {"exploratory": True, "measured_cell": "--cell" in sys.argv}
    res["corrected"] = run("corrected")
    mm.TraceEnv.timing_stale = oracle_stale
    res["oracle_first"] = run("oracle_first")
    mm.TraceEnv._timing_retry_fail_p = lambda self, i: 1.0
    res["oracle_all"] = run("oracle_all")
    mm.TraceEnv.timing_stale, mm.TraceEnv._timing_retry_fail_p = ORIG_STALE, ORIG_RETRY
    Path(sys.argv[3]).write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
