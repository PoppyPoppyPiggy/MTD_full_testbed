#!/usr/bin/env python3
"""
Live progress page for the DVD CTI / MTD experiments - no server, no port, no container.

Every --every seconds (default 15) this reads only files the experiments already write under ~/tifs (logs, run
folders, result JSON) plus nvidia-smi, and writes
    ~/tifs/results/live/status.json        machine-readable state (also read by tools/tifs_console.py watch)
    ~/tifs/results/live/live.html          a notebook-style page that reloads itself (open it as a file)
and copies live.html to --copy-to (default: the Windows desktop folder tifs_view).

It sends nothing to the testbed.  Run it at low priority:
    nice -n 19 python tools/live_dashboard.py            (loop)
    python tools/live_dashboard.py --once                (one update)
"""
from __future__ import annotations

import argparse
import html
import inspect
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.plotting import style as S  # noqa: E402

S.use(screen=True)
from tifs.plotting import annotate as A  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

ROOT = Path(os.path.expanduser("~user/tifs")) if os.geteuid() == 0 else Path.home() / "tifs"
DATA, LOGS, RES = ROOT / "data", ROOT / "logs", ROOT / "results"
LIVE = RES / "live"
KST = timezone(timedelta(hours=9))
MECHS = ["ip_shuffle", "mav_port_hop", "mav_decoy", "web_port_hop", "rate_limit", "src_quarantine",
         "fc_stream_div", "wifi_psk_rot", "wifi_chan_hop"]
MODELS = ["rf", "xgb", "minirocket", "gru", "tcn", "transformer"]
MODEL_NAME = {"rf": "RF two-stage (current)", "xgb": "XGBoost", "minirocket": "MiniRocket", "gru": "GRU",
              "tcn": "Causal TCN", "transformer": "Causal Transformer"}
SHORT = {"recon_scan": "recon", "mavlink_fingerprint": "fingerprint", "cc_bruteforce": "cc_brute",
         "param_extract": "param", "mission_extract": "mission", "battery_spoof": "batt_spoof",
         "flight_termination": "terminate", "waypoint_inject": "waypoint", "mode_inject": "mode", "link_flood": "flood"}
BLUES = LinearSegmentedColormap.from_list("lv", ["#FFFFFF", "#9CC3E6", "#0072B2", "#08306B"])


# ============================================================================================ collection
def sh(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except Exception:  # noqa: BLE001
        return ""


def running(pattern):
    """pids of processes whose command line contains pattern (exact substring, this process excluded)"""
    out = []
    for p in Path("/proc").iterdir():
        if not p.name.isdigit() or int(p.name) == os.getpid():
            continue
        try:
            cmd = (p / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except Exception:  # noqa: BLE001
            continue
        if pattern in cmd and "live_dashboard" not in cmd:
            out.append(int(p.name))
    return out


def proc_start(pid):
    try:
        ticks = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19])
        boot = float(next(line for line in Path("/proc/stat").read_text().splitlines() if line.startswith("btime")).split()[1])
        return boot + ticks / os.sysconf("SC_CLK_TCK")
    except Exception:  # noqa: BLE001
        return None


def read(p, n=None):
    try:
        t = Path(p).read_text(errors="replace")
    except Exception:  # noqa: BLE001
        return "" if n is None else []
    return t if n is None else t.splitlines()[-n:]


def kst(ts):
    return datetime.fromtimestamp(ts, KST).strftime("%m-%d %H:%M") if ts else "-"


def eta(start, done, total):
    if not start or done <= 0 or total <= done:
        return None
    return time.time() + (time.time() - start) / done * (total - done)


def stage_mtd5():
    log = read(LOGS / "mtd_pipeline5.log")
    alive = bool(running("mtd_pipeline5.sh"))
    eff = re.findall(r"\[(\d+)/(\d+)\]", read(LOGS / "mtd_effect.log"))
    cl_done = len(re.findall(r"closed loop \S+ \S+ rc=", log))
    st = [
        {"name": "Effect matrix (missing rows)", "done": int(eff[-1][0]) if eff else 0,
         "total": int(eff[-1][1]) if eff else 1, "state": "done" if "effect matrix rc" in log else "running"},
        {"name": "PPO-Lagrangian, fixed attacker", "done": int("ppo rediscover=none" in log), "total": 1},
        {"name": "PPO-Lagrangian, re-discovering attacker (60 s)", "done": int("ppo rediscover=60" in log), "total": 1},
        {"name": "Closed-loop runs (7 scenarios x 4 policies)", "done": cl_done, "total": 28},
        {"name": "Analysis and notebook", "done": int("DONE" in log), "total": 1},
    ]
    return {"id": "mtd_pipeline5", "title": "MTD pipeline 5", "alive": alive, "finished": "DONE" in log,
            "stages": _states(st, alive)}


def stage_flows40():
    log = read(LOGS / "flows40_pipeline.log")
    alive = bool(running("flows40_pipeline.sh"))
    n_ok = len(list((DATA / "cti_flows40").glob("*/meta.json")))
    failed = len([p for d in DATA.glob("cti_flows40_failed_*") for p in d.glob("*/meta.json")])
    st = [
        {"name": "Wait for MTD pipeline 5", "done": int("collection start" in log), "total": 1},
        {"name": f"Collect 40 flows x 3 (failed and re-queued: {failed})", "done": n_ok, "total": 120},
        {"name": "Windows (1 s features)", "done": int("cti_windows_flows40" in log and "check_stage] csv" in log), "total": 1},
        {"name": "Model comparison on measured flows (GPU)", "done": int("flow40_report.json" in log), "total": 1},
        {"name": "Figures and report", "done": int("DONE" in log), "total": 1},
    ]
    starts = [p.stat().st_mtime for p in (DATA / "cti_flows40").glob("*/meta.json")]
    s = _states(st, alive)
    if starts and n_ok < 120:
        first = min(p.stat().st_ctime for p in (DATA / "cti_flows40").iterdir())
        s[1]["eta"] = eta(first, n_ok, 120)
    return {"id": "flows40", "title": "40 attack flows x 3 (measured)", "alive": alive, "finished": "DONE" in log,
            "stages": s}


def stage_gpu_eval():
    out = []
    for d in sorted(RES.glob("flow40_eval_*")):
        logf = d / "flow40_eval.log"
        if not logf.exists():
            continue
        lines = read(logf).splitlines()
        evals = [ln for ln in lines if re.search(r"seed \d+: acc", ln)]
        pids = running(f"flow39_eval.py --out {d}")
        protos = 2 if "aug" in d.name or (d / "predictions_aug.csv").exists() else 2
        total = (5 * 27 + 3 * 27) if protos == 2 else 5 * 27
        st0 = proc_start(pids[0]) if pids else None
        done = len(evals)
        fin = (d / "flow40_report.json").exists()
        out.append({"id": d.name, "title": f"GPU model comparison ({d.name})", "alive": bool(pids), "finished": fin,
                    "stages": [{"name": "Train + evaluate (folds x models x seeds)", "done": total if fin else done,
                                "total": total, "state": "done" if fin else ("running" if pids else "stopped"),
                                "eta": None if fin else eta(st0, done, total)}]})
    return out


def stage_followup():
    log = read(LOGS / "followup_pipeline.log")
    alive = bool(running("followup_pipeline.sh"))
    eff = re.findall(r"\[(\d+)/(\d+)\]", read(LOGS / "mtd_effect_r5.log"))
    cm = re.findall(r"\[(\d+)/(\d+)\]", read(LOGS / "mtd_countermoves.log"))
    cl_done = len(re.findall(r"closed loop r\d \S+ \S+ rc=", log))
    an = {}
    try:
        an = json.loads((RES / "effect_analysis" / "effect_analysis.json").read_text()).get("state", {})
    except Exception:  # noqa: BLE001
        pass
    cal_run = bool(running("flow40_eval_real_cal"))
    eff_run = bool(running("measure_mtd_effect.py"))
    st = [
        {"name": "CTI re-calibration (GPU, validation share 0.3)", "done": int("cti recalibration rc" in log), "total": 1,
         "state": "done" if "cti recalibration rc" in log else ("running" if cal_run else None)},
        {"name": "Effect matrix, 5 repetitions (cells measured)", "done": int(eff[-1][0]) if eff else 0,
         "total": int(eff[-1][1]) if eff else 600,
         "state": "done" if "effect matrix x5 rc" in log else ("running" if eff_run else None)},
        {"name": f"Effect analysis (repetitions analysed: {an.get('reps_complete', 0)} of {an.get('reps_planned', 5)})",
         "done": an.get("reps_complete", 0), "total": an.get("reps_planned", 5)},
        {"name": "Counter-moves: decoy / quarantine (trials)", "done": int(cm[-1][0]) if cm else 0,
         "total": int(cm[-1][1]) if cm else 1, "state": "done" if "countermoves rc" in log else None},
        {"name": "Closed loop, repetitions 1-4 (7 scenarios x 4 policies)", "done": cl_done, "total": 112},
        {"name": "PPO-Lagrangian against A2 (3 budgets x 10 seeds)", "done": int("ppo A2 training done" in log), "total": 1},
        {"name": "Tests, attacker comparison, figures, notebook", "done": int("DONE" in log), "total": 1},
    ]
    for s in st:
        if s.get("state") is None:
            s.pop("state", None)
    s = _states(st, alive)
    m = re.search(r"(.*) effect matrix x5 start", log)
    if eff and m and "effect matrix x5 rc" not in log:
        try:
            t0 = datetime.strptime(m.group(1).strip(), "%a %b %d %H:%M:%S KST %Y").replace(tzinfo=KST).timestamp()
            s[1]["eta"] = eta(t0, int(eff[-1][0]), int(eff[-1][1]))
        except ValueError:
            pass
    return {"id": "followup", "title": "Follow-up measurements (attacker strengthening)", "alive": alive,
            "finished": "DONE" in log, "stages": s}


def effect_state():
    try:
        an = json.loads((RES / "effect_analysis" / "effect_analysis.json").read_text())
    except Exception:  # noqa: BLE001
        return None
    c, no = an["consistency"], an["noisy_or"]
    return {"state": an["state"], "summary": an["summary"], "mtime": (RES / "effect_analysis" / "effect_analysis.json").stat().st_mtime,
            "kappa": c.get("fleiss_kappa"), "mixed": c["mixed"], "flips": c["vs_single"]["flips"],
            "flips_out": c["vs_single"]["flips_outside_ci"], "compared": c["vs_single"]["compared"],
            "noisy": no["by_n_active"], "flagged": [(g["tech"], g["n_active"], g["k"], g["n"], g["pred"], g["verdict"])
                                                    for g in no["flagged"]],
            "front": an["pareto"]["front"]}


def _states(st, alive):
    first_open = True
    for s in st:
        if s.get("state") in ("done", "running"):      # set by the stage itself (parallel stages)
            first_open = first_open and s["state"] == "done"
            continue
        if s["done"] >= s["total"]:
            s["state"] = "done"
        elif first_open and alive:
            s["state"], first_open = "running", False
        else:
            s["state"] = "waiting" if alive else "stopped"
            first_open = False
    return st


def current_run():
    """the run under way: newest folder of the flow collection or the closed loop touched in the last 10 min"""
    cands = []
    for base in (DATA / "cti_flows40", DATA / "mtd_closed_loop", DATA / "cti_campaigns"):
        if base.exists():
            cands += [p for p in base.iterdir() if p.is_dir()]
    cands = [p for p in cands if time.time() - p.stat().st_mtime < 600]
    if not cands:
        return None
    d = max(cands, key=lambda p: p.stat().st_mtime)
    r = {"dir": str(d), "run_id": d.name, "live": not (d / "meta.json").exists()}
    if (d / "progress.json").exists() and r["live"]:
        try:
            r.update(json.loads((d / "progress.json").read_text()))
        except Exception:  # noqa: BLE001
            pass
    elif (d / "meta.json").exists():
        m = json.loads((d / "meta.json").read_text())
        r.update({k: m.get(k) for k in ("flow", "scenario", "context", "path", "policy", "t_capture_start", "status")})
        r["steps"] = [{k: s.get(k) for k in ("i", "technique", "t_start", "t_end", "status", "achieved")}
                      for s in m.get("steps", [])]
    if not r.get("path"):                    # closed-loop run under way: meta.json is written at its end
        mm = re.match(r"\d{8}T\d{6}_(SC\d_\w+?)_(flight|ground)_(\w+)_r\d+$", d.name)
        if mm:
            from tifs.scenarios import SCENARIOS
            r.update(scenario=mm.group(1), context=mm.group(2), policy=mm.group(3),
                     path=SCENARIOS.get(mm.group(1), {}).get("steps"), t_capture_start=d.stat().st_ctime)
    if (d / "mtd_actions.jsonl").exists():
        r["mtd_events"] = [json.loads(x) for x in read(d / "mtd_actions.jsonl").splitlines()[-400:] if x.strip()]
    return r


def last_closed_loop():
    d = DATA / "mtd_closed_loop"
    metas = sorted(d.glob("*/meta.json"), key=lambda p: p.stat().st_mtime) if d.exists() else []
    if not metas:
        return None
    m = json.loads(metas[-1].read_text())
    return {"run_id": m["run_id"], "scenario": m.get("scenario"), "policy": m.get("policy"),
            "log": [{"t": e["t_rel"], "applied": e.get("applied", {}), "pkts": e.get("pkts", {})}
                    for e in m.get("mtd_log", [])]}


def network():
    try:
        rows = json.loads((RES / "mtd_resource_costs.json").read_text())["rows"]
    except Exception:  # noqa: BLE001
        return []
    agg = {}
    for r in rows:
        k = (r["mech"], r["level"], r.get("context", "flight"))
        agg.setdefault(k, []).append(r)
    return [{"mech": m, "level": lv, "context": c, "c2_gap_s": float(np.mean([x["c2_gap_s"] for x in v])),
             "legit_unavail": float(np.mean([x.get("legit_unavail", 0) for x in v])), "n": len(v)}
            for (m, lv, c), v in sorted(agg.items())]


def latency(max_runs=60):
    """active-probe RTTs of the most recent runs (and the run under way), split by path and phase"""
    dirs = []
    for base in (DATA / "cti_flows40", DATA / "cti_probecheck_on"):
        if base.exists():
            dirs += [p for p in base.iterdir() if (p / "probe.jsonl").exists()]
    dirs = sorted(dirs, key=lambda p: p.stat().st_mtime)[-max_runs:]
    samples = {}
    loss = {}
    for d in dirs:
        try:
            m = json.loads((d / ("meta.json" if (d / "meta.json").exists() else "progress.json")).read_text())
        except Exception:  # noqa: BLE001
            continue
        st = m.get("steps") or []
        ta = m.get("t_attack_start") or (st[0]["t_start"] if st else None)
        tb = m.get("t_attack_end") or (st[-1]["t_end"] if st and len(st) == len(m.get("path") or [])
                                       and (d / "meta.json").exists() else None)
        for ln in read(d / "probe.jsonl").splitlines():
            try:
                r = json.loads(ln)
            except Exception:  # noqa: BLE001
                continue
            if r.get("kind") not in ("timesync", "command_ack"):
                continue
            t = r["t_send"]
            ph = "pre" if ta is None or t < ta else ("attack" if tb is None or t < tb else "post")
            key = (r["path"], r["kind"], ph)
            loss.setdefault(key, [0, 0])
            loss[key][0] += 1
            if r["rtt_ms"] is None:
                loss[key][1] += 1
            else:
                samples.setdefault(key, []).append(r["rtt_ms"])
    table = []
    for key in sorted(loss):
        x = np.array(samples.get(key, []), float)
        j = 0.0
        for dd in np.diff(x):
            j += (abs(dd) - j) / 16
        table.append({"path": key[0], "kind": key[1], "phase": key[2], "n": int(x.size),
                      "p50": float(np.percentile(x, 50)) if x.size else None,
                      "p95": float(np.percentile(x, 95)) if x.size else None,
                      "p99": float(np.percentile(x, 99)) if x.size else None,
                      "jitter_ms": round(j, 3) if x.size > 1 else None,
                      "loss_pct": round(100 * loss[key][1] / loss[key][0], 2)})
    ts = {f"{p}|{ph}": v[-5000:] for (p, k, ph), v in samples.items() if k == "timesync"}
    return {"runs": len(dirs), "table": table, "timesync": ts}


def gpu(prev):
    q = sh(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
            "--format=csv,noheader,nounits"]).strip()
    hist = (prev or {}).get("history", [])[-239:]
    if not q:
        return {"name": None, "history": hist}
    name, util, mu, mt, temp, pw = [x.strip() for x in q.split(",")]
    hist.append([time.time(), float(util), float(mu)])
    return {"name": name, "util": float(util), "mem_used": float(mu), "mem_total": float(mt), "temp": float(temp),
            "power": float(pw) if pw.replace(".", "").isdigit() else None, "history": hist}


def training():
    evals, hist = [], []
    for d in sorted(RES.glob("flow40_eval_*")):
        fold, proto = None, None
        for ln in read(d / "flow40_eval.log").splitlines():
            m = re.match(r"\s*fold (\d+)", ln)
            if ln.startswith("== real"):
                proto = "real"
            elif ln.startswith("== aug"):
                proto = "aug"
            if m:
                fold = int(m.group(1))
            m = re.search(r"(\w+)\s+seed (\d+): acc ([\d.]+) final ([\d.]+) ece ([\d.]+)->([\d.]+)", ln)
            if m:
                evals.append({"run": d.name, "proto": proto, "fold": fold, "model": m.group(1), "seed": int(m.group(2)),
                              "acc": float(m.group(3)), "final": float(m.group(4)), "ece_raw": float(m.group(5)),
                              "ece_cal": float(m.group(6))})
        for x in read(d / "train_history.jsonl").splitlines()[-3000:]:
            try:
                hist.append(json.loads(x) | {"run": d.name})
            except Exception:  # noqa: BLE001
                pass
    return {"evals": evals, "history": hist}


def identification():
    """accuracy by steps seen: the 40-flow comparison when it has finished, else the 7-scenario P3 evaluation"""
    for d in sorted(RES.glob("flow40_eval_*"), key=lambda p: p.stat().st_mtime, reverse=True):
        f = d / "flow40_report.json"
        if f.exists():
            rep = json.loads(f.read_text())
            proto = "real" if "real" in rep["protocols"] else next(iter(rep["protocols"]))
            pm = rep["protocols"][proto]["per_model"]
            steps = sorted({int(k) for o in pm.values() for k in o["by_step"]})
            any_m = next(iter(pm.values()))
            return {"source": f"{d.name} / protocol {proto}", "classes": 40, "steps": steps,
                    "bound": [any_m["by_step"][str(k)]["prefix_bound"]["mean"] for k in steps],
                    "models": {m: {"mean": [o["by_step"].get(str(k), {}).get("acc", {}).get("mean") for k in steps],
                                   "sd": [o["by_step"].get(str(k), {}).get("acc", {}).get("sd") for k in steps]}
                               for m, o in pm.items()}}
    try:       # 7 fixed scenarios, protocol P3 (cti/train_eval_scenario.py); its step keys are 0-based
        m = json.loads((RES / "cti_scenario_eval" / "scenario_eval_report.json").read_text())["P3_aug_plus_real_cv"]
        acc, orc = m["scenario_acc_by_steps_seen"], m["scenario_prefix_oracle_by_steps_seen"]
    except Exception:  # noqa: BLE001
        return None
    ks = sorted(acc, key=int)
    return {"source": "7 fixed scenarios, RF two-stage, protocol P3 (the 40-flow comparison replaces this when it "
                      "finishes)", "classes": 7, "steps": [int(k) + 1 for k in ks], "bound": [orc[k] for k in ks],
            "models": {"rf": {"mean": [acc[k] for k in ks], "sd": [0] * len(ks)}}}


LOG_FILES = ["mtd_pipeline5.log", "mtd_effect.log", "multi_mtd_ppo_none.log", "multi_mtd_ppo_60.log",
             "closed_loop.log", "flows40_pipeline.log", "cti_flows40.log", "flow40_eval_aug.log", "flow40_eval.log",
             "followup_pipeline.log", "mtd_effect_r5.log", "mtd_countermoves.log", "flow40_eval_cal.log",
             "effect_analysis.log"]


def logs():
    files = [LOGS / f for f in LOG_FILES if (LOGS / f).exists()]
    files = sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)[:3]
    out = []
    for p in files:
        lines = [ln for ln in read(p, 60) if "Warning" not in ln and "warnings.warn" not in ln
                 and not ln.lstrip().startswith(("self.", "return func", "c /=", "warnings.")) and "RuntimeWarning" not in ln and ln.strip()]
        out.append({"file": p.name, "mtime": p.stat().st_mtime, "lines": lines[-14:]})
    return out


def collect(prev=None):
    return {"t": time.time(), "t_kst": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
            "pipelines": [stage_followup(), stage_flows40(), stage_mtd5(), *stage_gpu_eval()],
            "current_run": current_run(), "effect": effect_state(),
            "last_closed_loop": last_closed_loop(), "network": network(), "latency": latency(), "gpu": gpu((prev or {}).get("gpu")),
            "training": training(), "identification": identification(), "logs": logs()}


# ============================================================================================ figures
def svg(fig):
    buf = io.StringIO()
    fig.savefig(buf, format="svg")
    plt.close(fig)
    s = buf.getvalue()
    s = s[s.find("<svg"):]
    # scale to the column width (a 7.16 in figure is shown ~1000 px wide, so 9 pt text reads as ~13 pt)
    s = re.sub(r'<svg([^>]*?) width="[^"]+" height="[^"]+"', r'<svg\1 style="width:100%;height:auto"', s, count=1)
    return s


def fig_attack(st):
    """attack steps of the run under way: one row per technique step, bar = time the step ran"""
    r = st.get("current_run") or {}
    path = r.get("path") or []
    if not path:
        return None
    t0 = r.get("t_capture_start") or time.time()
    fig, ax = S.figure("double", 0.22)
    done = {s["i"]: s for s in r.get("steps") or []}
    now = time.time() - t0
    for i, tech in enumerate(path):
        s = done.get(i)
        if s:
            ok = s.get("achieved")
            col = S.OKABE_ITO[2] if ok else (S.OKABE_ITO[1] if ok is False else S.GREY)
            ax.barh(i, s["t_end"] - s["t_start"], left=s["t_start"] - t0, color=col, height=0.6)
            ax.text(s["t_end"] - t0 + 2, i, ("achieved" if ok else "not achieved") +
                    (f" ({s['status']})" if s.get("status") not in (None, "ok") else ""), va="center", fontsize=6)
        elif r.get("current_i") == i:
            start = max([d["t_end"] - t0 for d in done.values()] or [20])
            ax.barh(i, max(0.5, now - start), left=start, color="white", edgecolor=S.OKABE_ITO[0], hatch="////",
                    height=0.6, linewidth=0.6)
            ax.text(now + 2, i, "running", va="center", fontsize=6, color=S.OKABE_ITO[0])
    ax.axvline(now, color=S.GREY, lw=0.5, ls=":")
    ax.set_yticks(range(len(path)), [f"{i + 1}. {SHORT.get(t, t)}" for i, t in enumerate(path)])
    ax.invert_yaxis()
    ax.set_xlim(0, max(60, now + 25))
    S.label(ax, "Time since capture start (s)", "Attack step")
    return svg(fig)


def fig_mtd(st):
    """MTD mechanisms over time: level applied per second (last closed-loop run)"""
    cl = st.get("last_closed_loop")
    if not cl or not cl["log"]:
        return None
    T = max(e["t"] for e in cl["log"]) + 1
    M = np.zeros((len(MECHS), T))
    for e in cl["log"]:
        for j, m in enumerate(MECHS):
            v = e["applied"].get(m)
            M[j, e["t"]] = float(v) if isinstance(v, (int, float)) else (1.0 if v else 0.0)
    fig, ax = S.figure("double", 0.27)
    im = ax.imshow(M, aspect="auto", cmap=BLUES, vmin=0, vmax=1, interpolation="nearest",
                   extent=(0, T, len(MECHS) - 0.5, -0.5))
    ax.set_yticks(range(len(MECHS)), MECHS)
    S.label(ax, "Time since capture start (s)", "MTD mechanism")
    cb = fig.colorbar(im, ax=ax, fraction=0.025, pad=0.01)
    cb.set_label("Level applied (0-1)")
    cb.outline.set_linewidth(0.4)
    return svg(fig)


def fig_network(st):
    rows = [r for r in st.get("network") or [] if r["context"] == "flight"]
    if not rows:
        return None
    rows = sorted(rows, key=lambda r: (r["mech"] != "none", r["mech"], r["level"]))
    fig, axs = S.figure("double", 0.05 + 0.017 * len(rows), 1, 2)
    lab = [f"{r['mech']}" + (f" @{r['level']:g}" if r["mech"] != "none" else "") for r in rows]
    y = np.arange(len(rows))
    for ax, key, xl, ref in ((axs[0], "c2_gap_s", "Longest C2 heartbeat gap (s)", 1.0),
                             (axs[1], "legit_unavail", "Legitimate requests unavailable (fraction)", None)):
        v = [r[key] for r in rows]
        ax.hlines(y, 0, v, color=S.LIGHT, lw=1.2)
        ax.plot(v, y, "o", color=S.OKABE_ITO[0], ms=3)
        if ref:
            ax.axvline(ref, color=S.GREY, lw=0.5, ls="--")
            ax.text(ref, -1.2, " 1 s heartbeat period", fontsize=5.5, color=S.GREY)
        ax.set_yticks(y, lab if ax is axs[0] else [""] * len(y))
        ax.invert_yaxis()
        S.label(ax, xl, "MTD mechanism @ level" if ax is axs[0] else "")
    S.panel(axs[0], "a")
    S.panel(axs[1], "b")
    return svg(fig)


def fig_latency(st):
    """ECDF of the TIMESYNC round-trip time GCS -> FC -> GCS per path, before vs during the attack"""
    ts = (st.get("latency") or {}).get("timesync") or {}
    if not ts:
        return None
    fig, axs = S.figure("double", 0.32, 1, 2)
    for ax, path, letter in ((axs[0], "wired", "a"), (axs[1], "wifi", "b")):
        for ph, col, ls in (("pre", S.OKABE_ITO[0], "-"), ("attack", S.OKABE_ITO[1], "-"), ("post", S.GREY, ":")):
            x = ts.get(f"{path}|{ph}", [])
            if len(x):
                A.ecdf(ax, x, color=col, linestyle=ls, p95=ph != "post",
                       label=f"{ {'pre': 'before attack', 'attack': 'during attack', 'post': 'after attack'}[ph]} (n={len(x)})")
        ax.set_ylim(0, 1.01)
        ax.grid(True)
        S.label(ax, f"Round-trip time, {'wired' if path == 'wired' else 'Wi-Fi C2'} path (ms)",
                "Cumulative fraction of probes" if path == "wired" else "")
        ax.legend(loc="lower right")
        S.panel(ax, letter)
    return svg(fig)


def latency_table(st):
    t = (st.get("latency") or {}).get("table") or []
    if not t:
        return ""
    f = lambda v: "-" if v is None else f"{v:.1f}"  # noqa: E731
    rows = "".join(f"<tr><td>{esc(r['path'])}</td><td>{esc(r['kind'])}</td><td>{esc(r['phase'])}</td>"
                   f"<td class='num'>{r['n']}</td><td class='num'>{f(r['p50'])}</td><td class='num'>{f(r['p95'])}</td>"
                   f"<td class='num'>{f(r['p99'])}</td><td class='num'>{f(r['jitter_ms'])}</td>"
                   f"<td class='num'>{r['loss_pct']:.1f}</td></tr>" for r in t)
    return ("<table><tr><th>Path</th><th>Probe</th><th>Phase</th><th class='num'>n</th><th class='num'>RTT p50 (ms)</th>"
            "<th class='num'>p95 (ms)</th><th class='num'>p99 (ms)</th><th class='num'>Jitter RFC 3550 (ms)</th>"
            f"<th class='num'>Loss (%)</th></tr>{rows}</table>")


def fig_gpu(st):
    tr, g = st.get("training") or {}, st.get("gpu") or {}
    fig, axs = S.figure("double", 0.3, 1, 2)
    ax = axs[0]
    hist = tr.get("history") or []
    if hist:
        last_run = hist[-1]["run"]
        for m in MODELS:
            pts = [h for h in hist if h["model"] == m and h["run"] == last_run]
            for key in sorted({(h["fold"], h["seed"]) for h in pts})[-5:]:
                c = [h for h in pts if (h["fold"], h["seed"]) == key]
                ax.plot([h["epoch"] for h in c], [h["val_acc"] for h in c], color=S.color_for(m, MODELS), lw=0.7,
                        alpha=0.8, label=MODEL_NAME[m] if key == sorted({(h["fold"], h["seed"]) for h in pts})[-1] else None)
        S.label(ax, "Epoch", "Validation accuracy (windows)")
    else:
        ev = tr.get("evals") or []
        for m in MODELS:
            idx = [i for i, e in enumerate(ev) if e["model"] == m]
            if idx:
                ax.plot([i + 1 for i in idx], [ev[i]["acc"] for i in idx], "o", ms=2.5, color=S.color_for(m, MODELS),
                        label=MODEL_NAME[m])
        S.label(ax, "Evaluation number (fold x seed)", "Test accuracy (attack windows)")
    ax.set_ylim(0, 1)
    ax.legend(loc="upper left", ncol=2)
    S.panel(ax, "a")
    ax = axs[1]
    h = np.array(g.get("history") or [[time.time(), 0, 0]])
    tm = (h[:, 0] - h[-1, 0]) / 60
    ax.plot(tm, h[:, 1], color=S.OKABE_ITO[0], label="GPU utilisation (%)")
    if g.get("mem_total"):
        ax.plot(tm, 100 * h[:, 2] / g["mem_total"], color=S.OKABE_ITO[1], label="GPU memory used (%)")
    ax.set_ylim(0, 100)
    S.label(ax, "Time relative to now (min)", "Utilisation (%)")
    ax.legend(loc="upper left")
    S.panel(ax, "b")
    return svg(fig)


def fig_ident(st):
    idf = st.get("identification")
    if not idf:
        return None
    fig, ax = S.figure("single", 0.8)
    k = idf["steps"]
    ax.plot(k, idf["bound"], color="black", ls="--", lw=1, marker="", label="Prefix bound")
    best, best_acc = None, -1
    for m, v in idf["models"].items():
        mu = np.array([np.nan if x is None else x for x in v["mean"]], float)
        sd = np.array([0 if x is None else x for x in v["sd"]], float)
        ax.errorbar(k, mu, yerr=sd, **S.series(0, m, MODELS), label=MODEL_NAME.get(m, m))
        if np.nanmean(mu) > best_acc:
            best, best_acc = (k, mu), np.nanmean(mu)
    if best is not None:
        A.mark_inflections(ax, best[0], best[1], method="knee")
    ax.set_xticks(k)
    ax.set_ylim(0, 1.02)
    S.label(ax, "Attack steps seen", "Scenario identification accuracy")
    ax.legend(loc="upper left")
    return svg(fig)


# ============================================================================================ page
CSS = """
:root{--ink:#111;--ink2:#555;--rule:#e3e3e3;--accent:#0072B2;--bad:#B3261E;--ok:#00704A}
*{box-sizing:border-box}body{margin:0;background:#fff;color:var(--ink);font:15px/1.55 Arial,Helvetica,sans-serif}
header{border-bottom:1px solid var(--rule)}.bar{max-width:1040px;margin:0 auto;padding:14px 20px;display:flex;
justify-content:space-between;align-items:baseline;font-size:12px;color:var(--ink2)}.bar b{color:var(--ink);letter-spacing:.06em}
main{max-width:1040px;margin:0 auto;padding:8px 20px 60px}
h1{font:700 34px/1.15 Georgia,'Times New Roman',serif;margin:26px 0 6px}
.standfirst{font:17px/1.5 Georgia,serif;color:#333;margin:0 0 18px}
.meta{font-size:12px;color:var(--ink2);border-top:1px solid var(--rule);border-bottom:1px solid var(--rule);padding:6px 0;margin-bottom:8px}
.cell{border-top:1px solid var(--rule);padding:18px 0 8px;display:grid;grid-template-columns:62px 1fr;gap:0 10px}
.prompt{font:12px/1.4 'DejaVu Sans Mono',Consolas,monospace;color:var(--accent);padding-top:4px}
.prompt.out{color:#B05A00}
h2{font:700 21px/1.25 Georgia,serif;margin:0 0 4px}
.desc{color:#333;margin:0 0 8px;font-size:14px}
details{margin:6px 0 10px}summary{cursor:pointer;font-size:12px;color:var(--ink2)}
pre{font:12px/1.45 'DejaVu Sans Mono',Consolas,monospace;background:#f7f7f5;border:1px solid var(--rule);padding:10px 12px;
overflow:auto;margin:6px 0;white-space:pre}
pre.console{background:#fbfbfa;max-height:330px}.err{color:var(--bad);font-weight:700}.okl{color:var(--ok)}
figure{margin:6px 0 4px}figure svg{width:100%;height:auto}
figcaption{font-size:12.5px;color:#333;line-height:1.45;margin-top:4px}figcaption b{color:var(--ink)}
table{border-collapse:collapse;width:100%;font-size:13px}td,th{padding:6px 6px;border-bottom:1px solid var(--rule);text-align:left}
th{font-weight:700;color:var(--ink2);font-size:12px}.num{text-align:right;font-variant-numeric:tabular-nums}
.pg{height:6px;background:#eee;border-radius:3px;overflow:hidden;min-width:120px}.pg i{display:block;height:100%;background:var(--accent)}
.st{font-size:11px;padding:1px 6px;border-radius:9px;border:1px solid currentColor;white-space:nowrap}
.st.running{color:var(--accent)}.st.done{color:var(--ok)}.st.waiting{color:#8a6d00}.st.stopped{color:var(--bad)}
.empty{color:var(--ink2);font-style:italic;font-size:13px}
.kv{display:flex;gap:22px;flex-wrap:wrap;font-size:13px;margin:4px 0 8px}.kv b{font-size:18px;font-family:Georgia,serif;display:block}
"""

JS = """
const K='tifs_live_scroll';
window.addEventListener('load',()=>{const y=sessionStorage.getItem(K);if(y)window.scrollTo(0,+y);
 const o=JSON.parse(sessionStorage.getItem(K+'d')||'[]');document.querySelectorAll('details').forEach((d,i)=>{if(o.includes(i))d.open=true});});
function save(){sessionStorage.setItem(K,window.scrollY);const o=[];document.querySelectorAll('details').forEach((d,i)=>{if(d.open)o.push(i)});
 sessionStorage.setItem(K+'d',JSON.stringify(o));}
setTimeout(()=>{save();location.reload();},REFRESH*1000);
"""


def esc(s):
    return html.escape(str(s))


def code_of(fn):
    try:
        return inspect.getsource(fn)
    except Exception:  # noqa: BLE001
        return ""


class Page:
    def __init__(self):
        self.n, self.fig, self.parts = 0, 0, []

    def cell(self, title, desc, body, fn=None, caption=None):
        self.n += 1
        code = f"<details><summary>Show code</summary><pre>{esc(code_of(fn))}</pre></details>" if fn else ""
        cap = ""
        if caption:
            self.fig += 1
            cap = f"<figcaption><b>Fig. {self.fig} | {esc(caption[0])}</b> {esc(caption[1])}</figcaption>"
        self.parts.append(
            f"<section class='cell'><div class='prompt'>In [{self.n}]:</div><div><h2>{esc(title)}</h2>"
            f"<p class='desc'>{esc(desc)}</p>{code}</div>"
            f"<div class='prompt out'>Out[{self.n}]:</div><div>{body}{cap}</div></section>")


def pipeline_table(st):
    rows = ""
    for p in st["pipelines"]:
        rows += f"<tr><th colspan='5' style='padding-top:12px;color:#111;font-size:13px'>{esc(p['title'])}" \
                f"{' - finished' if p['finished'] else ('' if p['alive'] else ' - not running')}</th></tr>"
        for s in p["stages"]:
            frac = min(1.0, s["done"] / max(1, s["total"]))
            rows += (f"<tr><td>{esc(s['name'])}</td><td><span class='st {s['state']}'>{s['state']}</span></td>"
                     f"<td class='num'>{s['done']}/{s['total']}</td><td><div class='pg'><i style='width:{100*frac:.0f}%'></i>"
                     f"</div></td><td class='num'>{'ETA ' + kst(s['eta']) if s.get('eta') else ''}</td></tr>")
    return f"<table><tr><th>Stage</th><th>State</th><th class='num'>Done</th><th>Progress</th><th class='num'>Expected end (KST)</th></tr>{rows}</table>"


def run_summary(st):
    r = st.get("current_run")
    if not r:
        return "<p class='empty'>No run is being collected right now (no run folder changed in the last 10 min).</p>"
    what = r.get("flow") or r.get("scenario") or "-"
    pol = f" - policy {esc(r['policy'])}" if r.get("policy") else ""
    path = " &gt; ".join(esc(SHORT.get(t, t)) for t in r.get("path") or [])
    return (f"<div class='kv'><div><b>{esc(what)}</b>flow / scenario{pol}</div><div><b>{esc(r.get('context') or '-')}</b>context</div>"
            f"<div><b>{len(r.get('steps') or [])}/{len(r.get('path') or [])}</b>steps finished</div>"
            f"<div><b>{'live' if r.get('live') else 'finished'}</b>{esc(r['run_id'][:40])}</div></div><p class='desc'>{path}</p>")


def console(st):
    out = ""
    for f in st["logs"]:
        body = ""
        for ln in f["lines"]:
            e = esc(ln)
            if re.search(r"error|traceback|fail|rc=[1-9]|exception", ln, re.I):
                e = f"<span class='err'>{e}</span>"
            elif re.search(r"rc=0|DONE|OK\b|achieved=True", ln):
                e = f"<span class='okl'>{e}</span>"
            body += e + "\n"
        out += f"<p class='desc'><b>{esc(f['file'])}</b> - updated {kst(f['mtime'])}</p><pre class='console'>{body}</pre>"
    return out or "<p class='empty'>No logs yet.</p>"


def gpu_kv(st):
    g = st["gpu"]
    if not g.get("name"):
        return "<p class='empty'>nvidia-smi not available.</p>"
    return (f"<div class='kv'><div><b>{g['util']:.0f} %</b>{esc(g['name'])}</div><div><b>{g['mem_used']/1024:.1f} / "
            f"{g['mem_total']/1024:.0f} GB</b>memory</div><div><b>{g['temp']:.0f} °C</b>temperature</div>"
            f"<div><b>{len(st['training']['evals'])}</b>evaluations finished</div></div>")


EFF_FIGS = [("eff_cells", "Stop probability per mechanism and technique.", "Cell: S and Wilson 95 % CI; P0: "
              "achieved / runs without MTD."),
             ("eff_consistency", "Repeatability.", "a, cells by repetitions achieved (hatched: mixed); b, cells that "
              "differ from the earlier single-repetition matrix."),
             ("eff_noisy_or", "Independent blocking (noisy-OR) in closed loop.", "a, observed vs predicted P(achieve); "
              "b, combinations that deviate most, Holm-adjusted exact binomial test."),
             ("eff_strength", "Effect vs intensity.", "a, measured (rate limiting); b, moving mechanisms, model with "
              "measured h; ★ knee."),
             ("eff_pareto", "Effect vs resource cost.", "Filled + dashed staircase: non-dominated mechanisms.")]


def effect_body(st):
    e = st.get("effect")
    if not e:
        return ("<p class='empty'>No repetition of the 5-repetition matrix is complete yet - the first interim "
                "analysis appears when repetition 1 of 5 is finished.</p>")
    s, sm, nz = e["state"], e["summary"], e["noisy"]
    tag = "final" if s["status"] == "final" else f"interim - {s['reps_complete']} of {s['reps_planned']} repetitions"
    two = nz.get(">=2") or {}
    kap = "-" if e["kappa"] is None else f"{e['kappa']:.2f}"
    kv = (f"<div class='kv'><div><b>{esc(tag)}</b>updated {kst(e['mtime'])}</div>"
          f"<div><b>{sm['cells_S_1']} / {sm['cells_0_lt_S_lt_1']} / {sm['cells_S_0']}</b>cells S = 1 / 0 &lt; S &lt; 1 / S = 0</div>"
          f"<div><b>{kap}</b>Fleiss κ across repetitions</div>"
          f"<div><b>{e['flips']} ({e['flips_out']})</b>cells changed vs single run (outside CI)</div>"
          f"<div><b>{two.get('O', '-')} / {two.get('E', 0):.1f}</b>≥ 2 mechanisms: achieved / expected</div></div>")
    figs = ""
    for name, cap, sub in EFF_FIGS:
        if (RES / "effect_analysis" / "screen" / f"{name}.png").exists():
            figs += (f"<figure><img src='effect/{name}.png' style='width:100%' alt='{esc(name)}'>"
                     f"<figcaption><b>{esc(cap)}</b> {esc(sub)}</figcaption></figure>")
    return kv + figs


def _overnight():
    import importlib.util
    spec = importlib.util.spec_from_file_location("overnight_view", Path(__file__).resolve().parent / "overnight_view.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)     # re-read each cycle, so edits show without restarting the dashboard
    return m


def _live_now():
    """tools/live_now.py (big 'now running' header, per-job charts, recent events), re-read each cycle"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("live_now", Path(__file__).resolve().parent / "live_now.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def e2e_section():
    """end-to-end run (pipeline/00_run_all.sh): every chain's current step, finished steps and the console tail"""
    import json as _j
    runs = sorted(Path("/home/user/tifs/e2e").glob("e2e_*"), key=lambda p: p.stat().st_mtime) \
        if Path("/home/user/tifs/e2e").exists() else []
    if not runs:
        return ""
    run = runs[-1]
    ansi = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\r")
    out = f"<p class='desc'><b>{esc(run.name)}</b> - {esc(str(run))}</p>"
    for sf in sorted(run.glob("status_*.json")):
        try:
            s = _j.loads(sf.read_text())
        except Exception:  # noqa: BLE001
            continue
        hist = s.get("history", [])
        rows = "".join(f"<tr><td>{esc(h['step'])}</td><td>{esc(h.get('desc', ''))}</td><td>{esc(h['start'][11:19])}</td>"
                       f"<td>{esc(h.get('end', '')[11:19])}</td><td><span class='st {'done' if h.get('result') == 'ok' else ('failed' if h.get('result') == 'failed' else 'running')}'>"
                       f"{esc(h.get('result', 'running'))}</span></td></tr>" for h in hist[-12:])
        out += (f"<h3 style='font-size:14px'>chain {esc(s.get('chain', sf.stem))}: <b>{esc(s.get('step', ''))}</b> "
                f"({esc(s.get('state', ''))}, {esc(s.get('updated', '')[11:19])})</h3>"
                f"<table><tr><th>step</th><th>what</th><th>start</th><th>end</th><th>state</th></tr>{rows}</table>")
        log = run / (s.get("console") or "")
        if log.is_file():
            lines = [ln for ln in ansi.sub("", log.read_text(errors="replace")).splitlines() if ln.strip()][-25:]
            out += f"<pre class='console'>{esc(chr(10).join(lines))}</pre>"
    rep = run / "report.html"
    if rep.exists():
        out += f"<p class='desc'>Report so far: {esc(str(rep))}</p>"
    return out


def render(st, refresh):
    pg = Page()
    try:
        e2e = e2e_section()
    except Exception as e:  # noqa: BLE001
        e2e = f"<p class='empty'>e2e view failed: {esc(repr(e))}</p>"
    if e2e:
        pg.cell("End-to-end run from boot (pipeline/00_run_all.sh)", "Current step of each chain (main = testbed in "
                "order; cti / ppo = offline chains beside it), the steps finished so far, and the last lines of the "
                "current step's terminal.", e2e, fn=None)
    try:
        now = _live_now().section()
    except Exception as e:  # noqa: BLE001
        now = f"<p class='empty'>live_now failed: {esc(repr(e))}</p>"
    try:
        ov = _overnight()
        status, latest = now, ov.fragment(embed=False, rel="overnight")
    except Exception as e:  # noqa: BLE001
        status, latest = now + f"<p class='empty'>overnight view failed: {esc(repr(e))}</p>", ""
    if latest:
        pg.cell("Latest results (overnight 16 -> 17 Dec)", "Corrected PPO sweep v3, timing-race model, "
                "member-synchronised port-hop cost, budget sweep and flight closed loop (exploratory), CTI retrained on "
                "pooled wired + Wi-Fi data, Wi-Fi attacker path, and the decision log.", latest, fn=None)
    pg.cell("Pipeline progress", "Each stage of the running pipelines, read from their logs and output folders. "
            "Expected end times are linear extrapolations from the pace so far.", pipeline_table(st), fn=stage_mtd5)
    f = fig_attack(st)
    pg.cell("Attack behaviour of the current run", "The attacker executes the flow step by step; a step is "
            "'achieved' only when its real effect is confirmed (FC state change or real data returned).",
            run_summary(st) + (f"<figure>{f}</figure>" if f else ""), fn=fig_attack,
            caption=("Attack steps over time.", "Bars span the time each technique ran; green = achieved, orange = "
                     "not achieved, hatched = running. Dotted line: now.") if f else None)
    f = fig_mtd(st)
    cl = st.get("last_closed_loop")
    pg.cell("MTD actions", "Level each moving-target-defence mechanism applied in every 1 s decision of the latest "
            "closed-loop run" + (f" ({cl['scenario']}, policy {cl['policy']})." if cl else "."),
            f"<figure>{f}</figure>" if f else "<p class='empty'>No closed-loop run yet - they start after the PPO stage "
            "of MTD pipeline 5.</p>", fn=fig_mtd,
            caption=("MTD mechanism levels per second.", "Colour: level applied (0 = off, 1 = strongest). Mechanisms "
                     "refused in flight stay at 0.") if f else None)
    fl = fig_latency(st)
    lat = st.get("latency") or {}
    pg.cell("C2 latency and jitter", "Active probe from the GCS (cti/net_probe.py): MAVLink TIMESYNC at 1 Hz and a "
            "read-only COMMAND_LONG every 30 s on the wired and the Wi-Fi path; probe packets are excluded from the "
            "defender's features and the passive link metrics." + (f" Probe data from {lat.get('runs')} runs." if lat.get("runs") else ""),
            (f"<figure>{fl}</figure>" if fl else "<p class='empty'>No probe data yet - the probe runs with the probe "
             "check and the 40-flow collection, after MTD pipeline 5.</p>") + latency_table(st), fn=fig_latency,
            caption=("Round-trip time GCS -> flight controller -> GCS.", "Empirical cumulative distribution of TIMESYNC "
                     "round-trip times; a, wired path; b, Wi-Fi C2 path. Table: per path, probe and phase, p50/p95/p99 "
                     "(ms), RFC 3550 jitter of successive RTTs and the share of unanswered probes.") if fl else None)
    f = fig_network(st)
    pg.cell("Network cost of each mechanism", "Measured once per mechanism and level while the vehicle flies "
            "(step 05). Longest C2 heartbeat gap and service availability per MTD mechanism.",
            f"<figure>{f}</figure>" if f else
            "<p class='empty'>mtd_resource_costs.json not found.</p>", fn=fig_network,
            caption=("Resource cost per MTD mechanism (flight).", "a, longest gap between FC heartbeats at the GCS "
                     "(dashed: 1 s heartbeat period). b, share of legitimate service requests that failed. "
                     "Mean over repetitions.") if f else None)
    f = fig_gpu(st)
    pg.cell("GPU training", "40-flow identification models trained on the GPU (5 seeds per model, run-level folds).",
            gpu_kv(st) + f"<figure>{f}</figure>", fn=fig_gpu,
            caption=("Training progress.", "a, validation accuracy per epoch (last five fold x seed runs per model) "
                     "or, before per-epoch logs exist, test accuracy of every finished evaluation. b, GPU "
                     "utilisation and memory over the last hour."))
    f = fig_ident(st)
    idf = st.get("identification")
    pg.cell("Scenario identification vs the prefix bound", "Accuracy when k attack steps have been seen, against "
            "the best accuracy the technique sequence alone allows." + (f" Source: {idf['source']}." if idf else ""),
            f"<figure style='max-width:430px'>{f}</figure>" if f else "<p class='empty'>No evaluation finished yet.</p>",
            fn=fig_ident, caption=("Identification accuracy by steps seen.", "Mean ± s.d. over folds x seeds; dashed: "
                                   "prefix bound (1 / number of flows consistent with the steps seen).") if f else None)
    pg.cell("Effect analysis of the 5-repetition matrix", "tools/effect_analysis.py, re-run after every finished "
            "repetition (interim) and at the end (final): blocking probability with Wilson 95 % CI, repeatability, "
            "independence of combined mechanisms (noisy-OR, from closed-loop runs), effect vs intensity, effect vs "
            "resource cost. Figures are the IEEE ones at screen resolution; full size in figures_gallery.html.",
            effect_body(st), fn=effect_body)
    pg.cell("Console", "Last lines of the three most recently written logs (warnings removed; errors in red).",
            console(st), fn=None)
    return (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
            f"<title>TIFS testbed - live</title><noscript><meta http-equiv='refresh' content='{refresh}'></noscript>"            f"<style>{CSS}</style></head><body><header><div class='bar'><b>TIFS TESTBED · LIVE</b>"
            f"<span>updated {esc(st['t_kst'])} · refreshes every {refresh} s · "
            f"<a href='disk_report.html'>disk: {shutil.disk_usage('/').free / 1e9:,.0f} GB free</a></span></div></header><main>"
            f"{status}<h1>Attack flows, moving-target defence and scenario identification</h1>"
            f"<p class='standfirst'>Live view of the experiments running on the DVD testbed: collection progress, the "
            f"attack under way, MTD actions, link cost and GPU model training.</p>"
            f"<div class='meta'>Read-only: this page is rebuilt from log and result files; it sends nothing to the testbed.</div>"
            f"{''.join(pg.parts)}</main><script>const REFRESH={refresh};{JS}</script></body></html>")


def sync_effect_figures(dst: Path):
    """screen-resolution effect figures next to live.html (referenced as effect/<name>.png), copied when newer"""
    src = RES / "effect_analysis" / "screen"
    if not src.exists():
        return
    dst.mkdir(parents=True, exist_ok=True)
    for p in src.glob("*.png"):
        q = dst / p.name
        if not q.exists() or q.stat().st_mtime < p.stat().st_mtime:
            shutil.copyfile(p, dst / (p.name + ".tmp"))
            os.replace(dst / (p.name + ".tmp"), q)


def write_atomic(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--every", type=int, default=15)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--copy-to", default="/mnt/c/Users/user/Desktop/tifs_view")
    a = ap.parse_args()
    prev = None
    try:
        prev = json.loads((LIVE / "status.json").read_text())
    except Exception:  # noqa: BLE001
        pass
    while True:
        t = time.time()
        try:
            st = collect(prev)
            write_atomic(LIVE / "status.json", json.dumps(st, default=str))
            page = render(st, a.every)
            write_atomic(LIVE / "live.html", page)
            if a.copy_to:
                dst = Path(a.copy_to)
                dst.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(LIVE / "live.html", dst / "live.html.tmp")
                os.replace(dst / "live.html.tmp", dst / "live.html")
                sync_effect_figures(dst / "effect")
                try:
                    _overnight().copy_figures(dst / "overnight")
                except Exception:  # noqa: BLE001
                    pass
            sync_effect_figures(LIVE / "effect")
            prev = st
        except Exception as e:  # noqa: BLE001  never die: log and try again next round
            print(f"{datetime.now(KST):%H:%M:%S} update failed: {e!r}", flush=True)
        if a.once:
            break
        time.sleep(max(1.0, a.every - (time.time() - t)))


if __name__ == "__main__":
    main()
