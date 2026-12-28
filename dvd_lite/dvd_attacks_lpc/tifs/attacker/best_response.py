"""The L4 seeker's two choices as a best response to the defence it observes (docs/MTD_GAME.md).

In the game the defender commits to a policy and the attacker answers it.  The attacker does not know the move rate; it
estimates it from its own run and picks the action with the least expected loss of time.  Every number is measured by
the attacker during the run; before the first observation it behaves like L3.

  check before use   the endpoint worked t seconds ago and moves arrive at rate r (Poisson), so it is stale with
                     probability s = 1 - exp(-r t).  Looking first is worth it when s * (cost of a failed attempt) >
                     (cost of a look)
  order of scans     searching places one after the other with success probability q and cost c takes the least expected
                     time in the order of q / c, largest first (exchange argument: swapping two neighbours changes the
                     expected cost by c1 q2 - c2 q1)
"""
import math
from typing import Dict, List, Sequence


class BestResponse:
    def __init__(self, scans: Sequence[str] = ("ports", "address")):
        self.moves, self.watched_s = 0, 0.0
        self.fail_s: List[float] = []
        self.look_s: List[float] = []
        self.scans: Dict[str, Dict] = {m: {"tried": 0, "found": 0, "cost": []} for m in scans}

    # ---- what the attacker saw
    def saw_endpoint(self, since_s: float, alive: bool) -> None:
        """the endpoint was used or looked at since_s seconds after it was last known to be good"""
        self.watched_s += max(0.0, since_s)
        self.moves += not alive

    def failed_attempt(self, cost_s: float) -> None:
        self.fail_s.append(cost_s)

    def looked(self, cost_s: float) -> None:
        self.look_s.append(cost_s)

    def scanned(self, mode: str, found: bool, cost_s: float) -> None:
        x = self.scans[mode]
        x["tried"] += 1
        x["found"] += found
        x["cost"].append(cost_s)

    # ---- choices
    def rate(self) -> float:
        """moves per second.  Counts at most one move per observation, so it is a lower bound under fast moves."""
        return self.moves / self.watched_s if self.watched_s > 0 else 0.0

    def look_first(self, since_s: float) -> bool:
        if not self.fail_s or not self.look_s:
            return False
        stale = 1.0 - math.exp(-self.rate() * max(0.0, since_s))
        return stale * _mean(self.fail_s) > _mean(self.look_s)

    def scan_order(self) -> List[str]:
        """q with one success and one failure added (Laplace), so an untried scan is not ruled out; the given order
        until both have been tried"""
        if any(not x["tried"] for x in self.scans.values()):
            return list(self.scans)
        value = {m: (x["found"] + 1) / (x["tried"] + 2) / max(_mean(x["cost"]), 1e-3) for m, x in self.scans.items()}
        return sorted(self.scans, key=lambda m: -value[m])


def _mean(xs: List[float]) -> float:
    return sum(xs) / len(xs)
