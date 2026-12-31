#!/usr/bin/env python3
"""End-to-end run report (static HTML, no server): what actually ran, the data, and the training.

  e2e_report.py --run /home/user/tifs/e2e/<RUN_ID> [--copy-to /mnt/c/Users/user/Desktop/tifs_view]

Sections: 실행 개요 (steps, health), 실제 실행 기록 (closed-loop runs as a step-through console: attacker commands,
CTI output, policy decision, MTD commands, result), 데이터 둘러보기 (raw packets, window rows, labels, splits,
quality checks), 학습 과정 (CTI model table, reliability, accuracy by step; PPO curves per seed, median + IQR, seed
selection), 콘솔 기록 (tail of every step's terminal transcript).  Every section degrades to a note when its inputs
do not exist yet, so the report can be built at any point of a run.  Prose in Korean, figures in English (IEEE).
"""
import argparse
import base64
import html
import io
import json
import pickle
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

plt.rcParams.update({"font.family": "serif", "font.serif": ["Times New Roman", "DejaVu Serif"], "font.size": 8,
                     "axes.linewidth": 0.6, "axes.spines.top": False, "axes.spines.right": False,
                     "xtick.major.width": 0.6, "ytick.major.width": 0.6, "legend.frameon": False,
                     "savefig.dpi": 200, "figure.dpi": 100})
INK, SEC, ACC, AMB, TEAL = "#1B2430", "#5A6472", "#1F5FA8", "#B86E00", "#2D7A68"
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\r")
esc = html.escape


def fig_png(fig):
    b = io.BytesIO()
    fig.savefig(b, format="png", bbox_inches="tight")
    plt.close(fig)
    return f'<img class="fig" src="data:image/png;base64,{base64.b64encode(b.getvalue()).decode()}">'


def note(t):
    return f'<p class="note">{esc(t)}</p>'


def table(df, max_rows=40):
    if df is None or len(df) == 0:
        return note("표에 넣을 행이 아직 없어요.")
    return df.head(max_rows).to_html(index=False, border=0, classes="tb", na_rep="–", float_format=lambda v: f"{v:.3g}")


def jload(p):
    try:
        return json.loads(Path(p).read_text())
    except Exception:  # noqa: BLE001
        return None


# ----------------------------------------------------------------------------------------- 1 overview
def sec_overview(run):
    rows = []
    for f in sorted((run / "steps").glob("*.json"), key=lambda p: (jload(p) or {}).get("start", "")):
        s = jload(f) or {}
        rows.append({"step": s.get("step"), "what": s.get("desc"), "start": (s.get("start") or "")[5:16].replace("T", " "),
                     "min": round(s.get("seconds", 0) / 60, 1), "rc": s.get("rc"), "git": s.get("git")})
    st = {c: jload(p) for c, p in ((p.stem[7:], p) for p in run.glob("status_*.json"))}
    cur = " · ".join(f"{c}: {v.get('step')} ({v.get('state')})" for c, v in st.items() if v)
    h = jload(run / "results" / "health.json")
    out = [f"<p>지금 상태: <b>{esc(cur or '시작 전')}</b></p>", table(pd.DataFrame(rows), 60)]
    if h:
        hc = pd.DataFrame([{"check": k, "result": v} for k, v in sorted(h["checks"].items())])
        out += [f"<h3>부팅 직후 상태 점검 ({esc(h['t'][:16])}, 전부 통과: {h['all_pass']})</h3>", table(hc)]
    return "\n".join(out)


# ----------------------------------------------------------------------------------------- 2 run record
def load_cmds(run):
    p = run / "logs" / "commands.jsonl"
    if not p.exists():
        return []
    out = []
    for ln in p.read_text().splitlines():
        try:
            out.append(json.loads(ln))
        except Exception:  # noqa: BLE001
            pass
    return out


def short_cmd(c):
    c = re.sub(r"docker exec (-e \S+ )*", "docker exec ", c)
    c = re.sub(r"nsenter -t \d+ -n ", "nsenter -n ", c)
    return c[:220]


def run_events(rd, cmds):
    m = jload(rd / "meta.json") or {}
    ev = []
    for s in m.get("steps") or []:
        if s.get("t_start"):
            ev.append((float(s["t_start"]), "attacker", f"step {s.get('i')}: {s.get('technique')} starts"))
        if s.get("t_end"):
            res = "achieved" if s.get("achieved") else "FAILED / stopped"
            ev.append((float(s["t_end"]), "result", f"step {s.get('i')}: {s.get('technique')} -> {res}"
                       f"   log={json.dumps(s.get('attacker_log'))[:120]}"))
    ml = m.get("mtd_log") or []
    base = None
    for w in ml:
        t = w.get("t_decision")
        if isinstance(t, (int, float)) and t > 1e9 and w.get("t_rel") is not None:
            base = t - w["t_rel"]
            break
    prev_lv = None
    for w in ml:
        t = w.get("t_decision") if isinstance(w.get("t_decision"), (int, float)) and w["t_decision"] > 1e9 else \
            (base + w.get("t_rel", 0) if base else None)
        if t is None:
            continue
        ev.append((t, "cti", f"CTI  {w.get('cti_top', '')}"))
        lv = {k: v for k, v in (w.get("level_chosen") or {}).items() if v}
        if lv != prev_lv:
            ev.append((t + 0.001, "policy", "policy -> " + (", ".join(f"{k}={v}" for k, v in lv.items()) or "all off")))
            prev_lv = lv
    for a in m.get("mtd_actions") or []:
        if a.get("t"):
            ev.append((float(a["t"]), "mtd", f"MTD {a.get('what')} {a.get('mech')} "
                       + " ".join(f"{k}={v}" for k, v in a.items() if k not in ("t", "what", "mech"))[:120]))
    if ev:
        t0, t1 = min(e[0] for e in ev) - 5, max(e[0] for e in ev) + 5
        for c in cmds:
            if t0 <= c["t"] <= t1:
                lane = "attacker_cmd" if c["who"] == "attacker" else "mtd_cmd"
                ev.append((c["t"], lane, f"$ {short_cmd(c['cmd'])}  [rc={c['rc']}, {c['dur_s']} s]"))
    ev.sort(key=lambda e: e[0])
    t0 = ev[0][0] if ev else 0
    return m, [{"t": round(e[0] - t0, 1), "lane": e[1], "text": e[2]} for e in ev]


def sec_runs(run):
    cl = sorted((run / "data" / "mtd_closed_loop").glob("*")) if (run / "data" / "mtd_closed_loop").exists() else []
    if not cl:
        return note("폐루프 run이 아직 없어요. 폐루프 단계가 끝나면 여기에 대표 run 2–3개가 들어와요."), ""
    cmds = load_cmds(run)
    metas = [(rd, jload(rd / "meta.json") or {}) for rd in cl]
    pick = []
    for want in ("blocked", "breached", "none"):
        for rd, m in metas:
            pol = rd.name.split("_flight_")[-1].split("_")[0] if "_flight_" in rd.name else ""
            ok = (want == "blocked" and m.get("objective_reached") is False and pol != "none") or \
                 (want == "breached" and m.get("objective_reached") is True) or (want == "none" and pol == "none")
            if ok and rd not in pick:
                pick.append(rd)
                break
    pick = pick[:3] or [cl[0]]
    blocks, data = [], {}
    for k, rd in enumerate(pick):
        m, ev = run_events(rd, cmds)
        key = f"r{k}"
        data[key] = ev
        res = "목표 달성(침해)" if m.get("objective_reached") else "목표 실패(방어 성공)"
        blocks.append(f"""<div class="runbox"><h3>{esc(rd.name)}</h3>
<p>정책 <b>{esc(str(m.get('policy') or rd.name.split('_flight_')[-1]))}</b> · 시나리오 {esc(str(m.get('scenario')))} ·
결과 <b>{res}</b> · 이벤트 {len(ev)}개 (공격자 명령 {sum(e['lane'] == 'attacker_cmd' for e in ev)}개,
MTD 명령 {sum(e['lane'] == 'mtd_cmd' for e in ev)}개)</p>
<div class="ctl"><button onclick="stepRun('{key}',-1)">◀ 이전</button><button onclick="stepRun('{key}',1)">다음 ▶</button>
<button onclick="playRun('{key}')">재생 / 멈춤</button><button onclick="allRun('{key}')">전부 보기</button>
<span class="pos" id="pos_{key}"></span></div>
<pre class="term" id="term_{key}"></pre></div>""")
    legend = ('<p class="legend"><span class="l-attacker">공격자 단계</span> <span class="l-attacker_cmd">공격자가 실행한 명령</span> '
              '<span class="l-cti">CTI 판단(창 1초마다)</span> <span class="l-policy">정책 결정</span> '
              '<span class="l-mtd">MTD 동작</span> <span class="l-mtd_cmd">MTD가 실행한 명령</span> <span class="l-result">단계 결과</span></p>')
    return legend + "\n".join(blocks), json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


# ----------------------------------------------------------------------------------------- 3 data
def sec_data(run):
    D, R = run / "data", run / "results"
    out = []
    # raw packets
    pc = next(iter(sorted(D.glob("cti_flows40/*/br.pcap*"))), None) or next(iter(sorted(D.glob("cti_campaigns/*/br.pcap*"))), None)
    if pc:
        # a .pcap.zst (tools/pcap_zstd.sh) is decompressed as a stream into tcpdump -r -
        r = (subprocess.run(f"zstd -dcq '{pc}' | tcpdump -nn -tt -r - -c 10", shell=True, capture_output=True, text=True)
             if pc.suffix == ".zst" else
             subprocess.run(["tcpdump", "-nn", "-tt", "-r", str(pc), "-c", "10"], capture_output=True, text=True))
        out += [f"<h3>원시 캡처 (유선 브리지, {esc(pc.parent.name)}, 처음 10개 패킷)</h3>",
                f'<pre class="term small">{esc(r.stdout or r.stderr)}</pre>']
    att = next(iter(sorted(D.glob("cti_flows40/*/attack.jsonl"))), None)
    if att:
        out += [f"<h3>공격 도구가 남긴 기록 ({esc(att.parent.name)}/attack.jsonl)</h3>",
                f'<pre class="term small">{esc(chr(10).join(att.read_text().splitlines()[:8]))}</pre>']
    W = D / "cti_windows_flows40.csv"
    if not W.exists():
        return "\n".join(out) + note("창 특징 파일이 아직 없어요(CTI 단계 전).")
    df = pd.read_csv(W, low_memory=False)
    cols = [c for c in ("run_id", "context", "w", "label", "stage", "br_pkts", "br_mav", "br_dport_n", "wifi_pkts",
                        "wifi_mav_hb_gcs") if c in df.columns]
    att_rows = df[df["label"] != "benign"].head(4) if "label" in df.columns else df.head(4)
    out += ["<h3>1초 창 특징: 예시 행</h3>", table(pd.concat([df[cols].head(4), att_rows[cols]]))]
    runs = df.groupby("run_id").agg(kind=("kind", "first"), context=("context", "first"),
                                    scenario=("scenario", "first"), windows=("w", "size")).reset_index()
    out += [f"<p>run {len(runs)}개, 창 {len(df):,}개. 수집 종류·문맥별 run 수:</p>",
            table(runs.groupby(["kind", "context"]).size().reset_index(name="runs"))]
    if "label" in df.columns:
        lab = df.groupby(["scenario", "label"]).size().unstack(fill_value=0)
        fig, ax = plt.subplots(figsize=(7.0, max(1.6, 0.16 * len(lab) + 0.8)))
        left = np.zeros(len(lab))
        cmap = plt.get_cmap("tab20")
        for j, c in enumerate(lab.columns):
            ax.barh(range(len(lab)), lab[c].values, left=left, color=cmap(j % 20), label=c, height=0.8)
            left += lab[c].values
        ax.set_yticks(range(len(lab)), lab.index, fontsize=6)
        ax.set_xlabel("1-s windows")
        ax.legend(ncol=6, fontsize=6, loc="upper center", bbox_to_anchor=(0.5, -0.12 - 0.5 / max(1, len(lab))))
        out += ["<h3>흐름(시나리오)별 라벨 분포</h3>", fig_png(fig)]
    # quality
    num = df.select_dtypes("number")
    miss = int(num.isna().sum().sum())
    dup = int(df.duplicated(["run_id", "w"]).sum())
    q = [{"check": "숫자 칸의 빈 값", "value": miss, "ok": miss == 0},
         {"check": "(run, 창) 중복 행", "value": dup, "ok": dup == 0},
         {"check": "공격 라벨이 없는 공격 run", "value": int(sum(1 for _, g in df.groupby("run_id")
                                                         if g["kind"].iloc[0] != "benign" and (g["label"] != "benign").sum() == 0)),
          "ok": None}]
    # leakage: train/test by run in every PPO fold; every run in exactly one test fold
    reps = sorted((R / "ppo").glob("main/member/cti/p0/b0.5/f*/multi_mtd_ppo_report.json"))
    if reps:
        tested, leak, sizes = {}, 0, []
        for p in reps:
            r = jload(p)["runs"]
            leak += len(set(r["train"]) & set(r["test"])) + len(set(r["val"]) & set(r["test"]))
            for x in r["test"]:
                tested[x] = tested.get(x, 0) + 1
            sizes.append({"fold": p.parent.name, "train runs": len(r["train"]), "val runs": len(r["val"]),
                          "test runs": len(r["test"]), "unit": "measured run (trajectory)"})
        q.append({"check": "PPO: 학습·검증 run이 test에 섞임", "value": leak, "ok": leak == 0})
        q.append({"check": "PPO: test에 두 번 이상 들어간 run", "value": sum(v > 1 for v in tested.values()),
                  "ok": all(v == 1 for v in tested.values())})
        out += ["<h3>학습/검증/평가 분할 (PPO, 멤버·예산 0.5·CTI, 단위 = 실측 run)</h3>", table(pd.DataFrame(sizes))]
    out += ["<h3>데이터 품질 점검</h3>", table(pd.DataFrame(q))]
    return "\n".join(out)


# ----------------------------------------------------------------------------------------- 4 training
def sec_training(run):
    R = run / "results"
    out = []
    rep = jload(R / "flow40_eval_v2" / "report.json")
    if rep:
        rows = []
        for mname, v in rep.items():
            t = v.get("temp", {}) if isinstance(v, dict) else {}
            if "final_acc" in t:
                rows.append({"model": mname, "flow id. (final)": t["final_acc"]["mean"], "sd": t["final_acc"]["sd"],
                             "window acc.": t["acc"]["mean"], "top-3": t.get("top3", {}).get("mean"),
                             "ECE": t["ece"]["mean"], "n (fold x seed)": v.get("n")})
        out += ["<h3>CTI 모델 비교 (run 단위 GroupKFold(5) × 시드, 온도 보정 후)</h3>",
                table(pd.DataFrame(rows).sort_values("flow id. (final)", ascending=False))]
        bs = rep.get("tcn_hier", {}).get("temp", {}).get("by_step") or {}
        if bs:
            ks = sorted(bs, key=int)
            fig, ax = plt.subplots(figsize=(3.4, 2.0))
            ax.bar([int(k) for k in ks], [bs[k]["acc"]["mean"] for k in ks], yerr=[bs[k]["acc"]["sd"] for k in ks],
                   color=ACC, width=0.6, error_kw={"lw": 0.6})
            ax.set_xlabel("kill-chain step reached"); ax.set_ylabel("flow-id. accuracy"); ax.set_ylim(0, 1)
            out += ["<h3>공격이 진행될수록 맞히는 비율 (계층형 TCN)</h3>", fig_png(fig)]
    raws = sorted((R / "flow40_eval_v2" / "raw").glob("f*_s*_tcn_hier.pkl"))
    if raws:
        conf, corr = [], []
        for p in raws:
            d = pickle.load(open(p, "rb"))
            for r in d.get("test", []):
                lp = np.asarray(r["lp"]); pr = np.exp(lp - lp.max(1, keepdims=True)); pr /= pr.sum(1, keepdims=True)
                conf += pr.max(1).tolist(); corr += (pr.argmax(1) == np.asarray(r["y"])).tolist()
        conf, corr = np.array(conf), np.array(corr, dtype=float)
        bins = np.linspace(0, 1, 11); idx = np.clip(np.digitize(conf, bins) - 1, 0, 9)
        xs = [(conf[idx == b].mean(), corr[idx == b].mean(), (idx == b).sum()) for b in range(10) if (idx == b).sum()]
        fig, ax = plt.subplots(figsize=(2.6, 2.4))
        ax.plot([0, 1], [0, 1], color=SEC, lw=0.6, ls="--")
        ax.plot([x[0] for x in xs], [x[1] for x in xs], "o-", color=ACC, ms=3, lw=1)
        ax.set_xlabel("confidence"); ax.set_ylabel("accuracy"); ax.set_xlim(0, 1); ax.set_ylim(0, 1)
        out += [f"<h3>보정 그림 (계층형 TCN, test 창 {len(conf):,}개, fold 밖 예측)</h3>", fig_png(fig),
                note("에폭별 학습 곡선은 이 연구의 학습 스크립트가 저장하지 않아서 싣지 못했어요(조기 종료 에폭 수만 저장).")]
    # PPO
    cell = R / "ppo" / "main" / "member" / "cti" / "p0" / "b0.5" / "f0"
    hs = sorted(cell.glob("hist_f*_s*.csv"))
    if hs:
        H = [pd.read_csv(p) for p in hs]
        keys = [("breach", "training breach (episodes)")] + \
               [(c, c.replace("lambda_", "λ ")) for c in H[0].columns if c.startswith("lambda_")][:2] + \
               [(c, c.replace("use_", "use ")) for c in H[0].columns if c.startswith("use_legit")]
        fig, axs = plt.subplots(1, len(keys), figsize=(7.0, 1.9))
        for ax, (k, lab) in zip(np.atleast_1d(axs), keys):
            n = min(len(h) for h in H)
            M = np.vstack([h[k].values[:n] for h in H])
            sm = pd.DataFrame(M.T).rolling(10, min_periods=1).mean().values.T
            q1, md, q3 = np.percentile(sm, [25, 50, 75], axis=0)
            ax.fill_between(range(n), q1, q3, color=ACC, alpha=0.2, lw=0)
            ax.plot(md, color=ACC, lw=1)
            ax.set_title(lab, fontsize=7); ax.set_xlabel("iteration")
        out += [f"<h3>PPO 학습 곡선 (멤버·예산 0.5·p=0·fold 0, 시드 {len(H)}개의 중앙값과 IQR, 10회 이동평균)</h3>", fig_png(fig)]
        r = jload(cell / "multi_mtd_ppo_report.json")
        if r:
            P = r["ppo"][list(r["ppo"])[0]]
            seeds = pd.DataFrame([{"seed": i, "val/train breach (selection)": s.get("val_greedy", s.get("train_runs_greedy") or {}).get("breach") if s.get("val_greedy") else s["train_runs_greedy"]["breach"],
                                   "held-out breach": s["greedy"]["breach"], "feasible": s["greedy"]["feasible_all"]}
                                  for i, s in enumerate(P["seeds"])])
            sel = P.get("selection", {})
            sm = P.get("selected_median", {})
            out += [f"<p>배포 시드 선택 규칙: {esc(sel.get('rule', ''))}. 후보 {sel.get('n_candidates')}개, "
                    f"중앙값과 동점 {sel.get('n_tied_with_median')}개 → <b>시드 {sm.get('seed')}</b> "
                    f"(선택 기준 침해율 {sm.get('selection_breach')}, held-out {sm.get('heldout_greedy')}).</p>", table(seeds)]
    if not out:
        return note("학습 결과가 아직 없어요.")
    return "\n".join(out)


# ----------------------------------------------------------------------------------------- 6 results
ARM_NAMES = {"no_mtd": "no MTD", "best_static": "best static", "best_threshold": "threshold",
             "ppo_nocti": "PPO (no CTI)", "ppo_cti": "CTI+PPO"}


def sec_results(run):
    R, D = run / "results", run / "data"
    out = []
    g = jload(R / "ppo_grid_stats.json")
    if g:
        cells = g["cells"]
        lv_names = {"A1": "A1 scripted", "A2": "A2 retries", "A3": "A3 best response"}
        fig, axs = plt.subplots(1, 3, figsize=(7.0, 1.9), sharey=True)
        for ax, lv in zip(axs, ("A1", "A2", "A3")):
            c = cells.get(f"member|0.5|{lv}", {}).get("arms", {})
            arms = [a for a in ARM_NAMES if a in c]
            for y, a in enumerate(arms):
                v, (lo, hi) = c[a]["breach"], c[a]["ci95_cluster"]
                col = ACC if a == "ppo_cti" else SEC
                ax.plot([lo, hi], [y, y], color=col, lw=1.2, solid_capstyle="round")
                ax.plot([v], [y], "o", color=col, ms=4.5, mec="white", mew=0.8)
            ax.set_yticks(range(len(arms)), [ARM_NAMES[a] for a in arms])
            ax.set_xlim(-0.02, 1.02); ax.set_xlabel("breach rate"); ax.invert_yaxis()
            n = c.get("ppo_cti", {})
            ax.set_title(f"{lv_names[lv]} ({n.get('n_trajectories', '?')} traj.)", fontsize=7)
        out += ["<h3>공격자 수준별 침해율 (멤버·예산 0.5·p=0, 5겹 합침, 점 = 침해율, 선 = 궤적 클러스터 부트스트랩 95% CI)</h3>",
                fig_png(fig)]
        rows = []
        for k, c in cells.items():
            s_, b_, lv = k.split("|")
            for nm, t in c["comparisons"].items():
                rows.append({"standing": s_, "budget": float(b_), "attacker": lv,
                             "CTI+PPO vs": ARM_NAMES[nm.replace("cti_ppo_vs_", "")], "diff": t["diff"],
                             "95% CI (cluster)": f"[{t['ci95_cluster'][0]:.3f}, {t['ci95_cluster'][1]:.3f}]",
                             "test": t["test"].split(" (")[0], "p": t["p"], "p (Holm)": t.get("p_holm"),
                             "traj. Wilcoxon p": t.get("wilcoxon_traj_p"), "folds": len(t["folds"])})
        df = pd.DataFrame(rows)
        main = df[(df["standing"] == "member") & (df["budget"] == 0.5)]
        out += ["<h3>주 비교 (Holm 보정 9개 검정: 멤버·예산 0.5 × A1/A2/A3 × 기준 3개)</h3>", table(main),
                note("차이 = CTI+PPO − 기준, 음수면 CTI+PPO가 덜 뚫렸어요. A1·A2는 같은 궤적·같은 난수 표의 짝 비교(정확 McNemar), "
                     "A3는 정책마다 다른 시나리오를 평가해서 짝이 없어 Fisher 정확 검정이에요. Holm은 사전 등록에 없던 것을 "
                     "더한 거예요(더 보수적인 쪽). 클러스터 CI가 0을 포함하면 순위를 주장하지 않아요."),
                "<details><summary>나머지 칸 전부 (보정 안 한 보조 결과)</summary>",
                table(df[~df.index.isin(main.index)], 200), "</details>"]
        sd = pd.DataFrame([{"standing": k.split("|")[0], "arm": "CTI+PPO" if k.split("|")[1] == "cti" else "PPO (no CTI)",
                            "budget": k.split("|")[2], "seeds": v["n_seeds"], "median": v["median"],
                            "IQR": f"[{v['iqr'][0]:.3f}, {v['iqr'][1]:.3f}]",
                            "feasible (val.)": v["feasible_share_validation"],
                            "folds without policy": ", ".join(v["folds_no_selected_policy"]) or "–"}
                           for k, v in g["seeds"].items()])
        out += ["<h3>시드 분산 (held-out 결정적 정책, A1, 모든 겹의 모든 시드)</h3>", table(sd, 40)]
    else:
        out.append(note("PPO 통계 파일(results/ppo_grid_stats.json)이 아직 없어요."))
    rows = []
    for m in sorted((D / "mtd_closed_loop").glob("*/meta.json")):
        j = jload(m) or {}
        if not j.get("valid_run", True):
            continue
        rep = re.search(r"_r(\d+)$", m.parent.name)
        rows.append({"scenario": j.get("scenario"), "arm": j.get("policy"), "rep": int(rep.group(1)) if rep else 0,
                     "breached": bool(j.get("objective_reached")), "MTD actions": len(j.get("mtd_actions", []))})
    if rows:
        cl = pd.DataFrame(rows)
        piv = cl.groupby(["scenario", "arm"]).agg(breached=("breached", "sum"), runs=("breached", "size"),
                                                  mtd_actions=("MTD actions", "mean")).reset_index()
        piv["breached / runs"] = piv["breached"].astype(str) + " / " + piv["runs"].astype(str)
        tot = cl.groupby("arm").agg(breached=("breached", "sum"), runs=("breached", "size")).reset_index()
        tot["breached / runs"] = tot["breached"].astype(str) + " / " + tot["runs"].astype(str)
        out += ["<h3>폐루프 결과 (실제 테스트베드, 시나리오 × 정책 팔 × 반복)</h3>",
                table(piv[["scenario", "arm", "breached / runs", "mtd_actions"]], 40), "<p>팔별 합계:</p>",
                table(tot[["arm", "breached / runs"]]),
                note("PPO 팔은 멤버·예산 0.5·fold 0에서 등록 규칙으로 고른 정책 하나, 고정·임계값 팔은 같은 fold에서 고른 "
                     "예산 내 벡터예요(고정: MAVLink 포트 호핑 0.75 + 웹 포트 호핑 0.5, 임계값: MAVLink 포트 호핑 1.0, CTI 경보 2창 뒤 켜고 유지).")]
    st = jload(R / "closed_loop_stats.json")
    if st and st.get("pairwise", {}).get("reached"):
        pw = pd.DataFrame([{"pair": k.replace("|", " vs "), "diff (first − second)": v["diff_mean"], "test": v["test"],
                            "p": v["p"], "p (Holm)": v.get("p_holm"), "blocks": v["n"]}
                           for k, v in st["pairwise"]["reached"].items()])
        om = st.get("omnibus", {}).get("reached", {})
        out += [f"<h3>폐루프 짝 검정 (블록 = 시나리오 × 반복, 완전한 블록 {st.get('n_blocks_complete')}개)</h3>",
                f"<p>전체: {esc(str(om.get('test')))} Q = {om.get('Q', float('nan')):.2f}, p = {om.get('p', float('nan')):.2g}.</p>",
                table(pw),
                note("블록이 12개라서 MTD 팔끼리의 차이(0–2건)는 검정력이 없어요. MTD 대 무방어 차이만 유의해요.")]
    return "\n".join(out)


# ----------------------------------------------------------------------------------------- 5 console
def sec_console(run):
    out = []
    for f in sorted((run / "steps").glob("*.json"), key=lambda p: (jload(p) or {}).get("start", "")):
        s = jload(f) or {}
        log = run / "console" / f"{s.get('step')}.log"
        txt = ANSI.sub("", log.read_text(errors="replace")) if log.exists() else ""
        lines = [ln for ln in txt.splitlines() if ln.strip() and not ln.startswith("Script ")]
        out.append(f"<details><summary><b>{esc(str(s.get('step')))}</b> — {esc(str(s.get('desc')))} "
                   f"({round(s.get('seconds', 0) / 60, 1)}분, rc={s.get('rc')}, 줄 {len(lines)}개)</summary>"
                   f'<pre class="term small">{esc(chr(10).join(lines[-40:]))}</pre>'
                   f"<p class='note'>전체 녹화: console/{esc(str(s.get('step')))}.log · 재생: "
                   f"scriptreplay -t {esc(str(s.get('step')))}.timing {esc(str(s.get('step')))}.log</p></details>")
    return "\n".join(out) or note("아직 끝난 단계가 없어요.")


CSS = """
body{font-family:RBody,'Noto Sans KR',sans-serif;color:#1B2430;max-width:1080px;margin:0 auto;padding:28px 22px 80px;
font-size:16px;line-height:1.65;background:#fff}
h1{font-family:RSerif,'Noto Serif KR',serif;font-size:30px;margin:0 0 6px}
h2{font-family:RSerif,'Noto Serif KR',serif;font-size:23px;margin:46px 0 8px;border-top:1px solid #DDE1E6;padding-top:22px}
h3{font-size:16px;margin:22px 0 6px}
.lead{color:#5A6472} .note{color:#5A6472;font-size:14px}
.tb{border-collapse:collapse;font-size:13px;margin:6px 0 12px}.tb th,.tb td{border-bottom:1px solid #E6E9ED;padding:3px 9px;text-align:left}
.tb th{color:#5A6472;font-weight:600}
.fig{max-width:100%;margin:6px 0}
.term{background:#0F1720;color:#D7DEE6;font-family:'Cascadia Mono',Consolas,monospace;font-size:12.5px;line-height:1.5;
padding:12px 14px;border-radius:6px;overflow-x:auto;white-space:pre;max-height:460px;overflow-y:auto}
.term.small{font-size:11.5px}
.runbox{border:1px solid #DDE1E6;border-radius:8px;padding:6px 16px 14px;margin:14px 0}
.ctl button{font:inherit;font-size:13px;margin-right:6px;padding:3px 10px;border:1px solid #C9CFD6;background:#F6F7F9;border-radius:5px;cursor:pointer}
.pos{color:#5A6472;font-size:13px}
.legend span{display:inline-block;font-size:12.5px;margin-right:12px;padding-left:12px;position:relative}
.legend span:before{content:'';position:absolute;left:0;top:6px;width:8px;height:8px;border-radius:2px}
.l-attacker:before,.e-attacker{color:#F2A65A}.l-attacker:before{background:#F2A65A}
.l-attacker_cmd:before{background:#E06C75}.e-attacker_cmd{color:#E06C75}
.l-cti:before{background:#7FA7D9}.e-cti{color:#7FA7D9}
.l-policy:before{background:#C3A6F2}.e-policy{color:#C3A6F2}
.l-mtd:before{background:#5FC1A8}.e-mtd{color:#5FC1A8}
.l-mtd_cmd:before{background:#9ED8C6}.e-mtd_cmd{color:#9ED8C6}
.l-result:before{background:#F5F5F5;border:1px solid #999}.e-result{color:#FFFFFF;font-weight:700}
.cur{background:#26384D}
details{margin:6px 0} summary{cursor:pointer}
nav{position:sticky;top:0;background:#fff;padding:8px 0;border-bottom:1px solid #E6E9ED;font-size:14px;z-index:2}
nav a{margin-right:14px;color:#1F5FA8;text-decoration:none}
"""

JS = """
const RUNS = __DATA__; const POS = {}; const TIM = {};
function render(k){const ev = RUNS[k]; const n = POS[k]; const el = document.getElementById('term_'+k);
 el.innerHTML = ev.slice(0, n).map((e,i)=>`<span class="e-${e.lane}${i===n-1?' cur':''}">${String(e.t).padStart(7)} s  ${e.text.replace(/&/g,'&amp;').replace(/</g,'&lt;')}</span>`).join('\\n');
 el.scrollTop = el.scrollHeight; document.getElementById('pos_'+k).textContent = `${n} / ${ev.length}`;}
function stepRun(k,d){POS[k]=Math.max(1,Math.min(RUNS[k].length,(POS[k]||1)+d)); render(k);}
function allRun(k){POS[k]=RUNS[k].length; render(k);}
function playRun(k){ if(TIM[k]){clearInterval(TIM[k]);TIM[k]=null;return;}
 TIM[k]=setInterval(()=>{ if((POS[k]||0)>=RUNS[k].length){clearInterval(TIM[k]);TIM[k]=null;return;} stepRun(k,1);},350);}
for (const k in RUNS){POS[k]=Math.min(12,RUNS[k].length); render(k);}
"""


def build(run):
    run = Path(run)
    runs_html, runs_data = sec_runs(run)
    parts = [("s1", "1. 실행 개요", "부팅부터 보고서까지 각 단계가 언제, 얼마나, 어떤 코드 버전으로 돌았는지예요.", sec_overview(run)),
             ("s2", "2. 실제 실행 기록", "폐루프 run 하나를 1초 단위로 따라가요. 공격자가 친 명령, CTI가 본 것, 정책이 고른 것, "
              "MTD가 실제로 실행한 명령(iptables/nsenter), 그리고 결과가 시간순으로 나와요. ▶로 한 줄씩 넘기거나 재생하세요.", runs_html),
             ("s3", "3. 데이터 둘러보기", "원시 패킷 → 공격 도구 기록 → 1초 창 특징 → 라벨 → 분할 순서로 데이터가 어떻게 생겼는지 보여줘요.", sec_data(run)),
             ("s4", "4. 학습 과정", "CTI 모델과 PPO 정책이 어떻게 학습되었고, 배포할 시드를 어떤 규칙으로 골랐는지예요.", sec_training(run)),
             ("s6", "5. 결과", "시뮬레이터 PPO 격자의 통계(클러스터 CI, McNemar, Holm)와 실제 테스트베드 폐루프 결과예요.", sec_results(run)),
             ("s5", "6. 콘솔 기록", "각 단계의 터미널 출력 끝부분이에요. 전체는 녹화 파일로 다시 볼 수 있어요.", sec_console(run))]
    nav = "".join(f'<a href="#{i}">{esc(t)}</a>' for i, t, _, _ in parts)
    body = "".join(f'<h2 id="{i}">{esc(t)}</h2><p class="lead">{esc(lead)}</p>{h}' for i, t, lead, h in parts)
    doc = (f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,'
           f'initial-scale=1"><title>End-to-end run {esc(run.name)}</title><style>{CSS}</style></head><body>'
           f'<h1>부팅부터 다시 돌린 전체 실행: {esc(run.name)}</h1><p class="lead">이 페이지는 실행 폴더 '
           f'{esc(str(run))}의 기록 파일만 읽어서 만들어요. 서버 없이 열려요.</p><nav>{nav}</nav>{body}'
           f'<script>{JS.replace("__DATA__", runs_data or "{}")}</script></body></html>')
    try:
        sys.path.insert(0, str(Path(__file__).parent))
        from build_dashboard import embedded_fonts
        doc = doc.replace("<style>", "<style>" + embedded_fonts(doc), 1)   # returns the @font-face CSS only
    except Exception as e:  # noqa: BLE001
        print("fonts not embedded:", e)
    return doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--copy-to", default="/mnt/c/Users/user/Desktop/tifs_view")
    x = ap.parse_args()
    doc = build(x.run)
    out = Path(x.run) / "report.html"
    out.write_text(doc)
    print("wrote", out, f"{len(doc) / 1e6:.1f} MB")
    if x.copy_to and Path(x.copy_to).exists():
        dst = Path(x.copy_to) / f"{Path(x.run).name}.html"
        shutil.copy(out, dst)
        print("copied", dst)


if __name__ == "__main__":
    main()
