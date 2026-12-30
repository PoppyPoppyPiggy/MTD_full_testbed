"""What the attacker knows, item by item, and what each MTD mechanism makes worthless.

  item          learned from                   made stale by
  ------------  -----------------------------  ------------------------------------------------------
  address       recon, address sweep           ip_shuffle
  MAVLink port  port scan + probe              mav_port_hop (and ip_shuffle: address and port together)
  web port      port scan + HTTP reply         web_port_hop (and ip_shuffle)
  decoy or not  decoy check, failed effect     a new decoy set, or the service taking a decoy's port
  Wi-Fi key     cracked before the attack      wifi_psk_rot (refused in flight)
  collected     param_extract, mission_extract nothing: parameters, mission and passwords stay known

A move does not reset the attacker: only the changed item is wrong afterwards, and the attacker finds that out when
an attempt fails.  A decoy adds an item that is false from the start.  This class holds beliefs only.  Whether they are
true is computed from the MTD log after the run (tifs/metrics/progress.py knowledge_validity).
"""
import time
from typing import Callable, Dict, List, Optional

UNTRIED, WORKS, DECOY, NO_EFFECT, GONE = "untried", "works", "decoy", "no_effect", "gone"
USABLE = (WORKS, UNTRIED)


class Knowledge:
    def __init__(self, rng, clock: Callable[[], float] = time.time, published: Dict[str, int] = {}):
        """published: the port numbers in the documentation, tried before any other until one attempt there fails"""
        self.rng, self.clock, self.published = rng, clock, dict(published)
        self.endpoints: Dict[str, Dict[str, str]] = {"mavlink": {}, "web": {}}      # "host:port" -> belief
        self.hosts: List[str] = []
        self.collected: Dict[str, float] = {}
        self.history: List[Dict] = []

    # ---- learning
    def note(self, event: str, **kw) -> None:
        """One line of the knowledge log: the event and the endpoints in use after it."""
        self.history.append({"t": self.clock(), "event": event, **kw,
                             "mavlink": self.current("mavlink"), "web": self.current("web"),
                             "n_candidates": sum(b in USABLE for b in self.endpoints["mavlink"].values())})

    def learn(self, probes: Dict[str, Dict], http: Dict[str, List[int]], hosts: List[str], check_decoys=True) -> None:
        """A scan replaces what was known about the scanned hosts.  A port that was already tried in vain and is still
        there keeps its verdict."""
        self.hosts = [h for h in hosts] or self.hosts
        old = self.endpoints["mavlink"]
        new = {}
        for ep, p in probes.items():
            if p.get("mavlink"):
                flagged = check_decoys and p.get("verdict") == "decoy"
                was = old.get(ep, UNTRIED)
                new[ep] = DECOY if flagged else (UNTRIED if was == GONE else was)
        self.endpoints["mavlink"] = new
        self.endpoints["web"] = {f"{h}:{p}": WORKS for h, ps in http.items() for p in ps}
        self.note("scan", found=len(new), flagged=sum(b == DECOY for b in new.values()))

    def set(self, service: str, endpoint: str, belief: str) -> None:
        self.endpoints[service][endpoint] = belief
        if belief in (NO_EFFECT, GONE, DECOY) and endpoint.endswith(f":{self.published.get(service)}"):
            del self.published[service]
        self.note(belief, endpoint=endpoint, service=service)

    def forget_failures(self) -> None:
        """Every candidate failed: the attacker doubts the verdicts reached by trying and tries again."""
        for ep, b in self.endpoints["mavlink"].items():
            if b == NO_EFFECT:
                self.endpoints["mavlink"][ep] = UNTRIED

    # ---- use
    def current(self, service: str) -> Optional[str]:
        """The endpoint of the next attempt: one that worked, else the published port, else a random untried one
        (chosen once and kept)."""
        eps = self.endpoints[service]
        works = [e for e, b in eps.items() if b == WORKS]
        if works:
            return works[-1]
        untried = sorted(e for e, b in eps.items() if b == UNTRIED)
        if not untried:
            return None
        known = [e for e in untried if e.endswith(f":{self.published.get(service)}")]
        if known:
            return known[0]
        if getattr(self, "_pick", None) not in untried:
            self._pick = self.rng.choice(untried)
        return self._pick

    def known_ports(self) -> List[int]:
        return sorted({int(e.rpartition(":")[2]) for eps in self.endpoints.values() for e in eps})
