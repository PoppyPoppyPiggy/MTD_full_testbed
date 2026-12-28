"""Decoy pool: which ports are MAVLink decoys at a given moment (used by mtd_internal/multi_mtd.py).

The decoys live in the same port range as the hopped MAVLink port and change with it, so an attacker who has worked
out which ports are decoys loses that knowledge at the next move.  The port the real service has just left becomes a
decoy too: the attacker's old endpoint still answers, but with a fake vehicle.

Intensity u in [0, 1] sets the NUMBER of decoys, n = round(u * DECOY_MAX).  An attacker who cannot tell the endpoints
apart picks the real one with probability 1 / (n + 1) per first try, so u moves the outcome gradually instead of
switching the decoy on and off.
"""
from typing import Iterable, List

from .hop import hop_port

DECOY_MAX = 8            # design value: first-try hit 1/9; 0, 2, 4, 8 are to be measured before it is used in a claim
# a lower intensity waits for the next port move, or this long when the port does not move: a decoy that disappears
# during a scan gives itself away.  Full scan measured at p95 87.8 s (results/recon_versions, OVERNIGHT_LOG 04:45).
DECOY_HOLD_S = 90.0


def decoy_count(u: float) -> int:
    return int(round(max(0.0, min(1.0, u)) * DECOY_MAX))


def decoy_ports(key: str, slot: int, n: int, taken: Iterable[int] = ()) -> List[int]:
    """The first n decoy ports of a slot.  Raising n only adds ports; ports in use by real services are skipped."""
    out, i, taken = [], 0, set(taken)
    while len(out) < n:
        p = hop_port(key, f"mav_decoy|{i}", 1.0, slot)
        if p not in taken and p not in out:
            out.append(p)
        i += 1
    return out
