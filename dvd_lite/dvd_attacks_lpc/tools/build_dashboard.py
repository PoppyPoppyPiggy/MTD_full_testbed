#!/usr/bin/env python3
"""Interactive results dashboard: one self-contained HTML file (inline JS and SVG, no CDN, no server, no port).

Sections: (1) result validity board, (2) attack graph (40 flows, 20 branch points) with CTI detection and blocking
mechanisms per node, (3) closed-loop run timeline, (4) effect heatmap mechanism x technique x attacker standing,
(5) budget sweep (flight / ground) and timing race / observation delay, (6) CTI identification and calibration.
Data are read from result files when the page is built; nothing is simulated for the figures.

usage: build_dashboard.py [--out ~/tifs/results/dashboard.html] [--copy-to /mnt/c/Users/user/Desktop/tifs_view]"""
import argparse
import json
import re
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
    # result, where, status, reason, replaced by   (plain Korean for the dashboard; owner request 2026-12-17)
    ("메커니즘 × 공격 기법 효과 행렬 (유선 외부 공격자, 5회 반복)", "results/mtd_effect_matrix_r5.json", "valid",
     "칸마다 실측했고, 5회 반복 사이 차이가 없어요.", ""),
    ("Wi-Fi 공격자 경로 (허용 목록 멤버 / 외부자 / 주소 위장)", "results/mtd_wifi_path/wifi_path_v3_*.json", "valid",
     "실측. 허용 목록 멤버에게 ip_shuffle은 효과가 없어요(7/7 성공): 멤버는 예외 처리되기 때문이에요.", ""),
    ("유선 + Wi-Fi 특징으로 다시 학습한 CTI", "results/cti_live_pooled", "valid",
     "학습에 쓰지 않은 실측 실행(유선 r90, Wi-Fi r92)으로 평가했고, 경보 규칙은 검증 실행에서 미리 정했어요.", ""),
    ("동기화 포트 호핑의 비용 (유선)", "results/mtd_resource_costs_hop_member.json", "valid",
     "유선 멤버 GCS 실패 0–2 %, 미동기 클라이언트 100 %. Wi-Fi 멤버의 MAVLink는 별도 확인 중이에요.", ""),
    ("타이밍 경쟁 모델 (주소·포트를 다시 찾는 시간)", "results/mtd_timing/timing_model.json", "valid",
     "유선 외부 공격자 27회 실측으로 맞췄어요. 폐루프 검증에 섞인 Wi-Fi 단계 일부는 별칭 주소 문제를 포함해요.", ""),
    ("관찰 지연 실측 (PSK를 가진 공격자가 복호화로 새 포트를 아는 시간)", "results/mtd_observe/observe_delay.json", "valid",
     "78회 모두 관찰, 중앙값 1.2 s, 최대 4.4 s. GCS가 다시 접속하는 주기에 좌우돼요.", ""),
    ("PPO 예산 스윕 v3b, 멤버·외부자 칸 (결함 있는 학습기 결과)", "results/budget_sweep_v3b", "invalid",
     "시뮬레이터가 호핑을 껐다 켤 때마다 '이동'으로 쳐 줘서, 학습(확률적) 정책이 깜빡이기로 침해율 0.04를 얻었지만 "
     "배치하는 결정적 정책은 그걸 못 해 0.25가 됐어요. 예산 1.0의 역전도 이것 때문이에요.", "스윕 v3c"),
    ("PPO 예산 스윕 v3b, 관찰 지연 1 s / 10 s 칸", "results/budget_sweep_v3b", "valid",
     "관찰 지연 모델 경로는 이번 결함과 무관해 그대로 유효해요.", ""),
    ("PPO 예산 스윕 v3c (수정된 타이밍 모델, 멤버·외부자·가격 0/0.1·관찰 5 s)", "results/budget_sweep_v3c", "running",
     "진행 중이에요.", ""),
    ("비행 폐루프 r121/r131 (9회)", "data/mtd_closed_loop/*_r121", "invalid",
     "중단(검증 전): 오류 확인을 위해 멈췄어요. 데이터는 보존하고 결과에는 쓰지 않아요.", "폐루프 r141–143"),
    ("비행 폐루프 재시작 (v3c 정책, r141–143)", "data/mtd_closed_loop/*_r14[1-3]", "running",
     "v3c 예산 0.5 결과가 나오면 시작해요. 5개 정책 × 4개 시나리오 × 3회.", ""),
    ("Wi-Fi 멤버 GCS 접속 (호핑 없음 / 동기 / 미동기, 각 50회)", "results/mtd_observe/member_hop_wifi_check.json", "valid",
     "Wi-Fi 0/50·0/50·50/50, 유선 0/50·1/50·50/50. 관찰 지연 측정 때의 MAVLink 399/400 실패는 재현되지 않았어요.", ""),
    ("첫 PPO 예산 스윕 (최빈값 선택 방식)", "results/budget_sweep_fc", "invalid",
     "메커니즘마다 확률이 가장 큰 강도를 고르는 방식이 포트 호핑을 꺼 버렸어요.", "budget_sweep_v3b"),
    ("PPO 수정·가격 스윕 (옛 시뮬레이터)", "results/budget_sweep_fc_fix", "exploratory",
     "타이밍 경쟁이 없는 옛 시뮬레이터 결과라 참고용이에요.", "budget_sweep_v3b"),
    ("PPO 스윕 v3 (ip_shuffle 0.75 단독 침해 0)", "results/budget_sweep_v3", "invalid",
     "공격자 별칭 주소 문제가 시뮬레이터로 옮겨졌어요(820bc38에서 수정).", "budget_sweep_v3b"),
    ("비행 폐루프 r97–100 방어 조건 (중간 보고 '예산 0.5 PPO 4/4 방어')", "data/mtd_closed_loop/*_r97..r100", "invalid",
     "공격자가 스캔 순서로 ip_shuffle 별칭 주소를 골랐다가 잃은 것이에요(820bc38에서 수정).", "폐루프 r121–123"),
    ("비행 폐루프 r97–100 무방어 조건", "data/mtd_closed_loop/*_none_wifi_r97..", "valid",
     "4회 모두 공격 목표 도달. 메커니즘이 관여하지 않아 유효해요.", ""),
    ("핵심 폐루프 r101 (2회)", "data/mtd_closed_loop/*_r101", "invalid", "같은 별칭 주소 문제예요.", "폐루프 r121–123"),
    ("시뮬레이터 차단 판정 any_window", "results/multi_mtd_*_anywindow_*", "invalid",
     "단계 중 아무 때나 한 번 켜지면 차단으로 쳐서, 깜빡이는 정책이 부당하게 유리했어요.", "first_contact 판정"),
    ("시뮬레이터 차단 판정 until_end", "results/multi_mtd_*_untilend*", "exploratory",
     "반응형 전환을 너그럽게 쳐서 민감도 분석으로만 남겨요.", "first_contact 판정(주)"),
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


TECHS = ["recon_scan", "mavlink_fingerprint", "cc_bruteforce", "param_extract", "mission_extract", "mode_inject",
         "waypoint_inject", "battery_spoof", "flight_termination", "link_flood"]
LEVELS = [0.5, 0.75, 1.0]


def _spec(m):
    name, _, lvl = str(m).partition("@")
    return name.split(":")[0], (float(lvl) if lvl else 1.0)


def effect_full():
    """every (standing, mechanism, level, technique) cell, measured or not: blocked / n among valid trials, the
    no-MTD reference of that standing, and (rate_limit) the median attack time.  Sources: wired outsider =
    mtd_effect_matrix_r5 (+ r6 intensity rows when present); Wi-Fi = wifi_path_v3* (intensity 1.0)."""
    srcs = [("wired_outsider", "유선 · 외부 공격자", [RES / "mtd_effect_matrix_r5.json", RES / "mtd_effect_matrix_r6_levels.json"]),
            ("wifi_outsider", "Wi-Fi · 외부 공격자", [RES / "mtd_wifi_path" / "wifi_path_v3.json", RES / "mtd_wifi_path" / "wifi_path_v3_recon.json"]),
            ("wifi_member", "Wi-Fi · 허용 목록 멤버 (PSK 보유)", [RES / "mtd_wifi_path" / "wifi_path_v3_allowdev.json"]),
            ("wifi_spoof", "Wi-Fi · GCS 주소 위장", [RES / "mtd_wifi_path" / "wifi_path_v3_spoof.json"])]
    out = []
    for key, label, files in srcs:
        cells = defaultdict(lambda: {"k": 0, "n": 0, "t": []})
        hv = set()
        for f in files:
            d = j(f)
            for r in (d or {}).get("rows", []):
                if r.get("superseded") or r.get("achieved") is None:
                    continue
                if r.get("status") not in (None, "ok", "attack_timeout"):
                    continue
                name, lvl = _spec(r["mech"])
                c = cells[(name, lvl, r["tech"])]
                c["k"] += int(not r["achieved"])
                c["n"] += 1
                if r.get("elapsed_s") is not None:
                    c["t"].append(float(r["elapsed_s"]))
                hv.add(r.get("harness_version") or "v2")
        grid = {}
        for (name, lvl, t), c in cells.items():
            ts = sorted(c["t"])
            grid[f"{name}|{lvl}|{t}"] = {"k": c["k"], "n": c["n"], "t_med": ts[len(ts) // 2] if ts else None}
            if c["n"]:
                lo, hi = wilson(c["k"], c["n"])
                grid[f"{name}|{lvl}|{t}"].update(lo=lo, hi=hi)
        total = len(MECHS) * len(LEVELS) * len(TECHS)
        meas = sum(1 for m in MECHS for l in LEVELS for t in TECHS if grid.get(f"{m}|{l}|{t}", {}).get("n"))
        meas3 = sum(1 for m in MECHS for l in LEVELS for t in TECHS if grid.get(f"{m}|{l}|{t}", {}).get("n", 0) >= 3)
        out.append({"key": key, "label": label, "grid": grid, "total": total, "measured": meas, "measured_3": meas3,
                    "harness": sorted(hv)})
    return {"standings": out, "mechs": MECHS, "levels": LEVELS, "techs": TECHS}


# MITRE ATT&CK mapping of the DVD techniques (Enterprise = T1xxx, ICS = T0xxx; tactic columns in kill-chain order).
# Only standard IDs; a technique without a clear match would carry id None ("매핑 없음").
TACTICS = [("TA0043", "Reconnaissance", "정찰"), ("TA0102", "Discovery (ICS)", "탐색"),
           ("TA0006", "Credential Access", "자격 증명 획득"), ("TA0100", "Collection (ICS)", "수집"),
           ("TA0104", "Execution (ICS)", "실행"), ("TA0106", "Impair Process Control (ICS)", "공정 제어 방해"),
           ("TA0107", "Inhibit Response Function (ICS)", "대응 기능 억제"), ("TA0105", "Impact (ICS)", "영향")]
ATTACK = {
    "recon_scan": ("TA0043", "T1595", "Active Scanning", "네트워크 정찰 스캔"),
    "mavlink_fingerprint": ("TA0102", "T0888", "Remote System Information Discovery", "MAVLink 식별"),
    "cc_bruteforce": ("TA0006", "T1110", "Brute Force", "관제 PC 무차별 로그인"),
    "param_extract": ("TA0100", "T0801", "Monitor Process State", "비행 파라미터 탈취"),
    "mission_extract": ("TA0100", "T0845", "Program Upload", "임무 경로 탈취"),
    "mode_inject": ("TA0104", "T0858", "Change Operating Mode", "비행 모드 주입"),
    "waypoint_inject": ("TA0106", "T0855", "Unauthorized Command Message", "경유지 주입"),
    "battery_spoof": ("TA0106", "T0856", "Spoof Reporting Message", "배터리 값 위조"),
    "link_flood": ("TA0107", "T0814", "Denial of Service", "링크 폭주(DoS)"),
    "flight_termination": ("TA0105", "T0880", "Loss of Safety", "비행 강제 종료"),
}


def mitre():
    det = {}
    for path, f in (("wired", "eval_wired_r90.json"), ("wifi", "eval_wifi_r92.json")):
        e = j(RES / "cti_live_pooled" / f) or {}
        m = next((v for k, v in (e.get("models") or {}).items() if k.endswith("cti_live_pooled")), None)
        for t, v in ((m or {}).get("detected_by_technique") or {}).items():
            det.setdefault(t, {})[path] = v
    eff = effect_full()
    blocks = {}
    for s in eff["standings"]:
        for t in TECHS:
            ms = []
            for mm in MECHS:
                c = s["grid"].get(f"{mm}|1.0|{t}")
                if c and c["n"] and c["k"] / c["n"] >= 0.5:
                    ms.append(mm)
            blocks.setdefault(t, {})[s["key"]] = ms
    techs = [{"tech": t, "tactic": ATTACK[t][0], "id": ATTACK[t][1], "name": ATTACK[t][2], "ko": ATTACK[t][3],
              "det": det.get(t, {}), "blocks": blocks.get(t, {})} for t in TECHS]
    flows = {k: list(p) for k, p in FG.FLOWS.items()}
    bp = {">".join(k): v for k, v in FG.branch_points().items()}
    return {"tactics": [{"id": a, "en": b, "ko": c} for a, b, c in TACTICS], "techs": techs, "flows": flows,
            "branch": bp}


def flowcheck():
    """executed technique order of every recorded run vs its flow definition (tifs/flow_graph.FLOWS)"""
    import csv
    seq, path = defaultdict(list), {}
    f = RES / "flow40_eval_v2" / "ppo_pred_hier_pooled.csv"
    rows = []
    with open(f) as fh:
        for r in csv.DictReader(fh):
            rows.append((r["run_id"], float(r["w"]), r["label"], r["path"]))
    for rid, w, lab, p in sorted(rows, key=lambda x: (x[0], x[1])):
        path[rid] = p
        if lab != "benign" and (not seq[rid] or seq[rid][-1] != lab):
            seq[rid].append(lab)
    mism = [rid for rid in path if ">".join(seq[rid]) != path[rid]]
    firsts = defaultdict(int)
    for p in FG.FLOWS.values():
        firsts[p[0]] += 1
    return {"n_runs": len(path), "n_flows": len({path[r] for r in path}), "n_mismatch": len(mism),
            "mismatch_runs": mism[:20], "first_technique": dict(firsts),
            "issues": [
                f"데이터 자체는 맞았어요: 실행 {len(path)}회의 실제 기법 순서가 흐름 정의와 모두 일치해요(불일치 {len(mism)}건).",
                "시작점(START)을 그리지 않아서, 흐름 40개가 정찰(" + str(firsts.get('recon_scan', 0)) + "개)·MAVLink 식별("
                + str(firsts.get('mavlink_fingerprint', 0)) + "개)·관제 PC 로그인(" + str(firsts.get('cc_bruteforce', 0))
                + "개)으로 시작하는 서로 떨어진 나무 3개로 보였고, 첫 번째 분기점이 사라졌어요.",
                "접두사 나무라서 같은 기법이 깊이마다 여러 번 그려졌고, 이름은 고른 흐름의 점에만 붙어 나머지는 이름 없는 점이었어요.",
                "분기점(★)이 점 자체를 대신해서, 고른 흐름의 첫 단계 '정찰'이 ★로만 보였어요.",
                "SC7(정보 유출)은 그래프 밖 고정 시나리오라 '임무 경로 탈취'에서 끝나는데, 그래프상으로는 뒤가 이어져야 해서 중간에 끊긴 것처럼 보였어요.",
                "그래서 MITRE ATT&CK 전술 열 행렬로 바꾸고, 기법마다 칸 하나만 두고 흐름은 번호 화살표로 그렸어요."]}


def attacker_levels():
    base = RES / "attacker_levels_v1"
    out = []
    for rp in sorted(base.glob("*/*/b*/multi_mtd_ppo_report.json")) if base.exists() else []:
        r = j(rp)
        if not r:
            continue
        frac = list(r["ppo"])[0]
        P = r["ppo"][frac]
        AL = P.get("attacker_levels") or {}
        for prof, d in AL.items():
            for arm, ev in d.items():
                fl = (ev.get("by_context") or {}).get("flight") or {}
                gr = (ev.get("by_context") or {}).get("ground") or {}
                out.append({"standing": rp.parts[-4], "variant": rp.parts[-3], "budget": float(rp.parts[-2][1:]),
                            "profile": prof, "arm": arm, "breach": ev.get("breach"), "n": ev.get("n_episodes"),
                            "breach_flight": fl.get("breach"), "n_flight": fl.get("n"),
                            "breach_ground": gr.get("breach"), "n_ground": gr.get("n"), "R": ev.get("R"),
                            "legit": (ev.get("resource_use") or {}).get("legit_unavail"),
                            "use": ev.get("resource_use"), "feasible": ev.get("feasible_all"),
                            "scenario": ev.get("best_response_scenario"), "breach_ep": ev.get("breach_ep")})
    # arms: no MTD / best static / best threshold from the CTI report, PPO without CTI and CTI + PPO
    arms = []
    for r in out:
        if r["variant"] == "cti_ppo":
            a = {"no_mtd": "① MTD 없음", "best_static": "② 일반 MTD (최선 고정)", "best_threshold": "② 일반 MTD (임계값 규칙)",
                 "ppo": "④ CTI + PPO"}.get(r["arm"])
        else:
            a = "③ PPO (CTI 없음)" if r["arm"] == "ppo" else None
        if a:
            arms.append({**r, "arm_ko": a})

    def mcn(x, y):
        if not x or not y or len(x) != len(y):
            return None
        from scipy.stats import binomtest
        b = sum(1 for p, q in zip(x, y) if p == 1 and q == 0)
        c = sum(1 for p, q in zip(x, y) if p == 0 and q == 1)
        return {"b": b, "c": c, "p": float(binomtest(min(b, c), b + c, 0.5).pvalue) if b + c else 1.0}
    key = lambda r: (r["standing"], r["budget"], r["profile"])  # noqa: E731
    by = defaultdict(dict)
    for r in arms:
        by[key(r)][r["arm_ko"]] = r
    for k, d in by.items():
        st = (d.get("② 일반 MTD (최선 고정)") or {}).get("breach_ep")
        cp = (d.get("④ CTI + PPO") or {}).get("breach_ep")
        np_ = (d.get("③ PPO (CTI 없음)") or {}).get("breach_ep")
        paired_ok = k[2] != "A3"                      # A3: each arm faces its own best-response scenario
        for nm, r in d.items():
            r["vs_static"] = mcn(r.get("breach_ep"), st) if paired_ok and nm.startswith(("③", "④")) else None
            r["cti_effect"] = mcn(cp, np_) if paired_ok and nm.startswith("④") else None
            r["n_flight"] = r.get("n_flight")
            k_ = round((r.get("breach_flight") or 0) * (r.get("n_flight") or 0))
            r["ci_flight"] = wilson(k_, r["n_flight"]) if r.get("n_flight") else None
    for r in arms:
        r.pop("breach_ep", None)
    return arms


def fig1_assets():
    import base64
    d = RES / "dashboard_assets"
    out = {}
    for k in ("fig1_original", "fig1_revised", "fig1_revised_callouts"):
        p = d / f"{k}.png"
        if p.exists():
            out[k] = "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode()
    from PIL import Image
    import io
    fr = ROOT.parents[1] / "paper_figures" / "tifs_revision"
    for k, p in (("fig1_revised_v2", fr / "revised" / "fig_1_revised_v2.png"),
                 ("fig1_revised_v2_marked", fr / "marked" / "fig_1_revised_v2_marked.png")):
        if p.exists():
            im = Image.open(p).convert("RGB")
            im = im.resize((1600, round(im.height * 1600 / im.width)), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, "PNG", optimize=True)
            out[k] = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    out["mapping"] = j(d / "fig1_mapping.json")
    return out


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
    for tag, base, valid in (("v3c", RES / "budget_sweep_v3c", "pre-registered, fixed timing model"),
                             ("v3b", RES / "budget_sweep_v3b", "pre-registered"), ("v3", RES / "budget_sweep_v3", "invalid")):
        if not base.exists():
            continue
        for rp in sorted(base.glob("*/*/b*/multi_mtd_ppo_report.json")):
            if tag == "v3b" and rp.parts[-4] not in ("member_obs1", "member_obs10"):
                continue            # v3b member / outsider cells: defective timing model (apply moves), see v3c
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
        out.append({"label": "CTI가 Wi-Fi로 들어온 공격 구간을 탐지한 비율", "value": f"{b['detected_share']:.2f}",
                    "sub": f"유선 전용 모델일 때는 {a['detected_share']:.2f}", "n": n, "ci": wilson(k, n),
                    "src": "cti_live_pooled/eval_wifi_r92.json (held-out live runs)", "kind": "after"})
    w = ev.get(("cti_live_pooled", "wired"))
    if w:
        n = w["benign_windows"]
        out.append({"label": "정상 구간 오경보율 (유선)", "value": f"{w['false_alarm_rate']:.3f}",
                    "sub": f"공격 구간 탐지율 {w['detected_share']:.2f} (n {w['attack_windows']})", "n": n,
                    "ci": wilson(round(w["false_alarm_rate"] * n), n), "src": "cti_live_pooled/eval_wired_r90.json"})
    rep = (j(RES / "flow40_eval_v2/report.json") or {}).get("tcn_hier")
    if rep:
        fa, ece = rep["iso"]["final_acc"], rep["iso"]["ece"]
        out.append({"label": "공격이 끝까지 진행된 뒤 40개 흐름 중 정답을 맞힌 비율", "value": f"{fa['mean']:.2f}",
                    "sub": f"보정 오차 ECE {ece['mean']:.3f} ± {ece['sd']:.3f}", "n": f"{fa['n']} (교차검증 × 시드)",
                    "ci": [round(fa["mean"] - 1.96 * fa["sd"] / fa["n"] ** .5, 3),
                           round(fa["mean"] + 1.96 * fa["sd"] / fa["n"] ** .5, 3)],
                    "src": "flow40_eval_v2/report.json (tcn_hier)"})
    tm = ((j(RES / "mtd_timing/timing_model.json") or {}).get("validation_closed_loop") or {}).get("summary")
    if tm:
        n = sum(v["steps"] for v in tm.values())
        k = sum(v["pred_stale_and_failed"] + v["pred_fresh_and_ok"] for v in tm.values())
        out.append({"label": "타이밍 모델이 공격 단계 성공/실패를 맞힌 비율", "value": f"{k / n:.2f}",
                    "sub": f"폐루프 실측 {k}/{n} 단계", "n": n, "ci": wilson(k, n),
                    "src": "mtd_timing/timing_model.json · validation_closed_loop",
                    "caveat": "Wi-Fi ip_shuffle 단계 일부에 별칭 주소 문제 포함"})
    raw = j(RES / "mtd_resource_costs_hop_member_raw.json")
    if raw:
        hop = [r for r in raw["rows"] if "port_hop" in r["mech"] and r.get("probes")]
        n = sum(r["probes"] for r in hop)
        k = sum(len(r.get("member_failures") or []) for r in hop)
        ku = sum(round((r.get("legit_unavail_uninformed") or 0) * r["probes"]) for r in hop)
        out.append({"label": "동기화 포트 호핑에서 정상 GCS(유선) 접속 실패율", "value": f"{k / n:.3f}",
                    "sub": f"멤버 {k}/{n}, 키를 모르는 클라이언트 {ku}/{n}", "n": n, "ci": wilson(k, n),
                    "src": "mtd_resource_costs_hop_member_raw.json", "kind": "after"})
    cal = (j(RES / "cti_live_pooled/wifi_calib_cti_live_pooled.json") or {}).get("deployed_rule") or {}
    t = cal.get("test")
    if t:
        out.append({"label": "공격 전에 MTD가 잘못 켜진 실행 수", "value": f"{t['switched_on_before_attack']}/{t['runs']}",
                    "sub": f"평가 실행 기준, 공격 시작 후 평균 {t['mean_delay_s']} s 만에 켜짐", "n": t["runs"],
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
            "figs": figs, "effect_full": effect_full(), "mitre": mitre(), "levels": attacker_levels(),
            "fig1": fig1_assets(), "flowcheck": flowcheck()}
    sys.path.insert(0, str(ROOT / "tools"))
    import dashboard_figs  # noqa: E402
    svgs = dashboard_figs.all_figs(data)
    data["sweep"] = [r for r in data["sweep"] if r["sweep"] in ("v3c", "v3b")]   # invalid v3 is listed on the validity board only
    html = (ROOT / "tools" / "report_template.html").read_text()
    for k, v in svgs.items():
        html = html.replace(f"<!--FIG:{k}-->", v or "<p class='small'>아직 결과가 없습니다.</p>")
    html = re.sub(r"<!--FIG:\w+-->", "<p class='small'>결과가 들어오면 그림을 그립니다.</p>", html)
    js = json.dumps(data, default=str, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
    html = html.replace("/*__DATA__*/null", js)
    return html.replace("/*__FONTS__*/", embedded_fonts(html))


FONT_SANS = Path("/mnt/c/Windows/Fonts/NotoSansKR-VF.ttf")     # SIL OFL 1.1
FONT_SERIF = Path("/mnt/c/Windows/Fonts/NotoSerifKR-VF.ttf")   # SIL OFL 1.1


def embedded_fonts(html):
    """Subset the OFL Noto Sans KR / Noto Serif KR variable fonts to the characters on the page and embed them as
    WOFF data URIs, so the report renders the same offline (no CDN)."""
    import base64
    import io
    import re
    try:
        from fontTools import subset
        from fontTools.ttLib import TTFont
    except ImportError:
        return ""
    text = set(re.sub(r"<[^>]+>", " ", html)) | set(" .,:;()[]{}%+-–—→·…'\"/0123456789")
    heads = set("".join(re.findall(r"<h[12][^>]*>(.*?)</h[12]>", html, re.S))) | set("0123456789. ")
    css = []
    for name, path, chars, wght in (("RBody", FONT_SANS, text, "100 900"), ("RSerif", FONT_SERIF, heads, "200 900")):
        if not path.exists():
            continue
        f = TTFont(str(path))
        opt = subset.Options()
        opt.flavor = "woff"
        opt.layout_features = ["*"]
        s = subset.Subsetter(opt)
        s.populate(text="".join(c for c in chars if c.isprintable()))
        s.subset(f)
        buf = io.BytesIO()
        f.flavor = "woff"
        f.save(buf)
        b64 = base64.b64encode(buf.getvalue()).decode()
        css.append(f'@font-face{{font-family:"{name}";src:url(data:font/woff;base64,{b64}) format("woff");'
                   f'font-weight:{wght};font-display:swap}}')
    return "\n".join(css)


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
