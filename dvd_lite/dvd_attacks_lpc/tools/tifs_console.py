#!/usr/bin/env python3
"""
Console viewer for the DVD CTI / MTD experiments.  No server, no port, no extra container: it only reads
the files this project writes under ~/tifs (data, logs, results).

  python3 tools/tifs_console.py status                 collection / training progress at a glance
  python3 tools/tifs_console.py runs [--kind scenario|single]   list measured runs
  python3 tools/tifs_console.py show RUN               one run: steps (attacker log, ground truth) + timeline
  python3 tools/tifs_console.py show RUN --pred FILE   ... plus CTI classifier outputs per second
  python3 tools/tifs_console.py mtd RUN                MTD mechanisms applied during a closed-loop run
  python3 tools/tifs_console.py watch                  status every 10 s (Ctrl-C to stop)
  ~/tifs/.venv_gpu/bin/python tools/tifs_console.py live   full-screen dashboard (pipelines, attack, MTD, GPU,
                                                       logs) from status.json of tools/live_dashboard.py

Timeline letters: one character per second.
  . benign  R recon_scan  F mavlink_fingerprint  B cc_bruteforce  P param_extract  M mission_extract
  W waypoint_inject  O mode_inject  T flight_termination  L link_flood  S battery_spoof
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(os.path.expanduser("~user/tifs")) if os.geteuid() == 0 else Path.home() / "tifs"
DATA, LOGS, RES = ROOT / "data", ROOT / "logs", ROOT / "results"
SINGLE, SCEN, CLOSED = DATA / "cti_raw", DATA / "cti_campaigns", DATA / "mtd_closed_loop"
CODE = {"benign": ".", "recon_scan": "R", "mavlink_fingerprint": "F", "cc_bruteforce": "B", "param_extract": "P",
        "mission_extract": "M", "waypoint_inject": "W", "mode_inject": "O", "flight_termination": "T",
        "link_flood": "L", "battery_spoof": "S", "none": " ", "END": "E"}
BOLD, DIM, RED, GRN, YEL, RST = ("\033[1m", "\033[2m", "\033[31m", "\033[32m", "\033[33m", "\033[0m") \
    if sys.stdout.isatty() else ("",) * 6


def metas(d: Path):
    out = []
    for m in sorted(d.glob("*/meta.json")) if d.exists() else []:
        try:
            out.append(json.loads(m.read_text()))
        except Exception:
            pass
    return out


def tail(p: Path, n=1):
    try:
        return p.read_text().strip().splitlines()[-n:]
    except Exception:
        return ["(없음)"]


def procs(pat):
    r = subprocess.run(["pgrep", "-fc", pat], capture_output=True, text=True)
    return int(r.stdout.strip() or 0)


def cmd_status(_):
    s, c, cl = metas(SINGLE), metas(SCEN), metas(CLOSED)
    print(f"{BOLD}== 수집 현황 =={RST}")
    print(f" 단일 공격 run   : {len(s):3d}  (실패 rc!=0: {sum(1 for m in s if m.get('attack_rc') not in (0, None))})"
          f"  수집기 실행 중: {procs('collect_dvd_dataset.py')}")
    print(f" 시나리오 run    : {len(c):3d}  수집기 실행 중: {procs('collect_campaigns.py')}")
    by = {}
    for m in c:
        by[m.get("scenario", "?")] = by.get(m.get("scenario", "?"), 0) + 1
    for k, v in sorted(by.items()):
        print(f"    {k:28s} {v}")
    print(f" 폐루프 MTD run  : {len(cl):3d}")
    print(f"{BOLD}== 최근 로그 =={RST}")
    for name in ("cti_collect.log", "cti_campaigns.log", "cti_pipeline3.log", "reward_sweep.log", "closed_loop.log"):
        print(f" {name:22s} {tail(LOGS / name)[0][:110]}")
    print(f" 학습 프로세스 (rl_train_v12) 실행 중: {procs('rl_train_v12.py')}")
    print(f"{BOLD}== 결과 파일 =={RST}")
    for f in sorted(RES.glob("*.json")):
        print(f" {f.name:40s} {time.strftime('%m-%d %H:%M', time.localtime(f.stat().st_mtime))}")


def cmd_runs(a):
    rows = (metas(SCEN) if a.kind == "scenario" else []) + (metas(SINGLE) if a.kind == "single" else []) \
        + (metas(CLOSED) if a.kind == "closed" else [])
    print(f"{'run':52s} {'시나리오/공격':26s} {'맥락':7s} 단계")
    for m in rows:
        what = m.get("scenario") or m.get("attack")
        steps = ">".join(CODE.get(s["technique"], "?") for s in m.get("steps", [])) or CODE.get(m.get("attack"), "?")
        print(f"{m['run_id'][:52]:52s} {what[:26]:26s} {m.get('context', ''):7s} {steps}")


def find(run):
    for d in (SCEN, SINGLE, CLOSED):
        for m in d.glob(f"*{run}*/meta.json") if d.exists() else []:
            return m.parent, json.loads(m.read_text())
    sys.exit(f"run not found: {run}")


def lane(seq):
    return "".join(CODE.get(x, "?") for x in seq)


def cmd_show(a):
    d, m = find(a.run)
    t0 = m["t_capture_start"]
    print(f"{BOLD}{m['run_id']}{RST}  시나리오={m.get('scenario', m.get('attack'))}  맥락={m['context']}")
    if m.get("objective"):
        print(f" 최종 목표: {m['objective']}")
    print(f"\n{BOLD} 단계   시작   끝    기법                  공격자 기록                          실제 결과{RST}")
    for s in m.get("steps", []):
        log = s.get("attacker_log", {})
        short = {k: v for k, v in log.items() if k not in ("open_ports",)}
        if "open_ports" in log:
            short["open"] = log["open_ports"].get("10.13.0.3")
        gt = s.get("ground_truth", {})
        res = "" if not gt else (f"{GRN}기체 상태 변화{RST}" if gt.get("vehicle_changed") else f"{YEL}변화 없음{RST}")
        print(f"  {s['i']}  {s['t_start']-t0:6.1f} {s['t_end']-t0:6.1f}  {s['technique']:20s}  "
              f"{json.dumps(short, ensure_ascii=False)[:36]:36s} {res}")
    # timeline from windows if available
    import pandas as pd
    wfile = DATA / "cti_windows_all.csv"
    if not wfile.exists():
        print(f"\n{DIM}(창 단위 표: {wfile} 아직 없음 - build_windows 후 표시){RST}")
        return
    w = pd.read_csv(wfile)
    w = w[w["run_id"] == m["run_id"]].sort_values("w")
    if w.empty:
        print(f"\n{DIM}(이 run은 아직 창 표에 없음){RST}")
        return
    print(f"\n{BOLD} 타임라인 (1글자 = 1초){RST}")
    width = 100
    pred = None
    if a.pred and Path(a.pred).exists():
        p = pd.read_csv(a.pred)
        pred = p[p["run_id"] == m["run_id"]].set_index("w")
    for off in range(0, len(w), width):
        seg = w.iloc[off:off + width]
        print(f"  {DIM}{off:4d}s{RST}")
        print(f"   정답 기법      {lane(seg['label'])}")
        if pred is not None:
            pp = pred.reindex(seg["w"])
            pt = lane(pp["pred_tech"].fillna("none"))
            mark = "".join((GRN + c + RST) if c == t else (RED + c + RST) for c, t in zip(pt, lane(seg['label'])))
            print(f"   CTI 예측 기법  {mark}")
            print(f"   정답 다음 단계 {lane(seg.get('next_tech', pd.Series(['none'] * len(seg))))}")
            print(f"   CTI 다음 단계  {lane(pp['pred_next'].fillna('none'))}")
            ps = pp.get("p_scenario")
            if ps is not None:
                sc_ok = (pp["pred_scenario"] == pp["scenario"]).fillna(False)
                print("   시나리오 판정  " + "".join((GRN + "+" + RST) if o else (RED + "-" + RST) for o in sc_ok))
        pk = seg.get("br_pkts", pd.Series([0] * len(seg))).fillna(0).values
        mx = max(1, pk.max())
        print("   패킷량         " + "".join(" .:-=+*#%@"[min(9, int(9 * v / mx))] for v in pk))
    print(f"\n{DIM} 범례: " + " ".join(f"{v}={k}" for k, v in CODE.items() if v.strip()) + RST)


def cmd_mtd(a):
    d, m = find(a.run)
    ev = m.get("mtd_log") or []
    if not ev:
        print("(이 run에는 MTD 동작 기록이 없음)")
        return
    names = sorted({k for e in ev for k in e.get("applied", {})})
    print(f"{BOLD} t(s)  CTI 상위 판단                     " + " ".join(f"{n[:9]:>9s}" for n in names) + RST)
    for e in ev:
        row = " ".join(f"{e['applied'].get(n, 0):9.2f}" for n in names)
        print(f" {e['t_rel']:5.0f}  {str(e.get('cti_top', ''))[:32]:32s} {row}")


def cmd_live(a):
    """full-screen dashboard (rich) from ~/tifs/results/live/status.json, written by tools/live_dashboard.py"""
    try:
        from rich import box
        from rich.console import Group
        from rich.layout import Layout
        from rich.live import Live
        from rich.panel import Panel
        from rich.progress_bar import ProgressBar
        from rich.table import Table
        from rich.text import Text
    except ImportError:
        sys.exit("rich is not installed: use ~/tifs/.venv_gpu/bin/python, or `watch` for the plain view")
    from datetime import datetime, timedelta, timezone
    kst = timezone(timedelta(hours=9))
    f = RES / "live" / "status.json"

    def hhmm(ts):
        return datetime.fromtimestamp(ts, kst).strftime("%H:%M") if ts else ""

    def view():
        try:
            st = json.loads(f.read_text())
        except Exception:
            return Panel(f"{f} not found - start tools/live_dashboard.py", title="TIFS testbed")
        stg = Table(box=box.SIMPLE_HEAD, expand=True, pad_edge=False)
        for c, kw in (("stage", {"ratio": 5}), ("state", {}), ("done", {"justify": "right"}), ("", {"ratio": 3}),
                      ("ETA", {"justify": "right"})):
            stg.add_column(c, **kw)
        colour = {"running": "cyan", "done": "green", "waiting": "yellow", "stopped": "red"}
        for p in st["pipelines"]:
            stg.add_row(Text(p["title"], style="bold"), "", "", "", "")
            for s in p["stages"]:
                stg.add_row("  " + s["name"], Text(s["state"], style=colour.get(s["state"], "")),
                            f"{s['done']}/{s['total']}", ProgressBar(total=max(1, s["total"]), completed=s["done"]),
                            hhmm(s.get("eta")))
        r = st.get("current_run") or {}
        att = Table(box=None, expand=True, show_header=False)
        if r.get("path"):
            done = {s["i"]: s for s in r.get("steps") or []}
            for i, t in enumerate(r["path"]):
                s = done.get(i)
                mark = (Text("achieved", "green") if s.get("achieved") else Text("not achieved", "red")) if s else \
                    (Text("running", "cyan") if r.get("current_i") == i else Text("pending", "dim"))
                att.add_row(f"{i + 1}. {t}", mark, (s or {}).get("status") or "")
            head = f"{r.get('flow') or r.get('scenario')}  ({r.get('context')})  {r['run_id'][:34]}"
        else:
            head = "no run under way"
        cl = st.get("last_closed_loop") or {}
        mtd = Table(box=None, expand=True, show_header=False)
        if cl.get("log"):
            last = cl["log"][-1]["applied"]
            for m, v in last.items():
                lv = float(v) if isinstance(v, (int, float)) else 1.0
                mtd.add_row(m, ProgressBar(total=1.0, completed=lv), f"{lv:.2f}")
        g = st.get("gpu") or {}
        ev = (st.get("training") or {}).get("evals") or []
        gp = Table(box=None, expand=True, show_header=False)
        if g.get("name"):
            gp.add_row(g["name"], f"{g['util']:.0f} %", f"{g['mem_used'] / 1024:.1f}/{g['mem_total'] / 1024:.0f} GB",
                       f"{g['temp']:.0f} C")
        for e in ev[-6:]:
            gp.add_row(f"{e['proto']} fold {e['fold']}  {e['model']} s{e['seed']}", f"acc {e['acc']:.3f}",
                       f"final {e['final']:.2f}", f"ECE {e['ece_raw']:.2f}->{e['ece_cal']:.2f}")
        lg = Text()
        for x in st.get("logs") or []:
            lg.append(f"-- {x['file']}\n", style="bold")
            for ln in x["lines"][-6:]:
                bad = any(k in ln.lower() for k in ("error", "traceback", "fail", "exception"))
                lg.append(ln[:160] + "\n", style="red" if bad else "")
        lay = Layout()
        lay.split_column(Layout(Panel(stg, title=f"TIFS testbed  -  {st['t_kst']}", border_style="blue"), ratio=7),
                         Layout(name="mid", ratio=4), Layout(Panel(lg, title="recent log lines"), ratio=4))
        lay["mid"].split_row(Layout(Panel(Group(Text(head, style="bold"), att), title="attack under way")),
                             Layout(Panel(mtd if cl.get("log") else Text("no closed-loop run yet", "dim"),
                                          title=f"MTD levels (last run {cl.get('scenario') or ''})")),
                             Layout(Panel(gp, title="GPU training")))
        return lay

    with Live(view(), refresh_per_second=1, screen=True) as live:
        while True:
            time.sleep(a.every)
            live.update(view())


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    r = sub.add_parser("runs"); r.add_argument("--kind", default="scenario", choices=["scenario", "single", "closed"])
    s = sub.add_parser("show"); s.add_argument("run"); s.add_argument("--pred", default=str(RES / "cti_scenario_eval" / "P3_predictions.csv"))
    m = sub.add_parser("mtd"); m.add_argument("run")
    sub.add_parser("watch")
    lv = sub.add_parser("live"); lv.add_argument("--every", type=float, default=5)
    a = ap.parse_args()
    if a.cmd == "live":
        return cmd_live(a)
    if a.cmd == "watch":
        while True:
            os.system("clear")
            cmd_status(a)
            time.sleep(10)
    {"status": cmd_status, "runs": cmd_runs, "show": cmd_show, "mtd": cmd_mtd}[a.cmd](a)


if __name__ == "__main__":
    main()
