"""Stage simulator: the level 4 seeker against moving endpoints, fitted to finished testbed runs (docs/STAGE_SIM.md).

The attacker is the logic of tifs/attacker/seeker.py + knowledge.py + best_response.py written as a generator: every
`yield (phase, seconds)` is something that takes time, everything between two yields is a decision.  The places of the
services and the decoys follow mtd_internal/multi_mtd.py (decoy pool, hop_target "decoy").  No success probability is
assumed: durations, tool failures and the classifier's output are resampled from the measured runs (class Fit).

  World      where the services and decoys are now; what a client reaching an endpoint would find
  seeker     the attacker
  StageSim   n flights side by side, one step = one second; the defender sees the classifier's output and its own actions
"""
import itertools
import math
from typing import Dict, List

import numpy as np

from .attacker.best_response import BestResponse
from .decoy_pool import DECOY_HOLD_S, decoy_count
from .hop import HOP_OVERLAP_S
from .scenarios import SCENARIOS
from .taxonomy import CHANGES_VEHICLE

MOVERS = ("ip_shuffle", "mav_port_hop", "web_port_hop")
# the wider set (StageSim(wide=True), §47b) adds what works after the attacker has found the service:
#   mav_session_reset  ends every open MAVLink connection; authorised clients come back by themselves
#   web_cred_rot       new password of the web login (mtd_internal/web_credential.py); open web sessions stay
#   wifi_key_rot       every authorised device gets a new Wi-Fi key, then the old ones are taken off the list: an attacker
#                      with a stolen key is out for good, one on an authorised device gets the new key and stays
#   mission_refresh    writes the stored mission and mode to the vehicle again; cannot restart stopped motors
WIDE = MOVERS + ("mav_session_reset", "web_cred_rot", "mission_refresh", "wifi_key_rot")
ENTRIES = ("key", "device")                           # wide set only: half of the flights each, unknown to the defender
REFRESH_S = 5.0                                       # writing and checking mission and mode; an assumption until measured
PATHS = [SCENARIOS[s]["steps"] for s in ("SC1_mission_hijack", "SC2_mode_hijack", "SC3_crash", "SC4_telemetry_deception",
                                         "SC6_web_pivot", "SC7_exfiltration")]        # the goals of campaign B
WORKS, UNTRIED, NO_EFFECT = 2, 1, 0
# attackers: "follow" = the level 4 seeker as it ran in campaign B (a new connection for every step);
# "hold" = keeps its first MAVLink connection open and uses it for every later step; "persist" = holds, and when the
# operator has taken the vehicle back, takes it again for as long as it still gets in (docs/STAGE_SIM.md)
ATTACKERS = ("follow", "hold", "persist")
EFFECT_S = 1.0                                        # from the command to the change of the vehicle, on an open connection
PUB = {"mav": 0, "web": 0}                            # published ports; other ports are numbers never used twice


class World:
    """Ports and addresses are running numbers: equal numbers = the same place."""

    def __init__(self, rng, cut=False, wide=False, entry="device"):
        self.entry, self.evicted = entry, False
        self.rng, self.now, self.new = rng, 0.0, 1
        self.wide, self.reset_at, self.cred_changed = wide, -math.inf, False
        self.cut, self.moved_at = cut, {"ip": [], "mav": []}      # cut: a move also ends the connections opened before it
        self.ip, self.old_ip, self.ip_until = 0, None, -1.0
        self.port = {"mav": 0, "web": 0}
        self.old = {"mav": (None, -1.0), "web": (None, -1.0)}
        self.n, self.decoys, self.since = 0, [], -1e9
        self.moves = {m: 0 for m in WIDE}

    def fresh(self):
        self.new += 1
        return self.new

    def set_decoys(self, u):
        """more decoys at once, fewer after the hold time or at the next port move (multi_mtd._pool_step)"""
        n = decoy_count(u)
        if n > self.n or (n < self.n and self.now - self.since >= DECOY_HOLD_S):
            self.n, self.since = n, self.now
            self.decoys = (self.decoys + [self.fresh() for _ in range(max(0, n - len(self.decoys)))])[:n]

    def move(self, mech, u=None):
        self.moves[mech] += 1
        if mech == "mav_session_reset":
            # with a move going on it waits until the old place is closed, or the attacker comes straight back through it
            last = max(self.moved_at["ip"][-1:] + self.moved_at["mav"][-1:], default=-math.inf)
            self.reset_at = max(self.now, last + HOP_OVERLAP_S)
        elif mech == "web_cred_rot":
            self.cred_changed = True
        elif mech == "wifi_key_rot":
            self.evicted = self.entry == "key"
        if mech not in MOVERS:
            return
        if mech != "web_port_hop":
            self.moved_at["ip" if mech == "ip_shuffle" else "mav"].append(self.now)
        if mech == "ip_shuffle":
            self.old_ip, self.ip_until, self.ip = self.ip, self.now + HOP_OVERLAP_S, self.fresh()
            return
        s = "mav" if mech == "mav_port_hop" else "web"
        prev = self.port[s]
        self.old[s] = (prev, self.now + HOP_OVERLAP_S)
        if s == "web":
            self.port[s] = self.fresh()
            return
        if u is not None:
            self.n = decoy_count(u)
        free = [p for p in self.decoys if p != prev]
        self.port[s] = free[int(self.rng.integers(len(free)))] if free and self.moves[mech] > 1 else self.fresh()
        self.since = self.now
        self.decoys = ([prev] + [self.fresh() for _ in range(self.n - 1)]) if self.n else []

    def finds(self, service, ep):
        """what a new connection to (address, port) reaches: "real", "decoy" or "gone" """
        ip, port = ep
        if ip != self.ip and not (ip == self.old_ip and self.now < self.ip_until):
            return "gone"
        if port == self.port[service] or (port == self.old[service][0] and self.now < self.old[service][1]):
            return "real"
        if service == "mav" and self.n and (port in self.decoys or (port == 0 and self.moves["mav_port_hop"])):
            return "decoy"
        return "gone"

    def connected(self, since):
        """is a MAVLink connection opened at `since` still up?  As built (multi_mtd.py), a port move refuses new
        connections only, and an address keeps its connections until the move after next"""
        if since <= self.reset_at <= self.now:
            return False
        ip = [t for t in self.moved_at["ip"] if t > since]
        if not self.cut:
            return len(ip) < 2
        return all(self.now < t + HOP_OVERLAP_S for t in ip + [t for t in self.moved_at["mav"] if t > since])

    def open_mav(self):
        out = [self.port["mav"]] + self.decoys
        if self.moves["mav_port_hop"] and self.n:
            out.append(0)
        return list(dict.fromkeys(out))


class Fit:
    """measured samples: dur[key] -> array of seconds, works[tech] -> share of attempts on the real service that had
    their effect; seg[phase] -> list of (start, length) into the classifier output matrix `cti`"""

    def __init__(self, dur: Dict, works: Dict, cti: np.ndarray, seg: Dict, columns: List[str]):
        self.dur, self.works, self.cti, self.seg, self.columns = dur, works, cti, seg, columns

    def draw(self, rng, key):
        v = self.dur[key]
        return float(v[int(rng.integers(len(v)))])


def seeker(w: World, fit: Fit, rng, path, rec, attacker="follow", operator_s=math.inf):
    """rec: receives rec["depth"] = [(time, steps really done)], rec["changed"] = time the vehicle was first changed,
    rec["lost"] = [(from, to)] when the vehicle was off its mission (operator_s after a change the operator has it back;
    a vehicle whose motors were stopped is lost for good)"""
    hold, conn = attacker != "follow", [None]         # conn: when the connection that is kept was opened
    know = {"mav": {}, "web": {}}                     # endpoint -> belief
    published = {"mav", "web"}
    pick, br, last_good = [None], BestResponse(), {}

    def current(s):
        eps = know[s]
        works = [e for e, b in eps.items() if b == WORKS]
        if works:
            return works[-1]
        un = sorted(e for e, b in eps.items() if b == UNTRIED)
        if not un:
            return None
        if s in published:
            for e in un:
                if e[1] == 0:
                    return e
        if pick[0] not in un:
            pick[0] = un[int(rng.integers(len(un)))]
        return pick[0]

    def forget(s, ep, belief):
        if ep[1] == 0:
            published.discard(s)
        if belief is None:
            know[s].pop(ep, None)
        else:
            know[s][ep] = belief

    def learn(ip, mav, web):
        """a finished scan replaces what was known; a port tried in vain keeps its verdict if it is still there"""
        old = know["mav"]
        know["mav"] = {(ip, p): old.get((ip, p), UNTRIED) for p in mav}
        know["web"] = {(ip, web): WORKS} if web is not None else {}

    def scan(mode, on_ports=None):
        """ports: every port of the known host; address: the known ports on the segment; full: both.  What is found is
        what was open in the middle of the scan and still answered at its end"""
        t = fit.draw(rng, mode)
        t2 = fit.draw(rng, "probe_all") if mode == "full" else 0.0        # the check of every port that was found
        seen_ports = [p for _, p in list(know["mav"]) + list(know["web"])] + [0]
        yield (mode, t / 2)
        ip, mav, web = w.ip, w.open_mav(), w.port["web"]
        host = known_ip[0]
        yield (mode, t / 2)
        if on_ports:
            on_ports()
        if t2:
            yield (mode, t2)
            br.looked(t2)
        if mode == "ports" and host != ip:
            ip = None                                 # the host it scans is no longer the companion computer
        if mode == "address":
            hit = [p for p in mav if p in seen_ports]
            known_ip[0] = ip                          # ssh and the camera port answer on every address
            learn(ip, [p for p in hit if w.finds("mav", (ip, p)) != "gone"], web if web in seen_ports else None)
        elif ip is not None:
            known_ip[0] = ip
            learn(ip, [p for p in mav if w.finds("mav", (ip, p)) != "gone"], web if w.finds("web", (ip, web)) == "real" else None)
        else:
            know["mav"], know["web"] = {}, {}
        return t

    known_ip = [0]

    def look_again(s):
        before = known_ip[0]
        for mode in br.scan_order():
            if current(s) is None:
                t = yield from scan(mode)
                br.scanned(mode, current(s) is not None, t)
        if current(s) is None and known_ip[0] != before:
            yield from scan("ports")

    depth = 0

    def reached(i):
        nonlocal depth
        if i + 1 > depth:
            depth = i + 1
            rec["depth"].append((w.now, depth))

    def change(tech):
        if tech in CHANGES_VEHICLE and tech != "battery_spoof":
            rec["dead"] = rec["dead"] or tech == "flight_termination"
            rec["lost"].append((w.now, math.inf if tech == "flight_termination" else w.now + operator_s))
            if rec["changed"] is None:
                rec["changed"] = w.now

    def up():
        return hold and conn[0] is not None and w.connected(conn[0])

    last = path[-1]
    again = attacker == "persist" and last in CHANGES_VEHICLE and last not in ("battery_spoof", "flight_termination")
    for i, tech in enumerate(itertools.chain(path, itertools.repeat(last) if again else ())):
        if i >= len(path):                            # it has the vehicle: wait for the operator to take it back
            while w.now < rec["lost"][-1][1] + 1.0 and up():
                yield (f"dwell|{last}", 1.0)
        s = "web" if tech == "cc_bruteforce" else "mav"
        while True:
            if tech == "recon_scan":
                yield from scan("full", on_ports=lambda: reached(i))
                if current("mav") is None:
                    yield from look_again("mav")
                if current("mav") is not None:
                    last_good["mav"] = last_good["web"] = w.now
                    break
                yield ("wait", fit.draw(rng, "wait"))
                continue
            ep = current(s)
            if s == "mav" and up():
                ep = ep or (w.ip, w.port["mav"])
            elif ep is None:
                yield from look_again(s)
                if current(s) is None:
                    yield from scan("full")
                if current(s) is None:
                    know["mav"] = {e: UNTRIED if b == NO_EFFECT else b for e, b in know["mav"].items()}
                    yield ("wait", fit.draw(rng, "wait"))
                else:
                    last_good[s] = w.now
                continue
            since = w.now - last_good.get(s, w.now)
            if not (s == "mav" and up()) and br.look_first(since):
                t = fit.draw(rng, "probe")
                alive = w.finds(s, ep) != "gone"
                yield ("probe", t)
                br.looked(t)
                br.saw_endpoint(since, alive)
                if not alive:
                    forget(s, ep, None)
                    continue
                last_good[s] = w.now
                since = 0.0
            if i >= len(path) and w.now < rec["lost"][-1][1]:
                if not up() and w.finds(s, ep) == "gone":
                    forget(s, ep, None)               # its telemetry stopped and the old place refuses it: search now
                    continue
                know[s][ep] = WORKS                   # got in again before the operator had the vehicle back
                conn[0] = w.now if w.finds(s, ep) == "real" and not up() else conn[0]
                yield (f"dwell|{last}", 1.0)
                continue
            kind, t0 = "real" if s == "mav" and up() else w.finds(s, ep), w.now
            opened = conn[0] if s == "mav" and up() else t0
            works = kind == "real" and rng.random() < fit.works[tech]
            t = fit.draw(rng, (tech, kind if kind != "real" or works else "failed"))
            if hold and tech in CHANGES_VEHICLE and works:
                t = EFFECT_S
            br.saw_endpoint(since, kind != "gone")
            ended = False
            if s == "mav" and kind == "real" and (w.cut or w.wide):
                while t > 0 and not ended:            # the tool stops when its connection is ended
                    yield (tech, min(1.0, t))
                    t, ended = t - 1.0, not w.connected(opened)
            else:
                yield (tech, t)
            if tech == "cc_bruteforce" and w.cred_changed:
                works = False                         # the published password is no longer in any word list
            if ended:
                conn[0] = None
                if w.finds(s, ep) != "gone":          # the place still answers: try there again
                    yield ("wait", fit.draw(rng, "wait"))
                    continue
                works, kind = False, "gone"
            elif s == "mav" and kind == "real":
                conn[0] = opened
            if kind == "gone":
                br.failed_attempt(t)
                forget(s, ep, None)
            elif works or (kind == "decoy" and tech not in CHANGES_VEHICLE):
                know[s][ep] = WORKS
                last_good[s] = w.now
                if works:
                    reached(min(i, len(path) - 1))
                    change(tech)
                break
            else:
                last_good[s] = w.now
                forget(s, ep, NO_EFFECT if s == "mav" else WORKS)
            yield ("wait", fit.draw(rng, "wait"))
        if i < len(path) - 1:
            yield (f"dwell|{'full' if tech == 'recon_scan' else tech}", float(rng.uniform(5, 20)) + fit.draw(rng, "lag"))


class StageSim:
    """n flights of `flight_s` seconds, each with one attack of `attack_s` seconds that starts at a random time.
    step(p_move, u): p_move[n, 3] probability that each mover moves in this second, u[n] decoy intensity."""

    def __init__(self, fit: Fit, n: int, seed: int, attack_s=300, flight_s=None, lead_s=20, min_gap_s=5.0,
                 attacker="follow", cut=False, operator_s=math.inf, wide=False):
        if attacker not in ATTACKERS:
            raise ValueError(attacker)
        self.attacker, self.cut, self.operator_s, self.wide = attacker, cut, operator_s, wide
        self.movers = WIDE if wide else MOVERS
        self.fit, self.n, self.attack_s = fit, n, attack_s
        self.flight_s = flight_s or attack_s + lead_s
        self.lead_s, self.min_gap_s = lead_s, min_gap_s
        self.ss = np.random.SeedSequence(seed)
        self.columns = fit.columns

    def reset(self, path_ids=None):
        n = self.n
        kids = self.ss.spawn(3)                       # attacker, defender and classifier draws are separate streams
        self.r_def, self.r_cti = np.random.default_rng(kids[1]), np.random.default_rng(kids[2])
        r_att = [np.random.default_rng(k) for k in kids[0].spawn(n)]
        r0 = np.random.default_rng(kids[0])
        self.path_id = np.arange(n) % len(PATHS) if path_ids is None else np.asarray(path_ids)
        late = self.flight_s - self.attack_s
        self.start = np.full(n, float(self.lead_s)) if late <= self.lead_s else r0.uniform(self.lead_s, late, n).round()
        self.entry = [ENTRIES[i // 24 % 2] if self.wide else "device" for i in range(n)]
        self.rec = [{"depth": [], "changed": None, "lost": [], "dead": False} for _ in range(n)]
        self.w = [World(np.random.default_rng(k), self.cut, self.wide, self.entry[i]) for i, k in enumerate(kids[1].spawn(n))]
        self.att = [seeker(self.w[i], self.fit, r_att[i], PATHS[self.path_id[i]], self.rec[i], self.attacker, self.operator_s) for i in range(n)]
        self.phase = ["benign"] * n
        self.next_t = self.start.copy()
        self.t = 0
        self.last_move = np.full((n, len(self.movers)), -1e3)
        self.n_moves = np.zeros((n, len(self.movers)))
        self.u = np.zeros(n)
        self.decoy_s = np.zeros(n)
        self.depth = np.zeros(n)                      # share of the path really done, now
        self.changed = np.zeros(n, bool)
        self.seg0, self.segn, self.segt = np.zeros(n, int), np.ones(n, int), np.zeros(n)
        for i in range(n):
            self._segment(i, "benign", 0.0)
        return self.cti()

    # ---- the classifier's output: a measured stretch of the same phase, played from its beginning
    def _segment(self, i, phase, t):
        segs = self.fit.seg.get(phase) or self.fit.seg[phase.split("|")[0]]
        a, k = segs[int(self.r_cti.integers(len(segs)))]
        self.seg0[i], self.segn[i], self.segt[i] = a, k, t

    def cti(self):
        k = np.minimum(np.maximum(self.t - self.segt, 0).astype(int), self.segn - 1)
        if self.t and (idx := np.flatnonzero((np.array(self.phase) == "benign") & (k >= self.segn - 1))).size:
            for i in idx:                             # quiet flight goes on: another quiet stretch
                self._segment(i, "benign", self.t)
            k = np.minimum(np.maximum(self.t - self.segt, 0).astype(int), self.segn - 1)
        return self.fit.cti[self.seg0 + k]

    def _advance(self, i, until):
        w = self.w[i]
        while self.next_t[i] <= until:
            w.now = float(self.next_t[i])
            if w.now - self.start[i] >= self.attack_s or w.evicted:
                self.next_t[i], self.phase[i] = math.inf, "benign"
                self._segment(i, "benign", w.now)
                return
            phase, s = next(self.att[i], ("done", math.inf))
            if phase != self.phase[i]:
                self.phase[i] = phase
                self._segment(i, phase, w.now)
            self.next_t[i] = w.now + max(s, 1e-3)

    def step(self, p_move, u):
        t0, t1 = self.t, self.t + 1
        can = t0 - self.last_move >= self.min_gap_s
        go = (self.r_def.random(p_move.shape) < p_move) & can
        self.u = np.clip(u, 0, 1)
        for i in range(self.n):
            w = self.w[i]
            w.now = float(t0)
            w.set_decoys(self.u[i])
        for i, m in zip(*np.nonzero(go)):
            self.w[i].move(self.movers[m], self.u[i])
            r = self.rec[i]
            if self.movers[m] == "mission_refresh" and r["lost"] and not r["dead"] and r["lost"][-1][1] > t0 + REFRESH_S:
                r["lost"][-1] = (r["lost"][-1][0], t0 + REFRESH_S)
        self.last_move[go] = t0
        self.n_moves += go
        end = self.start + self.attack_s
        self.next_t = np.where(np.isfinite(self.next_t), np.minimum(self.next_t, np.maximum(end, t0)), self.next_t)
        for i in np.flatnonzero(self.next_t <= t1):
            self._advance(i, t1)
            r = self.rec[i]
            d = [k for t, k in r["depth"] if t <= end[i]]
            if d:
                self.depth[i] = d[-1] / len(PATHS[self.path_id[i]])
        for i, r in enumerate(self.rec):
            if r["lost"]:                             # off its mission now (an operator may have it back)
                self.changed[i] = any(a <= min(t1, end[i]) < b for a, b in r["lost"])
        self.t = t1
        self.decoy_n = np.array([w.n for w in self.w])
        self.decoy_s += self.decoy_n
        return self.cti(), go

    @property
    def under_attack(self):
        return (self.t > self.start) & (self.t <= self.start + self.attack_s)

    @property
    def done(self):
        return self.t >= self.flight_s

    def progress(self):
        """P of tifs/metrics/progress.py for every flight"""
        out = np.zeros(self.n)
        for i, r in enumerate(self.rec):
            T, a, last, d = self.attack_s, 0.0, 0.0, 0
            for t, k in r["depth"]:
                x = t - self.start[i]
                if x <= T:
                    a, last, d = a + d * (x - last), x, k
            out[i] = (a + d * (T - last)) / (len(PATHS[self.path_id[i]]) * T)
        return out

    def mission_kept(self):
        """share of the attack time in which the vehicle flew its own mission (without an operator who takes it back:
        the time before it was first changed, Q_int of tifs/metrics/resilience.py)"""
        out = np.ones(self.n)
        for i, (r, s) in enumerate(zip(self.rec, self.start)):
            last = s
            for a, b in r["lost"]:
                a, b = max(a, last), min(b, s + self.attack_s)
                out[i] -= max(0.0, b - a) / self.attack_s
                last = max(last, b)
        return out
