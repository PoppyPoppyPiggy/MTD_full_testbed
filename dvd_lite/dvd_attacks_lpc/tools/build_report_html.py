#!/usr/bin/env python3
"""
Builds ONE self-contained HTML file (no server, no port, no external scripts) from the project's own files:
  ~/tifs/results/tifs_report.html
Sections: collection status, scenario definitions, per-run timelines (true technique / CTI predicted technique /
CTI next-step / scenario probability), classifier metrics, reward sweep, internal MTD costs, closed-loop MTD log.
Open it by double-click (Windows: \\\\wsl.localhost\\Ubuntu\\home\\user\\tifs\\results\\tifs_report.html).
"""
import html
import json
import os
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.scenarios import SCENARIOS  # noqa: E402

ROOT = Path(os.path.expanduser("~user/tifs")) if os.geteuid() == 0 else Path.home() / "tifs"
RES, DATA = ROOT / "results", ROOT / "data"
COL = {"benign": "#e6e6e6", "recon_scan": "#4e79a7", "mavlink_fingerprint": "#76b7b2", "cc_bruteforce": "#b07aa1",
       "param_extract": "#59a14f", "mission_extract": "#edc948", "waypoint_inject": "#f28e2b",
       "mode_inject": "#ff9da7", "flight_termination": "#e15759", "link_flood": "#9c755f",
       "battery_spoof": "#bab0ac", "none": "#ffffff", "END": "#333333"}
KO = {"benign": "정상", "recon_scan": "정찰 스캔", "mavlink_fingerprint": "MAVLink 핑거프린트",
      "cc_bruteforce": "웹 무차별 대입", "param_extract": "파라미터 수집", "mission_extract": "임무 수집",
      "waypoint_inject": "웨이포인트 주입", "mode_inject": "모드 주입", "flight_termination": "비행 종료",
      "link_flood": "링크 플러딩", "battery_spoof": "배터리 위조", "END": "종료", "none": "-"}


def esc(x):
    return html.escape(str(x))


def lane_svg(values, y, h, px):
    out, start = [], 0
    for i in range(1, len(values) + 1):
        if i == len(values) or values[i] != values[start]:
            v = values[start]
            out.append(f'<rect x="{start*px:.1f}" y="{y}" width="{(i-start)*px:.1f}" height="{h}" '
                       f'fill="{COL.get(v, "#999")}"><title>{start}-{i}s {esc(KO.get(v, v))}</title></rect>')
            start = i
    return "".join(out)


def run_block(meta, w, pred):
    n = len(w)
    px = max(1.0, min(4.0, 900 / max(n, 1)))
    lanes = [("정답 기법", list(w["label"]))]
    extra = ""
    if pred is not None and len(pred):
        p = pred.set_index("w").reindex(w["w"])
        lanes += [("CTI 기법", list(p["pred_tech"].fillna("none"))),
                  ("정답 다음", list(w["next_tech"].fillna("none"))),
                  ("CTI 다음", list(p["pred_next"].fillna("none")))]
        sc = meta.get("scenario")
        col = f"ps_{sc}"
        if col in p:
            pts = " ".join(f"{i*px:.1f},{(1-v)*40:.1f}" for i, v in enumerate(p[col].fillna(0).values))
            extra = (f'<g transform="translate(90,{len(lanes)*18+4})"><rect width="{n*px}" height="40" fill="#fafafa" '
                     f'stroke="#ccc"/><polyline points="{pts}" fill="none" stroke="#c00" stroke-width="1.5"/></g>'
                     f'<text x="0" y="{len(lanes)*18+28}" font-size="11">P(정답 시나리오)</text>')
    hgt = len(lanes) * 18 + (50 if extra else 4)
    g = "".join(f'<text x="0" y="{i*18+12}" font-size="11">{esc(name)}</text>'
                f'<g transform="translate(90,0)">{lane_svg(v, i*18, 14, px)}</g>' for i, (name, v) in enumerate(lanes))
    steps = "".join(
        f"<tr><td>{s['i']}</td><td>{esc(KO.get(s['technique'], s['technique']))}</td>"
        f"<td>{s['t_start']-meta['t_capture_start']:.0f}–{s['t_end']-meta['t_capture_start']:.0f}s</td>"
        f"<td><code>{esc(json.dumps({k: v for k, v in s.get('attacker_log', {}).items() if k != 'open_ports'}, ensure_ascii=False))[:120]}</code></td>"
        f"<td>{'' if 'ground_truth' not in s else ('기체 상태 변화' if s['ground_truth'].get('vehicle_changed') else '변화 없음')}</td></tr>"
        for s in meta.get("steps", []))
    return (f"<details><summary><b>{esc(meta['run_id'])}</b> — {esc(meta.get('scenario'))} ({esc(meta['context'])})"
            f"</summary><p>최종 목표: {esc(meta.get('objective', ''))}</p>"
            f'<svg width="{90+n*px+10}" height="{hgt}">{g}{extra}</svg>'
            f"<table><tr><th>단계</th><th>기법</th><th>시간</th><th>공격자 도구 기록</th><th>실제 결과 (FC)</th></tr>{steps}</table></details>")


def table(df):
    return df.to_html(index=False, border=0, float_format=lambda v: f"{v:.3f}")


def main():
    parts = [f"<h1>TIFS DVD 테스트베드 — CTI / MTD 결과</h1><p>생성 {time.strftime('%Y-%m-%d %H:%M')}</p>"]
    legend = "".join(f'<span class="lg" style="background:{c}"></span>{esc(KO.get(k, k))} ' for k, c in COL.items()
                     if k not in ("none",))
    parts.append(f"<p>{legend}</p>")
    # scenarios
    rows = "".join(f"<tr><td>{esc(k)}</td><td>{esc(v['objective'])}</td><td>{' → '.join(KO[s] for s in v['steps'])}</td></tr>"
                   for k, v in SCENARIOS.items())
    parts.append(f"<h2>1. 고정 공격 시나리오</h2><table><tr><th>ID</th><th>최종 목표</th><th>단계</th></tr>{rows}</table>")
    # status
    sing = list((DATA / "cti_raw").glob("*/meta.json"))
    camp = [json.loads(p.read_text()) for p in sorted((DATA / "cti_campaigns").glob("*/meta.json"))]
    parts.append(f"<h2>2. 수집 현황</h2><p>단일 공격 run {len(sing)}개, 시나리오 run {len(camp)}개</p>")
    # classifier metrics
    rep = RES / "cti_scenario_eval" / "scenario_eval_report.json"
    if rep.exists():
        r = json.loads(rep.read_text())
        rows = []
        for proto in ("P1_aug_to_real", "P3_aug_plus_real_cv"):
            m = r.get(proto)
            if m:
                rows.append({"프로토콜": proto, "기법 macro-F1": m["tech_macroF1"],
                             "시나리오 정확도": m["scenario_acc_after_attack_start"],
                             "다음 단계 top1": m["next_top1"], "다음 단계 top2": m["next_top2"],
                             "갈래 지점 top1": m["next_top1_at_branch_points"],
                             "식별 시간 중앙값(s)": (m.get("time_to_identify_s") or {}).get("median",
                                                                                    m.get("time_to_identify_s_median"))})
        parts.append("<h2>3. CTI 분류기 (실측 시나리오 run 대상)</h2>" + table(pd.DataFrame(rows)))
        by = r.get("P3_aug_plus_real_cv", {}).get("scenario_acc_by_steps_seen", {})
        if by:
            parts.append("<p>관측한 단계 수별 시나리오 정확도 (P3): " +
                         ", ".join(f"{int(k)+1}단계 후 {v:.2f}" for k, v in by.items()) + "</p>")
    # per run timelines
    wf = DATA / "cti_windows_all.csv"
    pf = RES / "cti_scenario_eval" / "P3_predictions.csv"
    if wf.exists() and camp:
        W = pd.read_csv(wf, usecols=lambda c: c in ("run_id", "w", "label", "next_tech"))
        P = pd.read_csv(pf) if pf.exists() else None
        blocks = []
        for m in camp:
            w = W[W["run_id"] == m["run_id"]].sort_values("w")
            if len(w):
                blocks.append(run_block(m, w, None if P is None else P[P["run_id"] == m["run_id"]]))
        parts.append("<h2>4. 시나리오 run별 타임라인</h2><p>각 줄 1px≈1초. 빨간 선 = 분류기가 낸 정답 시나리오 확률.</p>"
                     + "".join(blocks))
    # reward sweep
    sw = RES / "reward_sweep.json"
    if sw.exists():
        d = json.loads(sw.read_text())
        b = pd.DataFrame([{"정책": k, "침해율": v["breach"], "L4 침해율": v["L4_breach"], "비용": v["cost"]}
                          for k, v in d["baselines"].items()])
        rr = pd.DataFrame([{"설정": k, "침해율": v["breach"][0], "L4 침해율": v["L4_breach"][0], "비용": v["cost"][0],
                            "seed": v["n_seeds"]} for k, v in sorted(d["runs"].items())])
        parts.append("<h2>5. 보상 상수 민감도 (시뮬레이터)</h2><h3>기준 정책</h3>" + table(b) + "<h3>PPO 학습 결과</h3>" + table(rr))
    # internal MTD costs
    ic = RES / "internal_mtd_costs.json"
    if ic.exists():
        parts.append("<h2>6. 내부 MTD 실측 비용</h2><pre>" + esc(ic.read_text()[:6000]) + "</pre>")
    # closed loop
    cl = sorted((DATA / "mtd_closed_loop").glob("*/meta.json")) if (DATA / "mtd_closed_loop").exists() else []
    if cl:
        segs = []
        for p in cl:
            m = json.loads(p.read_text())
            ev = m.get("mtd_log", [])
            names = sorted({k for e in ev for k in e.get("applied", {})})
            df = pd.DataFrame([{"t": e["t_rel"], "CTI 판단": e.get("cti_top"), **{n: e["applied"].get(n, 0) for n in names}}
                               for e in ev])
            segs.append(f"<details><summary>{esc(m['run_id'])} — {esc(m.get('scenario'))}</summary>{table(df)}</details>")
        parts.append("<h2>7. 폐루프 MTD (CTI 추론 → PPO → 동시 다중 MTD)</h2>" + "".join(segs))
    css = ("body{font-family:system-ui,'Malgun Gothic',sans-serif;margin:24px;max-width:1300px}table{border-collapse:"
           "collapse;font-size:12px;margin:6px 0}td,th{border-bottom:1px solid #ddd;padding:3px 8px;text-align:left}"
           "summary{cursor:pointer;margin:6px 0}.lg{display:inline-block;width:12px;height:12px;margin:0 3px 0 10px;"
           "border:1px solid #aaa}code{font-size:11px}")
    out = RES / "tifs_report.html"
    out.write_text(f"<!DOCTYPE html><html lang='ko'><head><meta charset='utf-8'><title>TIFS 결과</title>"
                   f"<style>{css}</style></head><body>{''.join(parts)}</body></html>", encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
