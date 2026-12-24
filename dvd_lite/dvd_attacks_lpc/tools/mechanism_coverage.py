#!/usr/bin/env python3
"""Which MTD mechanism stops which attack technique (MTD_MECHANISM_REDESIGN §6), from the effect matrix the sim
loads: stop probability per (mechanism@level, technique) and per context, with the no-MTD rate, plus the timing
mechanisms (endpoint moves judged by the timing race, not by the matrix).  Prints a table and writes JSON.

usage: python tools/mechanism_coverage.py EFFECT.json OUT.json [--mech-rows ip_shuffle=ip_shuffle_move]"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mtd"))
import multi_mtd_ppo as mm  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("effect")
    ap.add_argument("out")
    ap.add_argument("--mech-rows", default="")
    x = ap.parse_args()
    mm.MECH_ROWS = dict(kv.split("=", 1) for kv in x.mech_rows.split(",") if kv)
    S, base = mm.load_effect(x.effect)
    bctx = mm.load_effect_base_ctx(x.effect)
    techs = sorted({t for (_, _, t) in S} | set(base))
    rows = []
    for m in mm.MECHS:
        for t in techs:
            vals = {f"{l:g}": S[(m, l, t)] for l in mm.LEVELS[1:] if (m, l, t) in S}
            rows.append({"mech": m, "tech": t, "stop": vals,
                         "timing_race": m in mm.TraceEnv.ENDPOINT_MOVING and mm.TraceEnv.endpoint(None, t) is not None
                         if hasattr(mm.TraceEnv, "endpoint") else None})
    out = {"effect": x.effect, "mech_rows": mm.MECH_ROWS, "no_mtd_rate": base,
           "no_mtd_rate_per_context": {f"{t}|{c}": v for (t, c), v in bctx.items()}, "cells": rows}
    Path(x.out).write_text(json.dumps(out, indent=1))
    w = max(len(t) for t in techs)
    print(" " * 16 + "  ".join(t[:10].rjust(10) for t in techs))
    for m in mm.MECHS:
        cells = []
        for t in techs:
            v = S.get((m, 1.0, t))
            cells.append("    -     " if v is None else f"{v:10.2f}")
        print(f"{m:16s}" + "  ".join(cells))
    print("(stop probability at level 1.0; '-' not measured; endpoint moves also act through the timing race)")


if __name__ == "__main__":
    main()
