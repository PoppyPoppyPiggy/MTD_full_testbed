#!/usr/bin/env python3
"""
"Now running" block at the top of live.html (tools/live_dashboard.py re-reads this file every cycle, so edits here
show without restarting the dashboard loop).

What it shows, read-only (process table + result files, nothing is sent to the testbed):
  * red banner when the newest data file of the running jobs is older than STALE_S (2 min)
  * one large card per running job: name, progress n/N, ETA (linear in the elapsed rate), last data write
      - PPO budget sweep v3c (scratchpad q448.sh, mtd/multi_mtd_ppo.py --out .../budget_sweep_v3c/...):
        hist_*.csv files, wave 1 = 12 cells x 10 seeds, wave 2 = 8 cells x 10 seeds
      - key flight closed loop (scratchpad q450.sh, mtd/closed_loop.py): run folders *_r14[1-3], *_r15[1-3] of 60
      - any other mtd/multi_mtd_ppo.py: hist files in its --out folder of seeds x budgets
  * one IEEE-style chart per running job (matplotlib -> inline SVG; figure text English, caption below)
  * recent events from ~/tifs/logs/queue_night.log, newest first (Korean labels)

    python tools/live_now.py --out /tmp/now.html     (stand-alone preview)
"""
from __future__ import annotations

import html
import io
import json
import math
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.plotting import style as S  # noqa: E402

if not S.SCREEN:
    S.use(screen=True)
import matplotlib.pyplot as plt  # noqa: E402

TIFS = Path("/home/user/tifs")
RES, LOGS = TIFS / "results", TIFS / "logs"
V3C = RES / "budget_sweep_v3c"
CL_DIR = TIFS / "data" / "mtd_closed_loop"
QLOG = LOGS / "queue_night.log"
KST = timezone(timedelta(hours=9))
STALE_S = 120
SEEDS = 10
WAVE1 = [f"{a}/price{p}/b{b}" for b in ("0.25", "0.5", "0.75", "1.0")
         for a, p in (("member", "0.05"), ("outsider", "0.05"), ("member", "0"))]
WAVE2 = [f"{a}/price{p}/b{b}" for b in ("0.25", "0.5", "0.75", "1.0")
         for a, p in (("member", "0.1"), ("member_obs5", "0.05"))]
CL_POLICIES = [("none", "none", "No MTD"), ("ppo", "ppo", "PPO (v3c, b = 0.5)"), ("static_all", "static", "Static"),
               ("threshold", "threshold", "Threshold"), ("threshold", "allmax", "Threshold, all max")]
LAMBDA_NAME = {"lambda_cc_cpu_s": "C&C CPU", "lambda_c2_bytes_s": "C2 bytes", "lambda_legit_unavail": "Legit. loss",
               "lambda_fc_param_writes_per_min": "FC param writes"}
E = html.escape


# ============================================================================================ processes
def procs():
    """[(pid, cmdline, start_epoch)] of all processes except this one"""
    out = []
    try:
        boot = float(next(ln for ln in Path("/proc/stat").read_text().splitlines() if ln.startswith("btime")).split()[1])
    except Exception:  # noqa: BLE001
        boot = 0.0
    hz = os.sysconf("SC_CLK_TCK")
    for p in Path("/proc").iterdir():
        if not p.name.isdigit() or int(p.name) == os.getpid():
            continue
        try:
            cmd = (p / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
            ticks = int((p / "stat").read_text().rsplit(")", 1)[1].split()[19])
        except Exception:  # noqa: BLE001
            continue
        if cmd and "live_dashboard" not in cmd and "live_now" not in cmd:
            out.append((int(p.name), cmd, boot + ticks / hz))
    return out


def arg(cmd, name):
    m = re.search(rf"{name}[ =](\S+)", cmd)
    return m.group(1) if m else None


def kst(ts, fmt="%H:%M"):
    return datetime.fromtimestamp(ts, KST).strftime(fmt) if ts else "-"


def dur(s):
    if s is None:
        return "-"
    s = max(0, int(s))
    h, m = divmod(s // 60, 60)
    return f"{h}시간 {m:02d}분" if h else (f"{m}분" if m else f"{s}초")


def mtime(p):
    try:
        return p.stat().st_mtime
    except Exception:  # noqa: BLE001
        return 0.0


def newest_file(d: Path, depth=1):
    """newest regular file directly in d (depth 1) - cheap enough for a run folder"""
    best = (0.0, None)
    try:
        for p in d.iterdir():
            if p.is_file():
                t = mtime(p)
                if t > best[0]:
                    best = (t, p)
    except Exception:  # noqa: BLE001
        pass
    return best


# ============================================================================================ jobs
def job_sweep_v3c(ps):
    ppo = [(pid, c, t) for pid, c, t in ps if "multi_mtd_ppo.py" in c and str(V3C) in c]
    queue = [(pid, c, t) for pid, c, t in ps if "scratchpad/q448.sh" in c]
    if not ppo and not queue:
        return None
    cells = {}
    for cell in WAVE1 + WAVE2:
        d = V3C / cell
        cells[cell] = sorted(d.glob("hist_*.csv"), key=mtime) if d.exists() else []
    n1 = sum(min(SEEDS, len(cells[c])) for c in WAVE1)
    n2 = sum(min(SEEDS, len(cells[c])) for c in WAVE2)
    running_cells = sorted({os.path.relpath(arg(c, "--out"), V3C) for _, c, _ in ppo if arg(c, "--out")})
    wave = 2 if any(c in WAVE2 for c in running_cells) or n1 >= len(WAVE1) * SEEDS else 1
    # seed duration: median gap between consecutive hist files of one cell (all cells, both waves)
    gaps = [b - a for fs in cells.values() for a, b in zip(map(mtime, fs), map(mtime, fs[1:])) if 0 < b - a < 7200]
    seed_s = float(np.median(gaps)) if gaps else None
    starts = {os.path.relpath(arg(c, "--out"), V3C): t for _, c, t in ppo if arg(c, "--out")}
    eta = None
    if seed_s:
        ends = []
        for cell in running_cells:
            fs = cells.get(cell, [])
            last = mtime(fs[-1]) if fs else starts.get(cell, time.time())
            left = SEEDS - len(fs)
            ends.append(last + left * seed_s if left > 0 else time.time())
        eta = max(ends) if ends else None
        if wave == 1:   # wave 2 follows: same seed time, 10 seeds per cell in parallel
            eta = (eta or time.time()) + SEEDS * seed_s
    allh = [f for fs in cells.values() for f in fs]
    last = max(map(mtime, allh)) if allh else None
    t_start = min((t for _, _, t in queue), default=None) or min(starts.values(), default=None)
    total_w = (len(WAVE1) if wave == 1 else len(WAVE2)) * SEEDS
    done_w = n1 if wave == 1 else n2
    # data freshness: hist files are written once per seed (about seed_s apart), plus the per-cell logs
    logs_t = max((mtime(p) for p in LOGS.glob("bsv3c_*.log")), default=0.0)
    return {"id": "v3c", "title": "PPO 예산 스윕 v3c (시뮬레이터)",
            "what": f"wave {wave} / 2 실행 중 · 셀 {len(running_cells)}개 병렬 · 셀마다 seed {SEEDS}개 순차 학습 "
                    f"(seed 1개 ≈ {dur(seed_s)})",
            "done": done_w, "total": total_w, "sub": f"전체 {n1 + n2} / {(len(WAVE1) + len(WAVE2)) * SEEDS} "
                                                    f"(wave 1: {n1}/{len(WAVE1) * SEEDS}, wave 2: {n2}/{len(WAVE2) * SEEDS})",
            "eta": eta, "eta_note": "전체 종료 예상 (wave 2 포함)" if wave == 1 else "wave 2 종료 예상",
            "start": t_start, "last": last, "fresh": max(last or 0, logs_t), "n_proc": len(ppo),
            "expect_gap": seed_s, "cells": cells, "running_cells": running_cells, "wave": wave}


def cl_runs():
    if not CL_DIR.exists():
        return []
    return sorted([d for d in CL_DIR.iterdir() if d.is_dir() and re.search(r"_r1[45][1-3]$", d.name)],
                  key=lambda d: d.name)


def job_closed_loop(ps):
    cl = [(pid, c, t) for pid, c, t in ps if "mtd/closed_loop.py" in c]
    queue = [(pid, c, t) for pid, c, t in ps if "scratchpad/q450.sh" in c]
    if not cl and not queue:
        return None
    runs = cl_runs()
    finished = [d for d in runs if (d / "meta.json").exists()]
    t0 = None
    for ln in reversed(read_lines(QLOG, 400)):
        if "q450 key closed loop" in ln and "start" in ln:
            t0 = parse_ts(ln)
            break
    t0 = t0 or min((t for _, _, t in queue), default=None)
    n = len(finished)
    eta = t0 + (time.time() - t0) / n * 60 if t0 and n else None
    now = ""
    fresh = 0.0
    if cl:
        c = cl[0][1]
        now = (f"지금: {arg(c, '--scenario') or '?'} · 정책 {arg(c, '--policy') or '?'} · rep {arg(c, '--rep') or '?'} "
               f"({dur(time.time() - cl[0][2])} 경과)")
    if runs:
        fresh = max(newest_file(runs[-1])[0], mtime(runs[-1]))
    waiting = not cl and n == 0
    return {"id": "cl", "title": "비행 폐루프 핵심 비교 (v3c 정책)",
            "what": ("v3c b = 0.5 보고서 대기 중" if waiting else
                     "시나리오 4개 × 정책 5개 × 반복 3회, Wi-Fi member 공격자 (full scan)") + (f" · {now}" if now else ""),
            "done": n, "total": 60, "sub": f"폴더 {len(runs)}개 (실행 중 포함), meta.json 있는 완료 run {n}개",
            "eta": eta, "eta_note": "종료 예상", "start": t0, "last": max((mtime(d / "meta.json") for d in finished), default=None),
            "fresh": fresh, "n_proc": len(cl), "runs": finished, "expect_gap": None}


def job_other_ppo(ps):
    other = [(pid, c, t) for pid, c, t in ps if "multi_mtd_ppo.py" in c and str(V3C) not in c and "python" in c]
    if not other:
        return None
    done = total = 0
    outs = []
    fresh = 0.0
    for _, c, _ in other:
        o = arg(c, "--out")
        if not o:
            continue
        outs.append(o)
        seeds = int(arg(c, "--seeds") or 1)
        nb = len((arg(c, "--budgets") or "x").split(","))
        fs = list(Path(o).glob("hist_*.csv"))
        done += min(len(fs), seeds * nb)
        total += seeds * nb
        fresh = max([fresh] + [mtime(f) for f in fs])
    t0 = min(t for _, _, t in other)
    eta = t0 + (time.time() - t0) / done * total if done and total > done else None
    return {"id": "ppo", "title": "기타 PPO 학습 (multi_mtd_ppo.py)", "what": f"프로세스 {len(other)}개 · " +
            ", ".join(E(os.path.relpath(o, RES)) if o.startswith(str(RES)) else E(o) for o in outs[:4]),
            "done": done, "total": max(total, 1), "sub": "hist 파일 수 / (seed × 예산)", "eta": eta,
            "eta_note": "종료 예상", "start": t0, "last": fresh or None, "fresh": fresh, "n_proc": len(other),
            "expect_gap": None}


# ============================================================================================ log
def read_lines(p, n):
    try:
        return Path(p).read_text(errors="replace").splitlines()[-n:]
    except Exception:  # noqa: BLE001
        return []


def parse_ts(ln):
    m = re.match(r"\w{3} (\w{3} +\d+ \d\d:\d\d:\d\d) KST (\d{4})", ln)
    if not m:
        return None
    try:
        return datetime.strptime(f"{m.group(1)} {m.group(2)}", "%b %d %H:%M:%S %Y").replace(tzinfo=KST).timestamp()
    except ValueError:
        return None


def events(n=20):
    rows = []
    for ln in reversed(read_lines(QLOG, n)):
        t = parse_ts(ln)
        body = re.sub(r"^\w{3} \w{3} +\d+ \d\d:\d\d:\d\d KST \d{4} ", "", ln).strip()
        if not body:
            continue
        job = body.split()[0]
        low = body.lower()
        rc = re.search(r"rc=(-?\d+)", body)
        if rc and rc.group(1) != "0":
            kind, cls = "오류", "bad"
        elif re.search(r"stopped|paused|abort|중단", low):
            kind, cls = "중단", "warn"
        elif rc or re.search(r"\bdone\b|finished", low):
            kind, cls = "완료", "ok"
        elif re.search(r"\bstart\b", low):
            kind, cls = "시작", "run"
        else:
            kind, cls = "기록", ""
        rows.append((t, job, kind, cls, body[len(job):].strip()))
    return rows


# ============================================================================================ figures
def svg(fig):
    buf = io.StringIO()
    fig.savefig(buf, format="svg")
    plt.close(fig)
    s = buf.getvalue()
    s = s[s.find("<svg"):]
    return re.sub(r'<svg([^>]*?) width="[^"]+" height="[^"]+"', r'<svg\1 style="width:100%;height:auto"', s, count=1)


def runmean(x, w=25):
    """trailing running mean over w iterations (shorter at the start)"""
    x = np.asarray(x, float)
    c = np.concatenate([[0.0], np.cumsum(x)])
    i = np.arange(1, len(x) + 1)
    lo = np.maximum(i - w, 0)
    return (c[i] - c[lo]) / (i - lo)


def read_hist(p):
    import csv
    with open(p) as f:
        r = list(csv.DictReader(f))
    return {k: np.array([float(x[k] or "nan") for x in r]) for k in (r[0].keys() if r else [])}


def cell_label(cell, seed):
    a, p, b = cell.split("/")
    a = {"member": "member", "outsider": "outsider", "member_obs5": "member, obs. 5 s"}.get(a, a)
    return f"{a}, price {p[5:]}, b = {b[1:]} (seed {seed})"


def fig_sweep(job):
    """training curves of the newest hist file of each running cell (fallback: newest cells overall)"""
    cells = job["cells"]
    pick = [c for c in job["running_cells"] if cells.get(c)] or \
        sorted([c for c in cells if cells[c]], key=lambda c: mtime(cells[c][-1]), reverse=True)[:6]
    pick = pick[:8]
    if not pick:
        return None, ""
    fig, axs = S.figure("double", 0.56, 2, 2)
    lam_keys = None
    lam_sum = {}
    for i, cell in enumerate(pick):
        f = cells[cell][-1]
        h = read_hist(f)
        it = h.get("it", np.arange(len(h.get("breach", []))))
        kw = {"color": S.OKABE_ITO[i % 7], "linestyle": S.DASHES[i % 7], "lw": 1.0}
        seed = re.search(r"_s(\d+)\.csv$", f.name).group(1)
        axs[0, 0].plot(it, runmean(h["breach"]), label=cell_label(cell, seed), **kw)
        if "use_legit_unavail" in h:
            axs[0, 1].plot(it, runmean(h["use_legit_unavail"]), **kw)
        if "use_cc_cpu_s" in h:
            axs[1, 0].plot(it, runmean(h["use_cc_cpu_s"]), **kw)
        lam_keys = [k for k in h if k.startswith("lambda_")]
        for k in lam_keys:
            lam_sum.setdefault(k, []).append(h[k])
    for j, k in enumerate(lam_keys or []):
        L = min(len(v) for v in lam_sum[k])
        m = np.mean([v[:L] for v in lam_sum[k]], axis=0)
        axs[1, 1].plot(np.arange(L), m, color=S.OKABE_ITO[j % 7], linestyle=S.DASHES[j % 7], lw=1.1,
                       label=LAMBDA_NAME.get(k, k.replace("lambda_", "").replace("_", " ")))
    S.label(axs[0, 0], "PPO iteration", "Breach rate")
    S.label(axs[0, 1], "PPO iteration", "Legit. service loss")
    S.label(axs[1, 0], "PPO iteration", "C&C CPU use (s)")
    S.label(axs[1, 1], "PPO iteration", "Lagrange multiplier")
    axs[0, 0].set_ylim(-0.02, 1.02)
    top = max([ln.get_ydata().max() for ln in axs[1, 1].get_lines()] + [0.01])
    axs[1, 1].set_ylim(-0.02 * top, 1.45 * top)
    axs[1, 1].legend(loc="upper center", ncol=2, fontsize=7.5)
    for ax, l in zip(axs.flat, "abcd"):
        S.panel(ax, l)
    h, lab = axs[0, 0].get_legend_handles_labels()
    fig.legend(h, lab, loc="outside lower center", ncol=2 if len(lab) > 3 else len(lab), fontsize=8)
    names = ", ".join(f"{c} / {cells[c][-1].name}" for c in pick)
    return svg(fig), names


def wilson(k, n, z=1.96):
    if n == 0:
        return (math.nan, math.nan, math.nan)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return p, max(0.0, c - h), min(1.0, c + h)


def cl_counts(runs):
    """{(policy-arm tag): {scenario: [reached, valid runs]}}"""
    out = {}
    for d in runs:
        mm = re.match(r"\d{8}T\d{6}_(SC\d_\w+?)_(flight|ground)_(\w+?)_wifi_r(\d+)$", d.name)
        if not mm:
            continue
        try:
            m = json.loads((d / "meta.json").read_text())
        except Exception:  # noqa: BLE001
            continue
        if m.get("valid_run") is False or (d / "ABORTED.txt").exists():
            continue
        pol, rep = mm.group(3), int(mm.group(4))
        tag = "allmax" if rep >= 151 else {"static_all": "static"}.get(pol, pol)
        c = out.setdefault(tag, {}).setdefault(mm.group(1), [0, 0])
        c[0] += int(bool(m.get("objective_reached")))
        c[1] += 1
    return out


def fig_cl(job):
    cnt = cl_counts(job["runs"])
    if not cnt:
        return None, cnt
    fig, ax = S.figure("single", 0.5)
    ys, labels = [], []
    for i, (_, tag, name) in enumerate(CL_POLICIES):
        k = sum(v[0] for v in cnt.get(tag, {}).values())
        n = sum(v[1] for v in cnt.get(tag, {}).values())
        labels.append(f"{name} ({k}/{n})")
        ys.append(i)
        if n:
            p, lo, hi = wilson(k, n)
            ax.errorbar([p], [i], xerr=[[p - lo], [hi - p]], fmt="o", color=S.OKABE_ITO[i % 7], ms=5,
                        capsize=3, lw=1.2, markerfacecolor=S.OKABE_ITO[i % 7])
    ax.set_yticks(ys, labels)
    ax.invert_yaxis()
    ax.set_xlim(-0.02, 1.02)
    ax.set_ylim(len(ys) - 0.4, -0.6)
    ax.tick_params(axis="y", which="both", right=False)
    S.label(ax, "Share of runs with the attack objective reached", "")
    return svg(fig), cnt


# ============================================================================================ html
CSS = """
.now{margin:18px 0 8px}
.now .stale{background:#B3261E;color:#fff;font:700 18px/1.4 Arial,sans-serif;padding:12px 16px;border-radius:6px;margin:0 0 14px}
.now .stale small{display:block;font-weight:400;font-size:14px;opacity:.95}
.now .head{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:8px;margin:0 0 10px}
.now .head h1{font:700 30px/1.2 Arial,'Malgun Gothic',sans-serif;margin:0}
.now .head .t{font-size:15px;color:#333}
.now .card{border:2px solid #0072B2;border-radius:8px;padding:14px 18px;margin:0 0 14px;background:#f5f9fd}
.now .card.idle{border-color:#bbb;background:#fafafa}
.now .card h2{font:700 24px/1.25 Arial,'Malgun Gothic',sans-serif;margin:0 0 4px;color:#111}
.now .card .what{font-size:15px;color:#333;margin:0 0 10px}
.now .big{display:flex;gap:28px;flex-wrap:wrap;align-items:flex-end;margin:0 0 8px}
.now .big div{font-size:13px;color:#444}.now .big b{display:block;font:700 30px/1.1 Arial,sans-serif;color:#0b3d66}
.now .pbar{height:16px;background:#dfe7ef;border-radius:8px;overflow:hidden;margin:6px 0 4px;padding:0}
.now .pbar i{display:block;height:100%;background:#0072B2}
.now .sub{font-size:13px;color:#555;margin:2px 0 8px}
.now .pill{display:inline-block;font:700 13px Arial,sans-serif;padding:2px 10px;border-radius:10px;background:#0072B2;color:#fff;
 vertical-align:middle;margin-left:8px}
.now figure{margin:10px 0 2px;background:#fff;border:1px solid #e3e3e3;padding:8px}
.now figcaption{font-size:13.5px;color:#222;line-height:1.5;margin-top:4px}
.now table.ev{border-collapse:collapse;width:100%;font-size:14px;background:#fff}
.now table.ev td,.now table.ev th{padding:5px 8px;border-bottom:1px solid #e3e3e3;text-align:left;vertical-align:top}
.now table.ev th{font-size:13px;color:#444;background:#f3f4f6}
.now .k{display:inline-block;min-width:44px;text-align:center;font:700 12.5px Arial,sans-serif;padding:1px 6px;border-radius:9px;
 border:1px solid #999;color:#555}
.now .k.ok{color:#00704A;border-color:#00704A}.now .k.bad{color:#fff;background:#B3261E;border-color:#B3261E}
.now .k.warn{color:#8a5a00;border-color:#8a5a00}.now .k.run{color:#0072B2;border-color:#0072B2}
.now table.cl{border-collapse:collapse;font-size:14px;margin:8px 0;background:#fff;width:auto}
.now table.cl td,.now table.cl th{border:1px solid #d0d7de;padding:4px 8px;text-align:center}.now table.cl th{background:#f3f4f6}
.now h3{font:700 20px/1.3 Arial,'Malgun Gothic',sans-serif;margin:18px 0 6px}
"""


def card(job, body="", fig_no=None):
    frac = min(1.0, job["done"] / max(1, job["total"]))
    eta = job.get("eta")
    eta_s = (f"{kst(eta)} KST" + (f" (약 {dur(eta - time.time())} 후)" if eta > time.time() else "")) if eta else "계산 중"
    last = job.get("last")
    last_s = f"{kst(last, '%H:%M:%S')} ({dur(time.time() - last)} 전)" if last else "-"
    return (f"<div class='card'><h2>{E(job['title'])}<span class='pill'>실행 중</span></h2>"
            f"<p class='what'>{E(job['what'])}</p>"
            f"<div class='big'><div><b>{job['done']} / {job['total']}</b>진행 ({100 * frac:.0f} %)</div>"
            f"<div><b>{E(eta_s.split(' (')[0])}</b>{E(job['eta_note'])}"
            f"{E(' · ' + eta_s.split(' (')[1][:-1]) if ' (' in eta_s else ''}</div>"
            f"<div><b>{E(dur(time.time() - job['start']) if job.get('start') else '-')}</b>경과 (시작 {kst(job.get('start'))})</div>"
            f"<div><b>{E(last_s.split(' (')[0])}</b>마지막 결과 파일{E(' · ' + last_s.split(' (')[1][:-1]) if ' (' in last_s else ''}</div></div>"
            f"<div class='pbar'><i style='width:{100 * frac:.1f}%'></i></div>"
            f"<p class='sub'>{E(job['sub'])} · ETA는 지금까지의 평균 속도로 선형 외삽</p>{body}</div>")


def section():
    """the whole block; never raises (a failure shows as a one-line note)"""
    t_now = time.time()
    ps = procs()
    jobs, errs = [], []
    for f in (job_sweep_v3c, job_closed_loop, job_other_ppo):
        try:
            j = f(ps)
            if j:
                jobs.append(j)
        except Exception as e:  # noqa: BLE001
            errs.append(f"{f.__name__}: {e!r}")
    out = ""
    # ---- stale banner
    fresh = max([j.get("fresh") or 0 for j in jobs] + [0])
    if jobs and t_now - fresh > STALE_S:
        out += (f"<div class='stale'>⚠ 데이터가 {dur(t_now - fresh)} 동안 갱신되지 않았습니다 (기준 2분)"
                f"<small>실행 중인 작업의 가장 최근 결과 파일: {kst(fresh, '%H:%M:%S') if fresh else '없음'} KST. "
                f"작업이 멈췄거나 결과를 아직 쓰지 않은 구간일 수 있습니다"
                f"{' (스윕은 seed 1개가 끝날 때만 파일을 씁니다)' if any(j['id'] == 'v3c' for j in jobs) else ''}.</small></div>")
    out += (f"<div class='head'><h1>지금 실행 중: {len(jobs)}개 작업</h1>"
            f"<span class='t'>페이지 생성 {kst(t_now, '%m-%d %H:%M:%S')} KST · 15초마다 새로고침</span></div>")
    if not jobs:
        out += ("<div class='card idle'><h2>실행 중인 실험 없음</h2><p class='what'>q448 (스윕 v3c), q450 (폐루프), "
                "multi_mtd_ppo.py, closed_loop.py 프로세스가 없습니다.</p></div>")
    nfig = 0
    for j in jobs:
        body = ""
        try:
            if j["id"] == "v3c":
                f, names = fig_sweep(j)
                if f:
                    nfig += 1
                    body = (f"<figure>{f}<figcaption><b>Fig. L{nfig}.</b> 스윕 v3c 학습 곡선 — 실행 중인 셀마다 가장 최근에 "
                            f"끝난 seed의 hist 파일. (a) breach 비율, (b) 정상 서비스 손실, (c) C&amp;C CPU 사용량 "
                            f"(a-c: 25 iteration 이동 평균), (d) 제약별 Lagrange 승수 (선택한 셀의 평균).</figcaption>"
                            f"<details><summary style='font-size:12px;color:#555;cursor:pointer'>사용한 파일</summary>"
                            f"<p class='sub'>{E(names)}</p></details></figure>")
            elif j["id"] == "cl":
                f, cnt = fig_cl(j)
                if f:
                    nfig += 1
                    scs = sorted({s for v in cnt.values() for s in v})
                    rows = "".join(
                        "<tr><th>" + E(name) + "</th>" + "".join(
                            f"<td>{cnt.get(tag, {}).get(s, [0, 0])[0]}/{cnt.get(tag, {}).get(s, [0, 0])[1]}</td>"
                            for s in scs) + "</tr>" for _, tag, name in CL_POLICIES)
                    tbl = ("<table class='cl'><tr><th>정책 \\ 시나리오</th>" + "".join(f"<th>{E(s)}</th>" for s in scs)
                           + f"</tr>{rows}</table>")
                    body = (f"<figure style='max-width:560px'>{f}<figcaption><b>Fig. L{nfig}.</b> 지금까지 끝난 폐루프 run에서 "
                            f"정책별 공격 목표 달성 비율 (달성/유효 run)과 Wilson 95 % 신뢰구간. 중단 표시(ABORTED) "
                            f"또는 valid_run = false인 run은 제외. 낮을수록 방어가 잘 된 것.</figcaption></figure>"
                            f"<p class='sub'>시나리오별 달성/유효 run</p>{tbl}")
        except Exception as e:  # noqa: BLE001
            body = f"<p class='sub'>그림 생성 실패: {E(repr(e))}</p>"
        out += card(j, body)
    # ---- events
    ev = events(20)
    if ev:
        rows = "".join(f"<tr><td style='white-space:nowrap'>{kst(t, '%m-%d %H:%M:%S') if t else '-'}</td>"
                       f"<td><span class='k {c}'>{E(k)}</span></td><td>{E(job)}</td><td>{E(b)}</td></tr>"
                       for t, job, k, c, b in ev)
        out += ("<h3>최근 이벤트 (최신순)</h3><p class='sub'>~/tifs/logs/queue_night.log 마지막 20줄</p>"
                f"<table class='ev'><tr><th>시각 (KST)</th><th>구분</th><th>작업</th><th>내용</th></tr>{rows}</table>")
    if errs:
        out += f"<p class='sub'>상태 수집 오류: {E('; '.join(errs))}</p>"
    return f"<style>{CSS}</style><div class='now'>{out}</div>"


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args()
    page = (f"<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><meta http-equiv='refresh' content='15'>"
            f"<title>now</title></head><body style='max-width:1040px;margin:auto;font:15px Arial,sans-serif'>"
            f"{section()}</body></html>")
    if a.out:
        Path(a.out).write_text(page)
    else:
        print(page)
