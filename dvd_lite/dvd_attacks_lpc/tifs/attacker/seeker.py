"""Seeker on the real testbed: the attacker of mtd/seeker_agent_v09.py, run with real tools instead of probabilities.

Kept from seeker_agent_v09 / v10
  goal        go as deep into the kill chain as possible until the time is up; no retry limit
  set-back    a service that has moved throws the attacker back to discovery for that service, not to the start
  levels      L0 .. L4, each doing everything the level below does
  decoys      cost time; higher levels recognise some of them

Changed, because the old code could not be measured
  success     an attempt succeeds when the tool has its effect on the vehicle (tifs/attacks/success.py), not by a draw
  forgetting  the old environment deleted the attacker's knowledge at the moment of a move.  A real attacker notices a
              move only when an attempt fails, so an item is dropped then (tifs/attacker/knowledge.py)
  levels      the old levels were rates without a source (discovery_rate, exploit_success, ...).  A level is now a set
              of things the attacker does; how much each one helps is an outcome, not an input

  L0 Script Kiddie   uses the published ports and keeps knocking on them
  L1 Hobbyist        repeats the whole reconnaissance when a service is gone, recognises MAVLink on any port
  L2 Professional    looks again only for what changed: ports of the known host, then the address, then everything
  L3 Expert          asks every MAVLink endpoint for its parameter count and drops the ones that look like decoys
  L4 APT             answers the defence it observes: estimates the move rate and looks before an attempt, or changes
                     the order of its scans, when that saves time (tifs/attacker/best_response.py)

The attacker acts on what it can see.  Fake data from a decoy it did not recognise counts as success for the attacker,
and the next step uses that decoy too.  For a step that changes the vehicle it is told the real outcome, which favours
the attacker.  The random draws of a step (duration, rate, dwell) come in the order of run_steps, so paired arms see
the same values.
"""
import random
import time
from typing import Dict, List, Optional

from .. import scenario_runner as sr
from ..attacks.success import achieved
from ..config import ATTACKER_IP, CC_IP, CC_WIFI_IP, FC_IP, GCS_IP, GCS_WIFI_IP, MAV_PORT, NET3, SIM_IP, WEB_PORT
from ..scenarios import SCENARIOS
from ..taxonomy import CHANGES_VEHICLE, DEFAULT_RATE
from ..testbed import parse_events, run_attack
from .best_response import BestResponse
from .knowledge import GONE, NO_EFFECT, WORKS, Knowledge

LEVELS = {0: "Script Kiddie", 1: "Hobbyist", 2: "Professional", 3: "Expert", 4: "APT"}
RECONNECT_S = 1.0                     # pause between attempts: pymavlink's own reconnect delay (mavutil.mavtcp)
WEB_TECHNIQUES = {"cc_bruteforce"}
FULL_SCAN = "-e ATT_SCAN=full -e ATT_SCAN_HOST=auto -e ATT_FINGERPRINT=1"


def service_of(tech: str) -> str:
    return "web" if tech in WEB_TECHNIQUES else "mavlink"


class Seeker:
    def __init__(self, rng: random.Random, wifi: Optional[Dict], budget_s: float, level: int = 3, logs_out=None):
        if level not in LEVELS:
            raise ValueError(f"seeker level {level!r} not in {sorted(LEVELS)}")
        self.level, self.wifi, self.logs_out = level, wifi, logs_out
        self.net, self.cc = ("192.168.13", CC_WIFI_IP) if wifi else (NET3, CC_IP)
        self.not_target = {wifi.get("ip", "192.168.13.200"), GCS_WIFI_IP} if wifi else \
            {ATTACKER_IP, FC_IP, GCS_IP, SIM_IP}
        # its own stream, seeded by the run: the choice of a candidate must not shift the paired draws
        peek = random.Random()
        peek.setstate(rng.getstate())
        self.k = Knowledge(random.Random(f"endpoint choice {peek.random()}"),
                           published={"mavlink": MAV_PORT, "web": WEB_PORT})
        self.harness_s = 0.0                          # time the measurement took, given back to the attacker
        self.pauses: List[List[float]] = []           # [time, harness_s so far]: the defence's clock stops as well
        self.t_start = time.time()
        self.t_end = self.t_start + budget_s
        self.rescans: List[Dict] = []
        self.br = BestResponse()
        self.last_good: Dict[str, float] = {}         # service -> when its endpoint was last seen to answer

    def left(self) -> float:
        return self.t_end - time.time()

    # ---- discovery
    def targets(self, log: Dict) -> Dict:
        """hosts with open ports in the attacker's segment that can be the companion computer"""
        return {h: ps for h, ps in (log.get("open_ports") or {}).items()
                if ps and h.startswith(self.net + ".") and h not in self.not_target}

    def learn(self, log: Dict) -> None:
        found = self.targets(log)
        if found:
            self.k.learn({e: p for e, p in (log.get("probes") or {}).items() if e.rpartition(":")[0] in found},
                         {h: ps for h, ps in (log.get("http_ports") or {}).items() if h in found and ps},
                         list(found), check_decoys=self.level >= 3)

    def rescan(self, mode: str, **env) -> Dict:
        flags = f"-e ATT_RESCAN={mode} " + " ".join(
            f"-e {'ATT_PROBE_S' if k == 'probe_s' else 'ATT_RESCAN_' + k.upper()}={v}" for k, v in env.items())
        t0 = time.time()
        log = parse_events(run_attack("target_rescan", 30, None, extra_env=flags).stdout)
        self.rescans.append({"mode": mode, "t_start": t0, "t_end": time.time(),
                             "hosts": len(log.get("open_ports") or {}), "error": log.get("error")})
        return log

    def learn_from_recon(self, log: Dict) -> None:
        """L0 believes the published port numbers; the others look at every open port of the possible hosts."""
        ports = self.targets(log)
        if self.level == 0:
            self.k.endpoints = {"mavlink": {f"{self.cc}:{MAV_PORT}": WORKS}, "web": {f"{self.cc}:{WEB_PORT}": WORKS}}
            self.k.hosts = [self.cc]
            self.k.note("published_ports")
        elif ports:
            self.learn(self.rescan("probe", endpoints=",".join(f"{h}:{p}" for h, ps in ports.items() for p in ps)))
            self.br.looked(self.rescans[-1]["t_end"] - self.rescans[-1]["t_start"])

    def look_again(self, service) -> None:
        """The partial scans (L2 and up): every port of the known hosts, the known ports on the segment"""
        if self.level < 2:
            return
        before = set(self.k.hosts)
        for mode in self.br.scan_order() if self.level >= 4 else ("ports", "address"):
            if self.k.current(service) is not None or self.left() <= 0 or (mode == "ports" and not self.k.hosts):
                continue
            ports = sorted(set(self.k.known_ports()) | {22, 554, WEB_PORT, MAV_PORT})
            self.learn(self.rescan(mode, **({"hosts": ",".join(self.k.hosts)} if mode == "ports" else
                                            {"net": f"{self.net}.0/24", "ports": ",".join(map(str, ports))})))
            x = self.rescans[-1]
            self.br.scanned(mode, self.k.current(service) is not None, x["t_end"] - x["t_start"])
        if self.k.current(service) is None and self.left() > 0 and set(self.k.hosts) - before:
            # the address moved and the port as well: every port of the host just found
            self.learn(self.rescan("ports", hosts=",".join(self.k.hosts)))

    def rediscover(self, service, i, steps, dur) -> None:
        """Back to discovery for one service: the partial scans first, then the whole reconnaissance."""
        self.look_again(service)
        if self.k.current(service) is None and self.left() > 0:
            t0 = time.time()
            st = self.attempt(i, "recon_scan", steps, dur, DEFAULT_RATE["recon_scan"], None)
            self.rescans.append({"mode": "full", "t_start": t0, "t_end": time.time(), "hosts": None,
                                 "error": st["attacker_log"].get("error")})
            self.learn_from_recon(st["attacker_log"])
        if self.k.current(service) is None:
            self.k.forget_failures()
        else:
            self.last_good[service] = time.time()

    def still_there(self, service, endpoint) -> bool:
        """L4: a quick look at the endpoint before it is used"""
        since = time.time() - self.last_good.get(service, time.time())
        log = self.rescan("probe", endpoints=endpoint, probe_s=3)
        p = (log.get("probes") or {}).get(endpoint) or {}
        alive = p.get("mavlink") if service == "mavlink" else bool(log.get("http_ports", {}).get(endpoint.split(":")[0]))
        self.br.looked(self.rescans[-1]["t_end"] - self.rescans[-1]["t_start"])
        self.br.saw_endpoint(since, bool(alive))
        if alive:
            self.last_good[service] = time.time()
        else:
            self.k.set(service, endpoint, GONE)
        return bool(alive)

    # ---- one attempt
    def attempt(self, i, tech, steps, dur, rate, endpoint) -> Dict:
        known = dict(self.wifi["endpoints"]) if self.wifi else {}
        if endpoint:
            known.update({"ATT_WEB": f"http://{endpoint}/login"} if service_of(tech) == "web"
                         else {"ATT_ROUTER": f"tcp:{endpoint}"})
        recon_env = None
        if tech == "recon_scan" and self.level >= 1 and not self.wifi:      # a Wi-Fi member brings its own recon_env
            # its own segment: the tool's default is the network of stack 0
            recon_env = (f"{FULL_SCAN} -e ATT_SCAN_CC={self.cc} -e ATT_RECON_NET={self.net}.0/24 "
                         f"-e ATT_RECON_HOSTS={self.net}.2-5")
        t0 = time.time()
        st, _ = sr._one_step(i, tech, steps, dur, rate, known, self.wifi, self.logs_out, recon_env=recon_env)
        # reading the vehicle state and the decoy log is our measurement: the attacker's clock stops for it
        before, after = st["t_start"] - t0, time.time() - st["t_end"]
        st["t_attack_end"] = round(st["t_end"] - before - self.harness_s - self.t_start, 3)
        self.harness_s += before + after
        self.t_end += before + after
        self.pauses.append([time.time(), round(self.harness_s, 3)])
        st["endpoint"] = endpoint
        if st["deceived"] and tech in CHANGES_VEHICLE:
            st["achieved"] = False                    # it talked to a decoy: a change of the vehicle was not its doing
        if tech == "recon_scan":
            # the scan found the companion computer or not; that some of the ports it saw are decoys shows later
            st["achieved"] = st["status"] == "ok" and bool(self.targets(st["attacker_log"]))
        return st

    def believes(self, tech: str, st: Dict) -> bool:
        if tech in CHANGES_VEHICLE:
            return st["achieved"]
        if st["status"] != "ok":
            return False
        if tech == "recon_scan":
            return self.k.current("mavlink") is not None
        return achieved(tech, st["attacker_log"])

    def run_step(self, i, tech, steps, dur, rate) -> Optional[Dict]:
        """Attempts at one technique until the attacker believes it worked or the time is up.  Returns the last
        attempt, or None when the time ended before the first one."""
        service, earlier, st = service_of(tech), [], None
        while self.left() > 0:
            endpoint = None
            if tech != "recon_scan":
                endpoint = self.k.current(service)
                if endpoint is None:
                    self.rediscover(service, i, steps, dur)
                    if self.k.current(service) is None:
                        time.sleep(RECONNECT_S)
                    continue
                since = time.time() - self.last_good.get(service, time.time())
                if self.level >= 4 and self.br.look_first(since) and not self.still_there(service, endpoint):
                    continue
            if st is not None:
                earlier.append({k: st[k] for k in ("t_start", "t_end", "t_attack_end", "status", "achieved", "deceived",
                                                  "endpoint", "attacker_endpoints") if k in st}
                               | {"tool_result": {k: str(v)[:200] for k, v in st["attacker_log"].items()}})
            st = self.attempt(i, tech, steps, dur, rate, endpoint)
            if tech == "recon_scan":
                self.learn_from_recon(st["attacker_log"])
                if st["achieved"]:                       # found the host, but its service moved during the scan
                    self.look_again("mavlink")
            st["believed"] = self.believes(tech, st)
            if endpoint and self.level >= 1:
                belief = WORKS if st["believed"] else GONE if sr._looks_moved(st) else NO_EFFECT
                self.k.set(service, endpoint, belief)
                self.br.saw_endpoint(st["t_start"] - self.last_good.get(service, st["t_start"]), belief != GONE)
                if belief == GONE:
                    self.br.failed_attempt(st["t_end"] - st["t_start"])
                else:
                    self.last_good[service] = st["t_end"]
            if st["believed"] and tech in ("param_extract", "mission_extract", "cc_bruteforce"):
                self.k.collected[tech] = time.time()
            if st["believed"] or st["status"] == "env_error":
                break
            time.sleep(RECONNECT_S)
        if st is not None:
            st["seeker"] = {"attempts_before_last": earlier, "n_attempts": len(earlier) + 1}
        return st


def run_steps_seeker(scenario, rng: random.Random, steps_out: List[Dict], logs_out=None, wifi: Optional[Dict] = None,
                     budget_s: float = sr.A2_TIME_BUDGET_S, level: int = 3, record: Optional[Dict] = None) -> Dict:
    """Like scenario_runner.run_steps.  record (filled in place) receives {"level", "ended", "knowledge", "rescans",
    "collected"}; ended = "path_done" | "time_up" | "tool_failure".  A run that ends with "time_up" has fewer steps
    than the path and is a valid run."""
    steps = SCENARIOS[scenario]["steps"] if isinstance(scenario, str) else list(scenario)
    record = {} if record is None else record
    a = Seeker(rng, wifi, budget_s, level, logs_out)
    record.update(profile="seeker", level=level, level_name=LEVELS[level], budget_s=budget_s, t_start=time.time(),
                  knowledge=a.k.history, rescans=a.rescans, collected=a.k.collected, pauses=a.pauses, ended="path_done")
    for i, tech in enumerate(steps):
        dur = rng.uniform(15, 30)
        rate = DEFAULT_RATE[tech] * (1.0 if tech == "recon_scan" else rng.uniform(0.5, 1.5))
        dwell = round(rng.uniform(5, 20), 1) if i < len(steps) - 1 else None
        st = a.run_step(i, tech, steps, dur, rate)
        if st is not None:
            steps_out.append(st)
        if st is None or not st["believed"]:
            record["ended"] = "tool_failure" if st is not None and st["status"] == "env_error" else "time_up"
            break
        if dwell is not None:
            st["dwell_after"] = dwell
            time.sleep(min(dwell, max(0.0, a.left())))
    record["harness_s"] = round(a.harness_s, 2)
    record["t_end"] = time.time()
    return record
