#!/usr/bin/env python3
"""HTML fragment with the latest (overnight 2026-12-16 -> 17) results, shared by live.html (tools/live_dashboard.py),
figures_gallery.html (tools/make_figures.py) and tifs_analysis.html (notebook): a status line (last update KST,
work in progress) and sections - CTI retrained on the pooled wired + Wi-Fi data, Wi-Fi attacker path, budget sweep
(simulator) and flight closed loop (rep 97-100, exploratory), timing-race model, member-synchronised port-hop cost,
corrected sweep v3 progress / results, and the OVERNIGHT_LOG decisions.  Read-only: reads result files only.

usage: overnight_view.py [--out FILE.html]   (stand-alone page with images embedded)"""
import argparse
import base64
import csv
import html
import json
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RES = Path("/home/user/tifs/results")
LOGS = Path("/home/user/tifs/logs")
LOG_MD = ROOT / "docs" / "OVERNIGHT_LOG.md"
FIGS = [  # (png, title, caption)
    (RES / "mtd_timing/report/fig_timing_model.png", "Timing-race model of the moving mechanisms",
     "(a) agreement with the 27-trial timing race vs the attacker's sight time a; dotted: fitted a (address 0.11, "
     "port 1.0). (b) closed-loop calibration on v3 runs, phase-averaged prediction vs observed share of failed steps. "
     "(c) per attack step with the actual move times known: 161/171 agree."),
    (RES / "budget_sweep_fc/report/fig_budget_breach_R.png", "Budget sweep (simulator, old model) - breach and R",
     "Held-out breach and resilience R per budget for PPO (pre-registered median-validation seed) and the best "
     "budget-feasible static / threshold vector. Superseded by sweep v3 (timing model)."),
    (RES / "budget_sweep_fc/report/fig_budget_resource_outcome.png", "Budget sweep - resource use vs outcome",
     "Resource use (legitimate-service loss, CC CPU) against outcome per policy and budget; flight closed-loop runs "
     "overlaid (rep 97-100, n = 1 per cell, exploratory)."),
]
E = html.escape
CSS = """.ov table{border-collapse:collapse;font:12px/1.4 system-ui,Arial,sans-serif;margin:6px 0 14px;background:#fff}
.ov td,.ov th{border:1px solid #d0d7de;padding:3px 6px;text-align:right}.ov th{background:#f3f4f6}.ov td.l,.ov th.l{text-align:left}
.ov .tag{display:inline-block;font:11px Arial,sans-serif;padding:1px 6px;border-radius:9px;background:#fff1e6;color:#8a3b00;margin-left:6px}
.ov .status{font:13px/1.5 system-ui,Arial,sans-serif;background:#eef6ff;border:1px solid #b6d4fe;border-radius:6px;padding:8px 12px;margin:8px 0 16px}
.ov h3{font:700 16px/1.3 Georgia,serif;margin:18px 0 4px}.ov p.n{font:12px/1.45 system-ui,Arial,sans-serif;color:#555;margin:2px 0 6px}
.ov figure{margin:10px 0}.ov img{max-width:100%;background:#fff}.ov figcaption{font:12px/1.45 system-ui,Arial,sans-serif;color:#333}"""


def _j(p):
    try:
        return json.loads(Path(p).read_text())
    except Exception:  # noqa: BLE001
        return None


def _f(v, n=3):
    try:
        return f"{float(v):.{n}f}"
    except Exception:  # noqa: BLE001
        return "-" if v in (None, "") else E(str(v))


def _table(head, rows, left=1):
    h = "".join(f"<th class='{'l' if i < left else ''}'>{E(x)}</th>" for i, x in enumerate(head))
    b = "".join("<tr>" + "".join(f"<td class='{'l' if i < left else ''}'>{x}</td>" for i, x in enumerate(r)) + "</tr>"
                for r in rows)
    return f"<table><tr>{h}</tr>{b}</table>"


def _sh(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=10).stdout
    except Exception:  # noqa: BLE001
        return ""


def kst_now():
    return time.strftime("%Y-%m-%d %H:%M:%S KST", time.localtime())


def _running(pat):
    import subprocess
    try:
        return bool(subprocess.run(["pgrep", "-f", pat], capture_output=True, text=True, timeout=5).stdout.strip())
    except Exception:  # noqa: BLE001
        return False


def in_progress():
    """What is running now, from live processes (the v3 / q387 queue entries below are kept for old logs)."""
    parts = []
    if _running("scratchpad/q448.sh"):
        n = len(list((RES / "budget_sweep_v3c").glob("*/*/b*/hist_*.csv")))
        parts.append(f"PPO sweep v3c (slot move model; wave 1 = 12 cells, wave 2 = 8 cells, 10 seeds each): {n}/200 seeds")
    if _running("scratchpad/q450.sh"):
        d = Path("/home/user/tifs/data/mtd_closed_loop")
        n = len([p for p in list(d.glob("*_r14[1-3]")) + list(d.glob("*_r15[1-3]")) if (p / "meta.json").exists()])
        parts.append(f"key flight closed loop with v3c policies (5 arms x 4 scenarios x 3 reps): {n}/60 runs")
    if _running("scratchpad/q402.sh"):
        n = len(list((RES / "budget_sweep_v3b").glob("*/*/b*/multi_mtd_ppo_report.json")))
        parts.append(f"PPO sweep v3b (pre-registered; member / observe 1-10 s / outsider; primary = flight): "
                     f"{n} budget reports written")
    if _running("measure_observe_delay.py"):
        parts.append("observation-delay measurement (monitor capture + WPA2 decryption, hop levels 1.0 / 0.75 / 0.5)")
    if _running("scratchpad/q406.sh"):
        n = len(list(Path("/home/user/tifs/data/mtd_closed_loop").glob("*_r12[1-3]"))) + \
            len(list(Path("/home/user/tifs/data/mtd_closed_loop").glob("*_r13[1-3]")))
        parts.append(f"corrected flight closed loop (member, full scan; 5 arms x 4 scenarios x 3 reps): {n}/60 runs")
    if parts:
        return "; ".join(parts)
    q386 = (LOGS / "q386.out")
    if q386.exists():
        t = q386.read_text()
        if "wave2 done" in t:
            pass
        elif "wave1 done" in t:
            parts.append("PPO sweep v3 wave 2 (R reward, decoded-use dual, projection, top-ports)")
        elif "wave1 start" in t:
            done = [len(list(d.glob("hist_*"))) for d in (RES / "budget_sweep_v3/fullscan").glob("price*/b*")]
            parts.append(f"PPO sweep v3 wave 1 (full-scan attacker, price curve x 4 budgets; seeds done per job "
                         f"{min(done) if done else 0}-{max(done) if done else 0}/10)")
    ql = (LOGS / "queue_night.log")
    if ql.exists():
        lines = ql.read_text().splitlines()
        st = [l for l in lines if "q387" in l]
        if st and "done" not in st[-1]:
            n = sum(1 for l in lines if "key_cl" in l)
            parts.append(f"flight closed loop, key comparison n = 3 per cell (full-scan attacker): {n}/48 runs")
        elif not st and _sh("pgrep -f scratchpad/q387.sh").strip():
            parts.append("flight closed loop key comparison queued (starts when the v3 budget-0.5 report exists)")
    return "; ".join(parts) or "nothing running"


def status_line():
    return (f"<div class='status'><b>Last updated:</b> {E(kst_now())} &nbsp;·&nbsp; <b>In progress:</b> "
            f"{E(in_progress())}</div>")


def sec_cti():
    rows = []
    for tag, f in (("wired r90", "cti_live_pooled/eval_wired_r90.json"), ("Wi-Fi r92", "cti_live_pooled/eval_wifi_r92.json")):
        d = _j(RES / f)
        if not d:
            continue
        for m, v in d["models"].items():
            rows.append([E(tag), E(Path(m).name), str(v.get("attack_windows")), _f(v.get("detected_share")),
                         _f(v.get("false_alarm_rate")), _f(v.get("ece_top_attack"))])
    if not rows:
        return ""
    return ("<h3>CTI retrained on the pooled wired + Wi-Fi data</h3><p class='n'>Held-out live runs (not used in "
            "training). cti_live = wired-only model; cti_live_pooled = retrained on wired + Wi-Fi windows.</p>"
            + _table(["held-out runs", "model", "attack windows", "detected share", "false-alarm rate", "ECE (top attack)"], rows, 2))


def sec_wifi():
    d = _j(RES / "mtd_wifi_path/wifi_path_v3_allowdev.json")
    if not d:
        return ""
    agg = {}
    for r in d["rows"]:
        a = agg.setdefault(r["mech"], [0, 0])
        a[0] += bool(r.get("achieved"))
        a[1] += 1
    rows = [[E(m), f"{a}/{n}", _f(a / n, 2)] for m, (a, n) in agg.items()]
    return ("<h3>Wi-Fi attacker path (harness v3, allow-listed attacker)</h3><p class='n'>"
            "wifi_path_v3_allowdev.json: techniques achieved by the Wi-Fi attacker under each mechanism.</p>"
            + _table(["mechanism", "achieved / trials", "share"], rows))


def sec_budget():
    out = ""
    p = RES / "budget_sweep_fc/report/sim_table.csv"
    if p.exists():
        rows = [[r["budget"], E(r["policy"]), E(r.get("vector") or (f"seed {r['seed']}" if r.get("seed") else "")),
                 _f(r["breach_flight"]), _f(r["R_flight"]), _f(r["use_flight_legit_unavail"]), _f(r["use_flight_cc_cpu_s"])]
                for r in csv.DictReader(open(p))]
        out += ("<h3>Budget sweep - simulator (old model, argmax decoding)<span class='tag'>superseded by v3</span></h3>"
                "<p class='n'>Flight context, held-out episodes.</p>"
                + _table(["budget", "policy", "vector / seed", "breach", "R", "legit loss", "CC CPU s/s"], rows, 3))
    p = RES / "budget_sweep_fc/report/closed_loop_runs.csv"
    if p.exists():
        rows = [[r["budget"], E(r["policy"]), E(r["scenario"]), E(r["reached"]), _f(r["R"], 2),
                 _f(r["use_legit_unavail"], 2), _f(r["use_cc_cpu_s"])] for r in csv.DictReader(open(p))]
        out += ("<h3>Flight closed loop, rep 97-100 (Wi-Fi member attacker, n = 1 per cell)"
                "<span class='tag'>defended arms invalid</span></h3><p class='n'>Attacker artefacts: under ip_shuffle "
                "the attacker took the moving alias by scan order although, allow-listed, it keeps reaching the "
                "published address; port hopping won only because the top-ports recon never finds a hopped port. "
                "The undefended arm stays valid. Re-run with the corrected attacker and the v3b policies follows.</p>"
                + _table(["budget", "policy", "scenario", "objective reached", "R", "legit loss", "CC CPU s/s"], rows, 3))
    return out


def sec_timing():
    t = _j(RES / "mtd_timing/timing_model.json")
    if not t:
        return ""
    pl = t.get("p_learn", {})
    rows = [[E(m), _f((pl.get("topports", {}).get(m) or {}).get("p"), 2), _f((pl.get("fullscan", {}).get(m) or {}).get("p"), 2)]
            for m in ("ip_shuffle", "mav_port_hop", "web_port_hop")]
    ex = t.get("recon_extra_fullscan_s", {})
    return ("<h3>Timing-race model (simulator correction)</h3><p class='n'>Sight time a: address "
            f"{_f(t['a'].get('address'), 2)}, port {_f(t['a'].get('port'), 2)} (fraction of the recon). Full-scan "
            f"attacker recon median {_f(ex.get('full_median_s'), 1)} s vs {_f(ex.get('base_median_s'), 1)} s without "
            "the port sweep. P(recon learns the moved endpoint):</p>"
            + _table(["mechanism", "kill-chain (top-ports)", "full scan"], rows))


def sec_hop():
    d = _j(RES / "mtd_resource_costs_hop_member_raw.json")
    if not d:
        return ""
    rows = [[E(r["mech"]), _f(r["level"], 2), _f(r.get("legit_unavail_member"), 2), _f(r.get("legit_unavail_uninformed"), 2),
             _f(r.get("cc_cpu_s")), _f(r.get("c2_gap_s"), 2)] for r in d["rows"]]
    return ("<h3>Member-synchronised port hopping - cost</h3><p class='n'>HMAC slot schedule, 3 s overlap; probes every "
            "3 s for 150 s. CC CPU is raw (host loaded; reference row 'none'); the cost file re-bases it.</p>"
            + _table(["mechanism", "level", "member failures", "uninformed failures", "CC CPU s/s", "max C2 gap s"], rows, 1))


def sec_v3():
    out = ""
    for base, atts, title, tag in (
            (RES / "budget_sweep_v3b", ("member", "member_obs1", "member_obs5", "member_obs10", "outsider"),
             "PPO sweep v3b - member attacker standing", "pre-registered, primary = flight"),
            (RES / "budget_sweep_v3", ("fullscan", "topports"),
             "PPO sweep v3 - ip_shuffle timed against an allow-listed member", "invalid (attacker artefact)")):
        out += _sweep_table(base, atts, title, tag)
    return out


def _sweep_table(base, atts, title, tag):
    if not base.exists():
        return ""
    rows = []
    for att in atts:
        for var in sorted(p.name for p in (base / att).glob("*")) if (base / att).exists() else []:
            run = []
            for b in ("0.25", "0.5", "0.75", "1.0"):
                d = base / att / var / f"b{b}"
                r = _j(d / "multi_mtd_ppo_report.json")
                if not r:
                    if d.exists():
                        run.append(f"{b}: {len(list(d.glob('hist_*')))}/10")
                    continue
                frac = list(r["ppo"])[0]
                s = r["ppo"][frac].get("selected_median") or {}
                h = s.get("heldout_eval") or {}
                st = r["baselines"][f"best_feasible_static_f{frac}"]
                use = (h.get("resource_use") or {}).get("legit_unavail")
                vec = ", ".join(f"{k} {v}" for k, v in st.get("levels", {}).items() if v) or "none"
                fl = lambda e: (e.get("by_context") or {}).get("flight", {})  # noqa: E731
                rows.append([E(att), E(var), b, f"seed {s.get('seed')}" if s else "no feasible seed",
                             _f(fl(h).get("breach")), _f(h.get("breach")), _f(h.get("R")), _f(use),
                             f"{_f(fl(st['static']).get('breach'))} / {_f(st['static'].get('breach'))} ({E(vec)})"])
            if run:
                rows.append([E(att), E(var), "-", "training, seeds done: " + E(", ".join(run)), "", "", "", "", ""])
    return (f"<h3>{E(title)}<span class='tag'>{E(tag)}</span></h3><p class='n'>Timing model, member hop costs, "
            "full-scan recon, price 0.05 unless named; on_mass decoding, warm start, median-validation seed; held-out "
            "episodes (120 flight, 40 ground; Wi-Fi mechanisms masked in flight).</p>"
            + _table(["attacker", "variant", "budget", "selected", "PPO breach flight", "PPO breach all", "R", "legit loss",
                      "best static breach flight / all (vector)"], rows, 4))


def sec_log(n=None):
    if not LOG_MD.exists():
        return ""
    rows = []
    for line in LOG_MD.read_text().splitlines():
        m = re.match(r"^\| (\d\d:\d\d) \| (.*) \| (.*) \|$", line)
        if not m:
            continue
        txt = re.sub(r"[*`]", "", m.group(2))
        res = re.sub(r"[*`]", "", m.group(3)).strip()
        short = txt if len(txt) <= 220 else txt[:217] + "..."
        rows.append([m.group(1), E(short), E(res)])
    rows.sort(key=lambda r: ("1" if r[0] < "12:00" and r[0] >= "00:00" and r[0] < "21:00" else "0") + r[0], reverse=True)
    rows = rows[:n] if n else rows
    return ("<h3>Overnight log - decisions (newest first)</h3><p class='n'>docs/OVERNIGHT_LOG.md, decision text shortened.</p>"
            + _table(["KST", "decision / event", "result / reason"], rows, 3))


def figures(embed=False, rel="overnight"):
    out = ""
    for p, t, c in FIGS:
        if not p.exists():
            continue
        src = ("data:image/png;base64," + base64.b64encode(p.read_bytes()).decode()) if embed else f"{rel}/{p.name}"
        out += f"<figure><img src='{src}' alt='{E(t)}'><figcaption><b>{E(t)}.</b> {E(c)}</figcaption></figure>"
    return out


def sec_validity():
    """Result validity board (same list as dashboard.html section 1)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("build_dashboard", Path(__file__).with_name("build_dashboard.py"))
    bd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bd)
    col = {"valid": "#0a5c17", "invalid": "#9b1c1d", "exploratory": "#7a5200", "running": "#0d4f9c"}
    rows = [[f"<b style='color:{col.get(v['status'], '#333')}'>{E(v['status'])}</b>", E(v["result"]), E(v["reason"]),
             E(v["replaced_by"])] for v in bd.validity()]
    head = "".join(f"<th>{h}</th>" for h in ("status", "result", "reason", "replaced by"))
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return ("<h3>Result validity board</h3><p class='n'>Interactive version with attack graph, run timelines, "
            "reviewer responses and before/after: <a href='dashboard.html'>dashboard.html</a></p>"
            f"<table><tr>{head}</tr>{body}</table>")


def fragment(embed=False, rel="overnight", log_rows=None):
    body = ""
    for f in (sec_validity, sec_v3, sec_timing, sec_hop, sec_budget, sec_cti, sec_wifi):
        try:
            body += f()
        except Exception as e:  # noqa: BLE001  one broken section must not hide the others
            body += f"<p class='n'>{E(f.__name__)} failed: {E(repr(e))}</p>"
    body += figures(embed, rel)
    try:
        body += sec_log(log_rows)
    except Exception as e:  # noqa: BLE001
        body += f"<p class='n'>log failed: {E(repr(e))}</p>"
    return f"<style>{CSS}</style><div class='ov'>{status_line()}{body}</div>"


def copy_figures(dst: Path):
    import shutil
    dst.mkdir(parents=True, exist_ok=True)
    for p, _, _ in FIGS:
        if p.exists():
            q = dst / p.name
            if not q.exists() or q.stat().st_mtime < p.stat().st_mtime:
                shutil.copyfile(p, dst / (p.name + ".tmp"))
                (dst / (p.name + ".tmp")).replace(q)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args()
    page = ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>TIFS overnight results</title></head>"
            f"<body style='max-width:1100px;margin:auto;padding:16px'>{fragment(embed=True)}</body></html>")
    if a.out:
        Path(a.out).write_text(page)
    else:
        print(page[:2000])
