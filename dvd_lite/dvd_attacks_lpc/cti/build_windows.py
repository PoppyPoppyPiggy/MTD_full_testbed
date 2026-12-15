#!/usr/bin/env python3
"""
Raw DVD runs (collect_dvd_dataset.py) -> 1-second window feature table for the CTI classifier.

Why windows and not log rows (ml/data_builder.py): the old builder emitted one row per monitor record
(network, telemetry, container ... mixed in one table with mostly-zero columns) and labelled every row
inside an attack period as attack, so the classifier could learn *which monitor/period* a row came from.
Here one row = one 1 s window (= one RL step), with aggregate network, MAVLink and telemetry features
from both capture points.

Identity is never a feature: no IPs, MACs or port numbers as values; the attacker IP is used ONLY for
the ground-truth label.  Two labels are written so the effect of label noise can be measured:
  label_time : window overlaps [t_attack_start, t_attack_end]                       (old scheme)
  label      : label_time AND the attacker sent >= 1 packet in the window (attributed), else benign

usage: build_windows.py RAW_DIR OUT.csv
"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from scapy.all import IP, TCP, UDP, PcapReader, Raw  # noqa: E402
from pymavlink.dialects.v20 import ardupilotmega as mavd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from campaign_graph import STAGE  # noqa: E402

ATTACKER = "10.13.0.240"
CMD = {"COMMAND_LONG", "COMMAND_INT", "SET_MODE", "COMMAND_ACK"}
MISSION = {"MISSION_COUNT", "MISSION_ITEM", "MISSION_ITEM_INT", "MISSION_REQUEST", "MISSION_REQUEST_INT",
           "MISSION_REQUEST_LIST", "MISSION_ACK", "MISSION_CLEAR_ALL", "MISSION_CURRENT"}
PARAM = {"PARAM_REQUEST_LIST", "PARAM_REQUEST_READ", "PARAM_VALUE", "PARAM_SET"}
STATUS = {"SYS_STATUS", "BATTERY_STATUS"}


class FlowParser:
    """Per-direction MAVLink parsers over TCP/UDP payloads."""

    def __init__(self):
        self.p = defaultdict(self._new)

    @staticmethod
    def _new():
        m = mavd.MAVLink(None)
        m.robust_parsing = True
        return m

    def feed(self, key, data):
        try:
            return [x for x in self.p[key].parse_buffer(data) or [] if x.get_type() != "BAD_DATA"]
        except Exception:
            return []


class Featurizer:
    """Per-second window features from packets of the two capture points ("br" bridge, "wifi" C2 link).
    Used offline (pcap files, window_rows) and online (live tcpdump pipes, mtd/closed_loop.py) - the same code,
    so the classifier sees identical features in both cases."""

    def __init__(self, t0: float, n: int = 0):
        self.t0 = t0
        self.W, self.sets, self.attacker_pkts = defaultdict(Counter), defaultdict(lambda: defaultdict(set)), Counter()
        self.tele = {"mode": None, "armed": None, "batt": None, "alt": None}
        self.parser = FlowParser()

    def row(self, w: int) -> dict:
        r = dict(self.W[w])
        for k, s in self.sets[w].items():
            r[f"{k}_n"] = len(s)
        return r

    def add(self, cap: str, pkt):
        w = int(float(pkt.time) - self.t0)
        if w < 0 or IP not in pkt:
            return
        W, sets, attacker_pkts, tele, parser = self.W, self.sets, self.attacker_pkts, self.tele, self.parser
        if True:
            ip = pkt[IP]
            c = W[w]
            c[f"{cap}_pkts"] += 1
            c[f"{cap}_bytes"] += len(pkt)
            if ip.src == ATTACKER and cap == "br":
                attacker_pkts[w] += 1                     # label only
            sets[w][f"{cap}_src"].add(ip.src)
            l4 = pkt[TCP] if TCP in pkt else (pkt[UDP] if UDP in pkt else None)
            if l4 is None:
                return
            sets[w][f"{cap}_dport"].add(l4.dport)
            if TCP in pkt:
                fl = int(pkt[TCP].flags)
                c[f"{cap}_tcp"] += 1
                if fl & 0x02 and not fl & 0x10:
                    c[f"{cap}_syn"] += 1
                if fl & 0x04:
                    c[f"{cap}_rst"] += 1
            else:
                c[f"{cap}_udp"] += 1
            if Raw not in pkt:
                return
            data = bytes(pkt[Raw].load)
            if data[:5] == b"POST ":
                c["http_post"] += 1
            elif data[:4] == b"GET ":
                c["http_get"] += 1
            if data[:1] not in (b"\xfd", b"\xfe") and b"\xfd" not in data[:64]:
                return
            for m in parser.feed((cap, ip.src, l4.sport, ip.dst, l4.dport), data):
                t = m.get_type()
                c[f"{cap}_mav"] += 1
                src = (m.get_srcSystem(), m.get_srcComponent())
                sets[w][f"{cap}_mavsrc"].add(src)
                if t in CMD:
                    c[f"{cap}_mav_cmd"] += 1
                if t in MISSION:
                    c[f"{cap}_mav_mission"] += 1
                if t in PARAM:
                    c[f"{cap}_mav_param"] += 1
                if t in STATUS:
                    c[f"{cap}_mav_status"] += 1
                if t == "HEARTBEAT":
                    c[f"{cap}_mav_hb"] += 1
                    if m.type == 6:                       # MAV_TYPE_GCS
                        c[f"{cap}_mav_hb_gcs"] += 1
                    if src == (1, 1) and cap == "wifi":
                        armed = bool(m.base_mode & 128)
                        if tele["mode"] is not None and m.custom_mode != tele["mode"]:
                            c["tele_mode_change"] += 1
                        if tele["armed"] is not None and armed != tele["armed"]:
                            c["tele_arm_change"] += 1
                        tele["mode"], tele["armed"] = m.custom_mode, armed
                if t == "SYS_STATUS" and src == (1, 1) and cap == "wifi":
                    if tele["batt"] is not None:
                        c["tele_batt_jump"] = max(c["tele_batt_jump"], abs(m.battery_remaining - tele["batt"]))
                    tele["batt"] = m.battery_remaining
                if t == "GLOBAL_POSITION_INT" and src == (1, 1) and cap == "wifi":
                    alt = m.relative_alt / 1000.0
                    if tele["alt"] is not None:
                        c["tele_alt_delta"] = max(c["tele_alt_delta"], int(100 * abs(alt - tele["alt"])))
                    tele["alt"] = alt


def window_rows(run_dir: Path):
    meta = json.loads((run_dir / "meta.json").read_text())
    t0, t1 = meta["t_capture_start"], meta["t_capture_end"]
    ta, tb = meta.get("t_attack_start"), meta.get("t_attack_end")
    n = int(t1 - t0) + 1
    fz = Featurizer(t0)
    for cap in ("br", "wifi"):
        f = run_dir / f"{cap}.pcap"
        if not f.exists() or f.stat().st_size < 30:
            continue
        for pkt in PcapReader(str(f)):
            if float(pkt.time) - t0 < n:
                fz.add(cap, pkt)
    attacker_pkts = fz.attacker_pkts

    # ground-truth intervals: one per campaign step, or the single attack of a single-attack run
    if meta.get("steps"):
        steps = [(s["technique"], s["t_start"], s["t_end"], s["i"]) for s in meta["steps"]]
    elif ta is not None:
        steps = [(meta["attack"], ta, tb, 0)]
    else:
        steps = []
    path = meta.get("path_str", meta["attack"])
    nexts = {s["i"]: s.get("next_technique", "END") for s in meta.get("steps", [])}
    rows = []
    for w in range(n):
        ts = t0 + w
        act = [(tech, i) for tech, s, e, i in steps if ts + 1 > s and ts < e]
        tech, step_i = act[-1] if act else ("benign", -1)
        in_atk = bool(act)
        started = [i for _, s, _, i in steps if ts + 1 > s]          # latest step already started (or running)
        last_i = max(started) if started else -1
        r = {"run_id": meta["run_id"], "attack": meta["attack"], "context": meta["context"], "w": w,
             "kind": meta.get("kind", "single"), "path": path, "step_i": step_i,
             "scenario": meta.get("scenario", "none"), "latest_step": last_i,
             # ground truth for the forecaster: technique the scenario performs after the latest started step
             "next_tech": ("none" if last_i < 0 else nexts.get(last_i, "END")) if nexts else "none",
             "t_rel_attack": (ts - ta) if ta else np.nan}
        r.update(fz.row(w))
        r["label_time"] = tech
        r["label"] = tech if (in_atk and attacker_pkts[w] > 0) else "benign"
        r["stage"] = STAGE[r["label"]]
        r["attacker_pkts"] = int(attacker_pkts[w])       # ground truth only, dropped before training
        rows.append(r)
    return rows


def main():
    raws, out = [Path(x) for x in sys.argv[1].split(",")], Path(sys.argv[2])   # RAW_DIR[,RAW_DIR2]
    rows = []
    for d in sorted(p for raw in raws for p in raw.iterdir() if (p / "meta.json").exists()):
        try:
            rows += window_rows(d)
            print("ok", d.name, flush=True)
        except Exception as e:
            print("skip", d.name, repr(e), flush=True)
    df = pd.DataFrame(rows).fillna(0)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    print(df.shape, df["label"].value_counts().to_dict())


if __name__ == "__main__":
    main()
