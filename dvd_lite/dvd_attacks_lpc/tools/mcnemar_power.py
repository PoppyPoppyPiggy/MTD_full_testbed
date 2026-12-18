#!/usr/bin/env python3
"""Power of the two-sided exact McNemar test (alpha 0.05) for n paired blocks, discordance psi = P(only one arm
breached) and difference delta = p10 - p01 (EVAL_CRITERIA §1.2, Connor 1987 for the asymptotic n).

usage: mcnemar_power.py PSI DELTA [N ...]"""
import math
import sys

from scipy import stats


def exact_power(n, psi, delta, alpha=0.05):
    p10, p01 = (psi + delta) / 2, (psi - delta) / 2
    pw = 0.0
    for d in range(n + 1):                                 # d discordant blocks ~ Bin(n, psi)
        pd = stats.binom.pmf(d, n, psi)
        if d == 0 or pd < 1e-15:
            continue
        q = p10 / psi
        # reject when the two-sided exact binomial p <= alpha
        rej = [k for k in range(d + 1) if min(1.0, 2 * min(stats.binom.cdf(k, d, 0.5), stats.binom.sf(k - 1, d, 0.5))) <= alpha]
        pw += pd * sum(stats.binom.pmf(k, d, q) for k in rej)
    return pw


def connor_n(psi, delta, za=1.959964, zb=0.841621):
    return math.ceil((za * math.sqrt(psi) + zb * math.sqrt(psi - delta ** 2)) ** 2 / delta ** 2)


if __name__ == "__main__":
    psi, delta = float(sys.argv[1]), float(sys.argv[2])
    print(f"psi={psi} delta={delta} Connor n (power 0.8) = {connor_n(psi, delta)}")
    for n in map(int, sys.argv[3:]):
        print(f"  n={n}: exact power {exact_power(n, psi, delta):.3f}")
