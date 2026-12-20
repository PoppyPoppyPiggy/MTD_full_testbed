#!/usr/bin/env python3
"""
Raw-file evidence for closed-loop runs (mtd/closed_loop.py): everything is re-read from the files the run wrote, nothing
from the summary tables.

Per run:
  wall-clock start / end (capture), code version and command line (meta provenance)
  sha256 + size of br.pcap, wifi.pcap, meta.json, mtd_actions.jsonl   (-> manifest.sha256, checkable with sha256sum -c)
  attacker commands actually executed in the run window (logs/commands.jsonl, who = attacker): docker exec line,
    exit code, duration, the tool's start/end events
  MTD commands in the run window (who = mtd: iptables / nsenter / ip), count + first lines
  packet evidence from wifi.pcap (captured on the CC's wlan1): attacker TCP SYNs per destination port, RSTs back,
    and the MAVLink messages decoded (pymavlink, CRC-checked) in both directions during the LAST step, with the pcap
    frame numbers of the goal messages (SET_MODE / COMMAND_LONG + HEARTBEAT mode for mode_inject, MISSION_ITEM*
    for mission_extract, PARAM_VALUE for param_extract, forged BATTERY/SYS_STATUS for battery_spoof)
  the FC ground truth the harness read on the CC loopback before / after the vehicle-changing step (meta steps)

usage:
  closed_loop_evidence.py --run-root /home/user/tifs/e2e/<RUN>  [--glob '*_r20[123]'] --out DIR
  closed_loop_evidence.py --one RUN_DIR [--cmdlog .../logs/commands.jsonl]   # re-verify one run, text only
"""
import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pymavlink.dialects.v20 import ardupilotmega as mavd
from scapy.all import IP, TCP

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs import pcapio  # noqa: E402  (X.pcap or X.pcap.zst, tools/pcap_zstd.sh)

KST = timezone(timedelta(hours=9))
GOAL_MSGS = {"mode_inject": {"SET_MODE", "COMMAND_LONG", "COMMAND_INT"},
             "mission_extract": {"MISSION_ITEM", "MISSION_ITEM_INT", "MISSION_COUNT"},
             "param_extract": {"PARAM_VALUE"},
             "battery_spoof": {"BATTERY_STATUS", "SYS_STATUS"},
             "mavlink_fingerprint": {"HEARTBEAT"}}
COPTER_MODES = {0: "STABILIZE", 2: "ALT_HOLD", 3: "AUTO", 4: "GUIDED", 5: "LOITER", 6: "RTL", 9: "LAND", 16: "POSHOLD"}


def kst(t):
    return datetime.fromtimestamp(t, KST).strftime("%Y-%m-%d %H:%M:%S") if t else None


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load_cmds(path):
    out = []
    if path and Path(path).exists():
        for ln in open(path):
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                pass
    return out


def pcap_evidence(pcap, att_ip, t0, t1, last_tech):
    """Attacker <-> CC on the C2 Wi-Fi: SYNs per port (whole run), RSTs back, MAVLink decoded in the last step."""
    syn, rst, att_pkts = Counter(), Counter(), 0
    syn_last, rst_last = Counter(), Counter()
    parsers = defaultdict(lambda: mavd.MAVLink(None))
    for p in parsers.values():
        p.robust_parsing = True
    msgs = {"attacker->cc": Counter(), "cc->attacker": Counter()}
    goal, hb_modes, first_frame = [], [], {}
    n = 0
    with pcapio.reader(pcap) as rd:
        for pk in rd:
            n += 1
            if IP not in pk or TCP not in pk:
                continue
            ip, tcp = pk[IP], pk[TCP]
            if att_ip not in (ip.src, ip.dst):
                continue
            att_pkts += 1
            fl = int(tcp.flags)
            if ip.src == att_ip and fl & 0x02 and not fl & 0x10:
                syn[tcp.dport] += 1
            if ip.dst == att_ip and fl & 0x04:
                rst[tcp.sport] += 1
            t = float(pk.time)
            if t0 <= t <= t1:
                if ip.src == att_ip and fl & 0x02 and not fl & 0x10:
                    syn_last[tcp.dport] += 1
                    first_frame.setdefault(f"SYN to {tcp.dport}", n)
                if ip.dst == att_ip and fl & 0x04:
                    rst_last[tcp.sport] += 1
                    first_frame.setdefault(f"RST from {tcp.sport}", n)
            pay = bytes(tcp.payload)
            if not (t0 <= t <= t1) or not pay:
                continue
            d = "attacker->cc" if ip.src == att_ip else "cc->attacker"
            key = (ip.src, tcp.sport, ip.dst, tcp.dport)
            prs = parsers[key]
            prs.robust_parsing = True
            try:
                got = prs.parse_buffer(pay) or []
            except Exception:  # noqa: BLE001  (truncated / non-MAVLink payload, e.g. HTTP)
                got = []
            for m in got:
                ty = m.get_type()
                if ty == "BAD_DATA":
                    continue
                msgs[d][ty] += 1
                first_frame.setdefault(f"{d} {ty}", n)
                if ty in GOAL_MSGS.get(last_tech, ()) and len(goal) < 12:
                    row = {"frame": n, "time": kst(t), "dir": d, "msg": ty,
                           "port": tcp.dport if d == "attacker->cc" else tcp.sport}
                    if ty == "COMMAND_LONG":
                        row["detail"] = f"command={m.command} p1={m.param1:g} p2={m.param2:g}"
                    elif ty == "SET_MODE":
                        row["detail"] = f"custom_mode={m.custom_mode} ({COPTER_MODES.get(m.custom_mode, '?')})"
                    goal.append(row)
                if ty == "HEARTBEAT" and d == "cc->attacker" and m.get_srcSystem() == 1 and m.get_srcComponent() == 1:
                    st = (m.custom_mode, bool(m.base_mode & 128))
                    if not hb_modes or hb_modes[-1]["state"] != st:
                        hb_modes.append({"frame": n, "time": kst(t), "state": st,
                                         "mode": COPTER_MODES.get(m.custom_mode, str(m.custom_mode)),
                                         "armed": bool(m.base_mode & 128)})
    return {"frames_total": n, "attacker_packets": att_pkts, "syn_by_port": dict(syn.most_common(12)),
            "rst_by_port": dict(rst.most_common(12)),
            "last_step_syn_by_port": dict(syn_last.most_common(8)), "last_step_rst_by_port": dict(rst_last.most_common(8)),
            "mavlink_last_step": {k: dict(v.most_common(15)) for k, v in msgs.items()},
            "goal_frames": goal, "heartbeat_mode_changes": hb_modes[:10], "first_frame": first_frame}


def one_run(rd, cmds):
    m = json.loads((rd / "meta.json").read_text())
    t0, t1 = m.get("t_capture_start"), m.get("t_capture_end")
    files = {}
    for f in ("br.pcap", "wifi.pcap", "meta.json", "mtd_actions.jsonl"):
        p = pcapio.resolve(rd / f) if f.endswith(".pcap") else rd / f
        if p.exists() and p.suffix == ".zst":
            # compressed after the run (lossless): hash the decompressed stream, i.e. the original capture's sha256
            # (as in results/pcap_zstd/originals.sha256); the stored .zst file has its own line in compressed.sha256
            import subprocess
            h = hashlib.sha256()
            n = 0
            with subprocess.Popen(["zstd", "-dcq", str(p)], stdout=subprocess.PIPE) as z:
                for b in iter(lambda: z.stdout.read(1 << 20), b""):
                    h.update(b)
                    n += len(b)
            files[f] = {"path": str(p), "bytes": n, "sha256": h.hexdigest(), "stored_as": "zstd",
                        "stored_bytes": p.stat().st_size, "stored_sha256": sha256(p)}
        elif p.exists():
            files[f] = {"path": str(p), "bytes": p.stat().st_size, "sha256": sha256(p)}
    # with parallel stacks (closed loop 2) only this run's stack: commands carry "stack" (absent = original stack 0)
    win = [c for c in cmds if t0 and t1 and t0 - 5 <= c.get("t", 0) <= t1 + 5
           and c.get("stack", 0) == m.get("stack", 0)]
    att = []
    for c in win:
        if c.get("who") != "attacker":
            continue
        ev = [ln for ln in (c.get("out") or "").splitlines() if ln.startswith("{")]
        att.append({"time": kst(c["t"]), "cmd": c["cmd"], "rc": c.get("rc"), "dur_s": c.get("dur_s"),
                    "events": [e[:300] for e in (ev[:1] + ev[-1:] if len(ev) > 1 else ev)]})
    mtd = [c for c in win if c.get("who") == "mtd"]
    mtd_change = [c for c in mtd if re.search(r"iptables (-t \w+ )?-(A|I|D|R)|ip (addr|address) (add|del)", c["cmd"])]
    steps = []
    for s in m.get("steps", []):
        steps.append({"i": s["i"], "technique": s["technique"], "start": kst(s["t_start"]), "end": kst(s["t_end"]),
                      "status": s.get("status"), "achieved": s.get("achieved"), "deceived": s.get("deceived"),
                      "tool_result": {k: str(v)[:160] for k, v in (s.get("attacker_log") or {}).items()},
                      "attacker_target": {k: v for k, v in (s.get("attacker_endpoints") or {}).items()
                                          if k in ("ATT_ROUTER", "ATT_WEB")},
                      "ground_truth": s.get("ground_truth")})
    last = m["steps"][-1] if m.get("steps") else None
    pe = None
    att_ip = (m.get("wifi_attacker") or {}).get("ip")
    if last and att_ip and pcapio.exists(rd / "wifi.pcap"):
        pe = pcap_evidence(rd / "wifi.pcap", att_ip, last["t_start"] - 1, last["t_end"] + 5, last["technique"])
    return {"run_id": m["run_id"], "dir": str(rd), "scenario": m["scenario"], "policy": m["policy"],
            "rep": int(re.search(r"_r(\d+)$", rd.name).group(1)), "seed": (m.get("provenance") or {}).get("argv"),
            "git": (m.get("provenance") or {}).get("git"), "start": kst(t0), "end": kst(t1),
            "duration_s": round(t1 - t0, 1) if t0 and t1 else None, "valid_run": m.get("valid_run"),
            "objective_reached": m.get("objective_reached"), "attacker_ip": att_ip, "files": files,
            "attacker_commands": att, "mtd_commands_total": len(mtd), "mtd_commands_changing": len(mtd_change),
            "mtd_command_examples": [{"time": kst(c["t"]), "cmd": c["cmd"], "rc": c.get("rc")} for c in mtd_change[:8]],
            "mtd_actions": [{"time": kst(a["t"]), **{k: v for k, v in a.items() if k != "t"}} for a in m.get("mtd_actions", [])][:40],
            "steps": steps, "pcap": pe}


_CMDS = []


def _one(rd):
    return one_run(rd, _CMDS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-root")
    ap.add_argument("--glob", default="*_r20[123]")
    ap.add_argument("--out")
    ap.add_argument("--one")
    ap.add_argument("--cmdlog")
    ap.add_argument("--jobs", type=int, default=1)
    x = ap.parse_args()
    if x.one:
        rd = Path(x.one)
        cmdlog = x.cmdlog or next((str(p / "logs" / "commands.jsonl") for p in rd.parents
                                   if (p / "logs" / "commands.jsonl").exists()), None)
        e = one_run(rd, load_cmds(cmdlog))
        print(json.dumps({k: e[k] for k in ("run_id", "start", "end", "objective_reached", "files")}, indent=1))
        print("steps:")
        for s in e["steps"]:
            print(f"  {s['i']} {s['technique']:20s} {s['start'][11:]}-{s['end'][11:]} status={s['status']} "
                  f"achieved={s['achieved']} target={s['attacker_target']} tool={s['tool_result']} gt={s['ground_truth']}")
        print("attacker commands:", len(e["attacker_commands"]), "| MTD commands:", e["mtd_commands_total"],
              f"(changing {e['mtd_commands_changing']})")
        if e["pcap"]:
            p = e["pcap"]
            print("wifi.pcap frames:", p["frames_total"], "attacker packets:", p["attacker_packets"])
            print("attacker SYN by port:", p["syn_by_port"], "| RST back:", p["rst_by_port"])
            print("last step: attacker SYN by port:", p["last_step_syn_by_port"], "| RST back:", p["last_step_rst_by_port"])
            print("MAVLink in last step:", json.dumps(p["mavlink_last_step"]))
            print("first frames:", json.dumps({k: v for k, v in p["first_frame"].items() if k.startswith(("SYN", "RST"))}))
            print("goal frames:", json.dumps(p["goal_frames"], ensure_ascii=False))
            print("FC heartbeat mode changes seen by the attacker:", json.dumps(p["heartbeat_mode_changes"]))
        return
    root = Path(x.run_root)
    cmds = load_cmds(root / "logs" / "commands.jsonl")
    out = Path(x.out)
    out.mkdir(parents=True, exist_ok=True)
    rds = [rd for rd in sorted((root / "data" / "mtd_closed_loop").glob(x.glob)) if (rd / "meta.json").exists()]
    global _CMDS
    _CMDS = cmds
    if x.jobs > 1:                                  # one run per worker (fork: the command log is shared, not copied)
        import multiprocessing as mp
        with mp.get_context("fork").Pool(x.jobs) as pool:
            runs = []
            for r in pool.imap(_one, rds):
                runs.append(r)
                print(r["run_id"], r["objective_reached"], flush=True)
    else:
        runs = []
        for rd in rds:
            runs.append(one_run(rd, cmds))
            print(runs[-1]["run_id"], runs[-1]["objective_reached"], flush=True)
    man = [f"{f['sha256']}  {f['path']}" for r in runs for f in r["files"].values()]
    (out / "manifest.sha256").write_text("\n".join(man) + "\n")
    (out / "evidence.json").write_text(json.dumps(runs, indent=1, ensure_ascii=False, default=str))
    print("runs", len(runs), "files", len(man))


if __name__ == "__main__":
    main()
