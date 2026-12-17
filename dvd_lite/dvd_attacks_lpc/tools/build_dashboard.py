#!/usr/bin/env python3
"""Interactive results dashboard: one self-contained HTML file (inline JS and SVG, no CDN, no server, no port).

Sections: (1) result validity board, (2) attack graph (40 flows, 20 branch points) with CTI detection and blocking
mechanisms per node, (3) closed-loop run timeline, (4) effect heatmap mechanism x technique x attacker standing,
(5) budget sweep (flight / ground) and timing race / observation delay, (6) CTI identification and calibration.
Data are read from result files when the page is built; nothing is simulated for the figures.

usage: build_dashboard.py [--out ~/tifs/results/dashboard.html] [--copy-to /mnt/c/Users/user/Desktop/tifs_view]"""
import argparse
import json
import shutil
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tifs import flow_graph as FG  # noqa: E402

RES = Path("/home/user/tifs/results")
DATA = Path("/home/user/tifs/data/mtd_closed_loop")
MECHS = ["ip_shuffle", "mav_port_hop", "mav_decoy", "web_port_hop", "rate_limit", "src_quarantine", "fc_stream_div",
         "wifi_psk_rot", "wifi_chan_hop"]


def j(p):
    try:
        return json.loads(Path(p).read_text())
    except Exception:  # noqa: BLE001
        return None


# ------------------------------------------------------------------------------------------- 1 validity board
VALIDITY = [
    # result, where, status, reason, replaced by
    ("Effect matrix x5 (wired outsider, per mechanism x technique)", "results/mtd_effect_matrix_r5.json", "valid",
     "Measured per cell; outsider attacker on the wired segment.", ""),
    ("Wi-Fi attacker path, allow-listed member / outsider / spoof", "results/mtd_wifi_path/wifi_path_v3_*.json", "valid",
     "Measured; ip_shuffle 7/7 achieved for the allow-listed member (it exempts members).", ""),
    ("CTI retrained on pooled wired + Wi-Fi windows", "results/cti_live_pooled", "valid",
     "Held-out live runs (wired r90, Wi-Fi r92); threshold rule c 0.5, K 2 fixed on validation runs.", ""),
    ("Member-synchronised port-hop cost", "results/mtd_resource_costs_hop_member.json", "valid",
     "Member failures 0-2 %, uninformed 100 %; CC CPU re-based (host loaded).", ""),
    ("Timing-race model: sight time a, P(learn)", "results/mtd_timing/timing_model.json", "valid",
     "Fitted on the 27-trial wired timing race (outsider). Its closed-loop validation pooled Wi-Fi steps whose "
     "ip_shuffle failures came from the alias artefact.", ""),
    ("PPO budget sweep, original (argmax decoding)", "results/budget_sweep_fc", "invalid",
     "Argmax of a factorised stochastic policy dropped port hopping; over-use at slack budgets.",
     "budget_sweep_v3b"),
    ("PPO fix / price sweeps (old simulator)", "results/budget_sweep_fc_fix", "exploratory",
     "Effect-matrix simulator without the timing race; superseded.", "budget_sweep_v3b"),
    ("PPO sweep v3 (timing model, ip_shuffle 0.75 alone: breach 0, R 1.0)", "results/budget_sweep_v3", "invalid",
     "Timing model applied to ip_shuffle for an allow-listed member: carries the attacker alias artefact into the "
     "simulator (fixed in 820bc38).", "budget_sweep_v3b"),
    ("Budget flight closed loop rep 97-100, defended arms (interim 'PPO at budget 0.5 stops 4/4')",
     "data/mtd_closed_loop/*_r97..r100", "invalid",
     "Attacker alias artefact (fixed in 820bc38): the attacker took the ip_shuffle alias by scan order (12/12 PPO "
     "runs) and lost it; port hops won only through the top-ports blind spot.", "closed loop r121-123 (q406)"),
    ("Budget flight closed loop rep 97-100, undefended arm", "data/mtd_closed_loop/*_none_wifi_r97..", "valid",
     "Objective reached 4/4; no mechanism involved.", ""),
    ("Key closed loop q387 (r101, 2 runs)", "data/mtd_closed_loop/*_r101", "invalid",
     "Same attacker alias artefact (fixed in 820bc38); queue stopped.", "closed loop r121-123 (q406)"),
    ("Simulator stop rule any_window (runs before 2026-12-17)", "results/multi_mtd_*_anywindow_*", "invalid",
     "One window anywhere in a step earned the full stop probability; flickering policies exploited it.",
     "first_contact stop rule"),
    ("Simulator stop rule until_end", "results/multi_mtd_*_untilend*", "exploratory",
     "Credits reactive switching; kept as a sensitivity.", "first_contact (primary)"),
    ("PPO sweep v3b (member standing, primary = flight)", "results/budget_sweep_v3b", "running",
     "Pre-registered 12:45/12:55; observation delay 1/5/10 s as sensitivity until measured.", ""),
    ("Observation delay of a PSK holder (monitor + WPA2 decryption)", "results/mtd_observe/observe_delay.json",
     "running", "Owner-approved tools in the attacker container only.", ""),
]


def validity():
    return [dict(zip(("result", "where", "status", "reason", "replaced_by"), v)) for v in VALIDITY]


# ------------------------------------------------------------------------------------------- 2 attack graph
def effect_sets():
    """standing -> mech -> tech -> [achieved, n]"""
    out = {}
    r5 = j(RES / "mtd_effect_matrix_r5.json")
    if r5:
        d = defaultdict(lambda: defaultdict(lambda: [0, 0]))
        for r in r5["rows"]:
            if r.get("status") != "ok" and r.get("achieved") is None:
                continue
            c = d[r["mech"]][r["tech"]]
            c[0] += bool(r.get("achieved"))
            c[1] += 1
        out["wired outsider"] = d
    for name, f in (("Wi-Fi outsider", "wifi_path_v3_recon.json"), ("Wi-Fi outsider", "wifi_path_v3.json"),
                    ("Wi-Fi allow-listed member", "wifi_path_v3_allowdev.json"),
                    ("Wi-Fi GCS-address spoof", "wifi_path_v3_spoof.json")):
        w = j(RES / "mtd_wifi_path" / f)
        if not w:
            continue
        d = out.setdefault(name, defaultdict(lambda: defaultdict(lambda: [0, 0])))
        for r in w["rows"]:
            c = d[r["mech"]][r["tech"]]
            c[0] += bool(r.get("achieved"))
            c[1] += 1
    return {s: {m: dict(t) for m, t in d.items()} for s, d in out.items()}


def cti_detection():
    out = {}
    for path, f in (("wired", "eval_wired_r90.json"), ("Wi-Fi", "eval_wifi_r92.json")):
        e = j(RES / "cti_live_pooled" / f)
        if not e:
            continue
        for model, v in e["models"].items():
            out.setdefault(Path(model).name, {})[path] = v.get("detected_by_technique", {})
    return out


def graph():
    nodes, edges, idx = [], [], {}
    for fid, path in FG.FLOWS.items():
        prev = None
        for k in range(1, len(path) + 1):
            pre = tuple(path[:k])
            if pre not in idx:
                idx[pre] = len(nodes)
                nodes.append({"id": len(nodes), "tech": path[k - 1], "depth": k, "flows": []})
                if prev is not None:
                    edges.append([prev, idx[pre]])
            nodes[idx[pre]]["flows"].append(fid)
            prev = idx[pre]
    bp = FG.branch_points()
    for pre, nxt in bp.items():
        if pre in idx:
            nodes[idx[pre]]["branch"] = nxt
    root_branch = bp.get((), [])
    return {"nodes": nodes, "edges": edges, "n_flows": len(FG.FLOWS), "n_branch": len(bp), "root_branch": root_branch}


# ------------------------------------------------------------------------------------------- 3 run timelines
def run_label(m, name):
    rep = int(name.rsplit("_r", 1)[1]) if "_r" in name else 0
    pol = m.get("policy")
    if pol == "none":
        return "valid"
    if m.get("wifi_attacker") and 97 <= rep <= 101:
        return "invalid"
    if m.get("wifi_attacker") and rep >= 121:
        return "valid"
    return "exploratory"


def runs(limit=80):
    out = []
    dirs = sorted(DATA.glob("*"), key=lambda p: p.name)[-limit:]
    for d in dirs:
        m = j(d / "meta.json")
        if not m or not m.get("mtd_log") or not m.get("t_capture_start"):
            continue
        t0 = m["t_capture_start"]
        steps = [[round(s["t_start"] - t0, 1), round(s.get("t_end", s["t_start"]) - t0, 1), s["technique"],
                  bool(s.get("achieved"))] for s in m.get("steps", []) if s.get("t_start")]
        log = []
        for e in m["mtd_log"]:
            c = e.get("cti") or {}
            lv = e.get("level_chosen") or {}
            log.append([e.get("t_rel"), c.get("technique"), round(c.get("p_scenario") or 0, 3), c.get("next"),
                        [lv.get(x, 0) for x in MECHS],
                        round(e["t_in_force"] - t0, 2) if e.get("t_in_force") else None])
        acts = [[round(a["t"] - t0, 1), a["mech"], a.get("what")] for a in (m.get("mtd_actions") or [])][:400]
        out.append({"id": d.name, "scenario": m.get("scenario"), "context": m.get("context"), "policy": m.get("policy"),
                    "standing": "Wi-Fi member" if m.get("wifi_attacker") else "wired outsider",
                    "harness": m.get("harness_version"), "reached": m.get("objective_reached"),
                    "t_attack": round(m["t_attack_start"] - t0, 1) if m.get("t_attack_start") else None,
                    "validity": run_label(m, d.name), "steps": steps, "log": log, "acts": acts})
    return out


# ------------------------------------------------------------------------------------------- 5 sweep + timing
def sweep_rows():
    rows = []
    for tag, base, valid in (("v3b", RES / "budget_sweep_v3b", "pre-registered"), ("v3", RES / "budget_sweep_v3", "invalid")):
        if not base.exists():
            continue
        for rp in sorted(base.glob("*/*/b*/multi_mtd_ppo_report.json")):
            r = j(rp)
            if not r:
                continue
            standing, variant, b = rp.parts[-4], rp.parts[-3], rp.parts[-2][1:]
            frac = list(r["ppo"])[0]
            s = r["ppo"][frac].get("selected_median") or {}
            h = s.get("heldout_eval") or {}
            st = r["baselines"][f"best_feasible_static_f{frac}"]
            th = r["baselines"][f"best_feasible_threshold_f{frac}"]

            def ctx(e, c, k="breach"):
                return ((e or {}).get("by_context") or {}).get(c, {}).get(k)
            bl = r["baselines"]
            allmax = bl.get("static_all_1.0") or {}
            nomtd = bl.get("no_mtd") or {}
            for pol, e, lv in (("PPO-Lagrangian", h, s.get("mean_intensity")),
                               ("best static", st.get("static"), st.get("levels")),
                               ("best threshold", th.get("static") or th.get("threshold"), th.get("levels")),
                               ("all-max", allmax.get("static") or allmax, allmax.get("levels")),
                               ("no MTD", nomtd.get("static") or nomtd, {})):
                if not e or e.get("breach") is None:
                    continue
                pv = (s.get("paired_vs") or {}).get("best_static") if pol == "PPO-Lagrangian" else None
                rows.append({"sweep": tag, "validity": valid, "standing": standing, "variant": variant,
                             "budget": float(b), "policy": pol, "breach": e.get("breach"), "R": e.get("R"),
                             "n_flight": ((e.get("by_context") or {}).get("flight") or {}).get("n"),
                             "n_ground": ((e.get("by_context") or {}).get("ground") or {}).get("n"),
                             "breach_flight": ctx(e, "flight"), "breach_ground": ctx(e, "ground"),
                             "R_flight": ctx(e, "flight", "R"), "R_ground": ctx(e, "ground", "R"),
                             "legit": ((e.get("resource_use") or {}).get("legit_unavail")),
                             "cpu_flight": ((ctx(e, "flight", "resource_use") or {}).get("cc_cpu_s")),
                             "paired_vs_static": pv,
                             "levels": {k: round(v, 2) for k, v in (lv or {}).items() if v and v > 0.05}})
    return rows


# ------------------------------------------------------------------------------------------- key-result tiles
def wilson(k, n, z=1.96):
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return [round(max(0, c - h), 3), round(min(1, c + h), 3)]


def tiles():
    out = []
    ev = {}
    for path, f in (("wired", "eval_wired_r90.json"), ("Wi-Fi", "eval_wifi_r92.json")):
        e = j(RES / "cti_live_pooled" / f) or {"models": {}}
        for model, v in e["models"].items():
            ev[(Path(model).name, path)] = v
    a, b = ev.get(("cti_live", "Wi-Fi")), ev.get(("cti_live_pooled", "Wi-Fi"))
    if a and b:
        n = b["attack_windows"]
        k = round(b["detected_share"] * n)
        out.append({"label": "Live CTI detects Wi-Fi-path attack windows", "value": f"{b['detected_share']:.2f}",
                    "sub": f"was {a['detected_share']:.2f} with the wired-only model", "n": n, "ci": wilson(k, n),
                    "src": "cti_live_pooled/eval_wifi_r92.json (held-out live runs)", "kind": "after"})
    w = ev.get(("cti_live_pooled", "wired"))
    if w:
        n = w["benign_windows"]
        out.append({"label": "False-alarm rate on benign windows (wired)", "value": f"{w['false_alarm_rate']:.3f}",
                    "sub": f"attack windows detected {w['detected_share']:.2f} (n {w['attack_windows']})", "n": n,
                    "ci": wilson(round(w["false_alarm_rate"] * n), n), "src": "cti_live_pooled/eval_wired_r90.json"})
    rep = (j(RES / "flow40_eval_v2/report.json") or {}).get("tcn_hier")
    if rep:
        fa, ece = rep["iso"]["final_acc"], rep["iso"]["ece"]
        out.append({"label": "Flow identified after the full kill chain (40 flows)", "value": f"{fa['mean']:.2f}",
                    "sub": f"ECE {ece['mean']:.3f} ± {ece['sd']:.3f} (isotonic)", "n": f"{fa['n']} folds×seeds",
                    "ci": [round(fa["mean"] - 1.96 * fa["sd"] / fa["n"] ** .5, 3),
                           round(fa["mean"] + 1.96 * fa["sd"] / fa["n"] ** .5, 3)],
                    "src": "flow40_eval_v2/report.json (tcn_hier)"})
    tm = ((j(RES / "mtd_timing/timing_model.json") or {}).get("validation_closed_loop") or {}).get("summary")
    if tm:
        n = sum(v["steps"] for v in tm.values())
        k = sum(v["pred_stale_and_failed"] + v["pred_fresh_and_ok"] for v in tm.values())
        out.append({"label": "Timing-race model predicts step outcome", "value": f"{k / n:.2f}",
                    "sub": f"{k}/{n} closed-loop steps (moving mechanisms)", "n": n, "ci": wilson(k, n),
                    "src": "mtd_timing/timing_model.json · validation_closed_loop",
                    "caveat": "Wi-Fi ip_shuffle steps include the alias artefact"})
    raw = j(RES / "mtd_resource_costs_hop_member_raw.json")
    if raw:
        hop = [r for r in raw["rows"] if "port_hop" in r["mech"] and r.get("probes")]
        n = sum(r["probes"] for r in hop)
        k = sum(len(r.get("member_failures") or []) for r in hop)
        ku = sum(round((r.get("legit_unavail_uninformed") or 0) * r["probes"]) for r in hop)
        out.append({"label": "Synchronised port hop: member GCS probe failures", "value": f"{k / n:.3f}",
                    "sub": f"{k}/{n} member vs {ku}/{n} uninformed client", "n": n, "ci": wilson(k, n),
                    "src": "mtd_resource_costs_hop_member_raw.json", "kind": "after"})
    cal = (j(RES / "cti_live_pooled/wifi_calib_cti_live_pooled.json") or {}).get("deployed_rule") or {}
    t = cal.get("test")
    if t:
        out.append({"label": "Alarm rule never switches MTD on before the attack", "value": f"{t['switched_on_before_attack']}/{t['runs']}",
                    "sub": f"held-out runs; mean switch-on delay {t['mean_delay_s']} s after first contact", "n": t["runs"],
                    "ci": wilson(t["switched_on_before_attack"], t["runs"]), "src": "wifi_calib_cti_live_pooled.json (c 0.5, K 2)"})
    return out


def timing():
    t = j(RES / "mtd_timing/timing_model.json") or {}
    o = j(RES / "mtd_observe/observe_delay.json") or {}
    cal = (t.get("validation_closed_loop") or {}).get("calibration") or []
    tr = j(RES / "mtd_timing/timing_recon2.json") or {}
    races = [{"spec": r["spec"], "achieved": bool(r["achieved"]), "moves": len(r.get("moves") or []),
              "gap": round(r["t_attack_start"] - r["t_recon_start"], 1)} for r in tr.get("rows", []) if r.get("spec") != "none"]
    return {"a": t.get("a"), "p_learn": t.get("p_learn"), "calibration": cal, "races": races,
            "observe": [h for h in o.get("hops", [])], "observe_summary": o.get("summary"),
            "observe_probe_every": o.get("probe_every_s"), "overlap": o.get("overlap_s", 3.0)}


# ------------------------------------------------------------------------------------------- 6 CTI
def cti():
    rep = j(RES / "flow40_eval_v2/report.json") or {}
    by = {}
    for model in ("tcn_hier", "gru_hier", "transformer_hier", "tcn_flat", "ngram_prefix"):
        m = rep.get(model)
        if not m:
            continue
        for cal in ("temp", "iso"):
            bs = (m.get(cal) or {}).get("by_step") or {}
            by.setdefault(model, {})[cal] = {k: {"acc": v["acc"]["mean"], "acc_sd": v["acc"]["sd"],
                                                "ece": v["ece"]["mean"], "ece_sd": v["ece"]["sd"]} for k, v in bs.items()}
    bound = {}
    for k in range(1, 6):
        b = [FG.prefix_bound(p[:k]) for p in FG.FLOWS.values() if len(p) >= k]
        bound[str(k)] = sum(b) / len(b) if b else None
    calib = j(RES / "cti_live_pooled/wifi_calib_cti_live_pooled.json") or {}
    return {"by_step": by, "bound": bound, "detection": cti_detection(),
            "rule": {k: (calib.get("deployed_rule") or {}).get(k) for k in ("c", "k", "val", "test", "wired")}}


# ------------------------------------------------------------------------------------------- page
def build():
    content = j(ROOT / "tools" / "dashboard_content.json") or {}
    figs = {}
    for f in content.get("figures", []):
        p = RES / f
        if p.exists():
            figs[f] = "overnight/" + p.name
    data = {"built": time.strftime("%Y-%m-%d %H:%M:%S KST"), "mechs": MECHS, "validity": validity(), "graph": graph(),
            "effect": effect_sets(), "runs": runs(), "sweep": sweep_rows(), "timing": timing(), "cti": cti(),
            "tiles": tiles(), "reviewers": content.get("reviewers", []), "changes": content.get("changes", []),
            "figs": figs}
    html = (ROOT / "tools" / "dashboard_template.html").read_text()
    return html.replace("/*__DATA__*/null", json.dumps(data, default=str, separators=(",", ":")))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(RES / "dashboard.html"))
    ap.add_argument("--copy-to", default="/mnt/c/Users/user/Desktop/tifs_view")
    a = ap.parse_args()
    page = build()
    Path(a.out).write_text(page)
    if a.copy_to:
        shutil.copyfile(a.out, Path(a.copy_to) / "dashboard.html")
        od = Path(a.copy_to) / "overnight"
        od.mkdir(exist_ok=True)
        for f in (j(ROOT / "tools" / "dashboard_content.json") or {}).get("figures", []):
            if (RES / f).exists():
                shutil.copyfile(RES / f, od / Path(f).name)
    print(a.out, len(page))
