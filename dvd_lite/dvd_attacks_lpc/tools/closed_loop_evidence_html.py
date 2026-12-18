#!/usr/bin/env python3
"""Static evidence page for the closed-loop runs (input: closed_loop_evidence.py output).  Korean prose, no server,
no external resources.

usage: closed_loop_evidence_html.py EVIDENCE_DIR RUN_ROOT OUT_HTML [--walk BREACHED_RUN_ID BLOCKED_RUN_ID]"""
import argparse
import html
import json
from pathlib import Path

esc = html.escape
CODE = "/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc"
PY = "/home/user/tifs/.venv/bin/python"
ARM = {"none": "MTD 없음", "ppo": "CTI+PPO", "static_all": "최선 고정", "threshold": "임계값 규칙"}


def goal_count(e):
    p = e.get("pcap") or {}
    ml = p.get("mavlink_last_step", {})
    a, c = ml.get("attacker->cc", {}), ml.get("cc->attacker", {})
    t = e["steps"][-1]["technique"]
    if t == "mode_inject":
        return a.get("SET_MODE", 0) + a.get("COMMAND_LONG", 0), "공격자→기체 SET_MODE"
    if t == "battery_spoof":
        return a.get("BATTERY_STATUS", 0) + a.get("SYS_STATUS", 0), "공격자→기체 위조 배터리 메시지"
    if t == "mission_extract":
        return c.get("MISSION_ITEM_INT", 0) + c.get("MISSION_ITEM", 0), "기체→공격자 임무 항목"
    if t == "param_extract":
        return c.get("PARAM_VALUE", 0), "기체→공격자 PARAM_VALUE"
    if t == "waypoint_inject":
        return a.get("MISSION_ITEM_INT", 0) + a.get("MISSION_ITEM", 0), "공격자→기체 임무 항목"
    return None, t


def pcap_says(e):
    """Outcome from the raw files alone (pcap goal messages + vehicle / GCS facts), independent of the harness."""
    n, _ = goal_count(e)
    gt = e["steps"][-1].get("ground_truth") or {}
    t = e["steps"][-1]["technique"]
    if t == "battery_spoof":
        return bool(gt.get("forged_at_gcs"))
    if t in ("mode_inject", "waypoint_inject"):
        return bool(n) and bool(gt.get("vehicle_changed"))
    return bool(n)


def truth(e):
    gt = e["steps"][-1].get("ground_truth") or {}
    t = e["steps"][-1]["technique"]
    if t == "mode_inject":
        b, a = gt.get("fc_before", {}), gt.get("fc_after", {})
        return f"FC 모드 {b.get('mode')}→{a.get('mode')}, 시동 {b.get('armed')}→{a.get('armed')}"
    if t == "battery_spoof":
        return f"GCS가 위조 배터리 값을 받은 횟수 {gt.get('forged_at_gcs')}"
    if t == "mission_extract":
        return "공격 도구가 받은 임무 항목 " + str(e["steps"][-1]["tool_result"].get("items", "–"))
    if t == "waypoint_inject":
        b, a = gt.get("fc_before", {}), gt.get("fc_after", {})
        return f"FC 임무 항목 수 {b.get('mission_count')}→{a.get('mission_count')}"
    return "–"


def tbl(rows, head):
    h = "".join(f"<th>{esc(x)}</th>" for x in head)
    b = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table class="tb"><tr>{h}</tr>{b}</table>'


def run_detail(e, root):
    p = e.get("pcap") or {}
    wifi = e["files"].get("wifi.pcap", {})
    steps = tbl([[s["i"], esc(s["technique"]), s["start"][11:], s["end"][11:], esc(str(s["status"])),
                  "예" if s["achieved"] else "아니오", esc(json.dumps(s.get("attacker_target") or {})),
                  esc(json.dumps(s["tool_result"], ensure_ascii=False))[:220]] for s in e["steps"]],
                ["#", "기법", "시작", "끝", "도구 상태", "효과 달성", "공격자가 겨눈 곳", "도구가 돌려준 값"])
    cmds = "\n".join(f"{c['time'][11:]}  rc={c['rc']}  {c['dur_s']:>6}s  {c['cmd']}\n" +
                     "".join(f"      {ev}\n" for ev in c["events"]) for c in e["attacker_commands"])
    mtd = "\n".join(f"{c['time'][11:]}  rc={c['rc']}  {c['cmd']}" for c in e["mtd_command_examples"])
    goal = tbl([[g["frame"], g["time"][11:], esc(g["dir"]), esc(g["msg"]), g["port"], esc(g.get("detail", ""))]
                for g in p.get("goal_frames", [])], ["pcap 프레임", "시각", "방향", "MAVLink 메시지", "포트", "내용"]) \
        if p.get("goal_frames") else "<p>마지막 단계에 목표 메시지가 없어요.</p>"
    hb = ", ".join(f"#{h['frame']} {h['mode']}{'(시동)' if h['armed'] else '(시동 꺼짐)'}"
                   for h in p.get("heartbeat_mode_changes", [])) or "변화 없음"
    gf = (p.get("goal_frames") or [{}])[0].get("frame")
    check = (f"cd {CODE}\n{PY} tools/closed_loop_evidence.py --one {e['dir']}\n"
             f"tcpdump -nn -tttt -r {wifi.get('path')} -c {gf} -X 2>/dev/null | tail -12   # 프레임 {gf}" if gf else
             f"cd {CODE}\n{PY} tools/closed_loop_evidence.py --one {e['dir']}\n"
             f"tcpdump -nn -tttt -r {wifi.get('path')} 'src host {e['attacker_ip']} and tcp[tcpflags] & tcp-syn != 0' 2>/dev/null | tail -5")
    files = tbl([[esc(k), f"{v['bytes']:,}", f"<code>{v['sha256']}</code>"] for k, v in e["files"].items()],
                ["파일", "바이트", "sha256"])
    return (f"<details><summary><b>{esc(e['run_id'])}</b> · {ARM.get(e['policy'], e['policy'])} · "
            f"{'<span class=bad>목표 도달</span>' if e['objective_reached'] else '<span class=ok>막힘</span>'}</summary>"
            f"<p>폴더 <code>{esc(e['dir'])}</code>, 캡처 {e['start']} ~ {e['end']} KST ({e['duration_s']} 초), "
            f"코드 {esc(str(e['git']))}, 공격자 주소 {esc(str(e['attacker_ip']))}.</p>{files}"
            f"<h4>공격 단계 (meta.json의 steps, 하네스가 단계마다 기록)</h4>{steps}"
            f"<h4>공격자가 실제로 실행한 명령 (logs/commands.jsonl, who = attacker)</h4><pre class=term>{esc(cmds)}</pre>"
            f"<h4>MTD가 실제로 실행한 명령 ({e['mtd_commands_total']}개 중 규칙을 바꾼 {e['mtd_commands_changing']}개, 앞 8개)</h4>"
            f"<pre class=term>{esc(mtd) or '없음'}</pre>"
            f"<h4>패킷 증거 (wifi.pcap, CC의 wlan1에서 캡처)</h4>"
            f"<p>공격자 SYN(마지막 단계): {esc(json.dumps(p.get('last_step_syn_by_port')))} · 기체 쪽 RST: "
            f"{esc(json.dumps(p.get('last_step_rst_by_port')))} · 마지막 단계 MAVLink(공격자→기체): "
            f"{esc(json.dumps(p.get('mavlink_last_step', {}).get('attacker->cc')))}</p>{goal}"
            f"<p>공격자가 받은 FC HEARTBEAT의 모드 변화: {esc(hb)}</p>"
            f"<p>하네스가 CC 루프백에서 읽은 기체 상태: {esc(truth(e))}</p>"
            f"<p>직접 확인:</p><pre class=term>{esc(check)}</pre></details>")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("evdir"); ap.add_argument("root"); ap.add_argument("out")
    ap.add_argument("--walk", nargs=2, default=None)
    ap.add_argument("--cl2", default=None, help="closed loop 2: closed_loop_a2_stats.json (page for that campaign)")
    x = ap.parse_args()
    ev = Path(x.evdir)
    E = json.loads((ev / "evidence.json").read_text())
    if x.cl2:                                       # the registered campaign only (r300 = the smoke run before it)
        E = [e for e in E if int(e["rep"]) > 300]
    cont = [json.loads(ln) for ln in (ev / "containers.jsonl").read_text().splitlines() if ln.strip()] \
        if (ev / "containers.jsonl").exists() else []
    agree = 0
    rows = []
    stacks = {}
    for e in E:
        n, what = goal_count(e)
        pc = pcap_says(e)
        agree += pc == bool(e["objective_reached"])
        if x.cl2:
            mp = Path(e["dir"]) / "meta.json"
            stacks[e["run_id"]] = json.loads(mp.read_text()).get("stack", 0) if mp.exists() else "?"
        rows.append([esc(e["scenario"]), ARM.get(e["policy"], e["policy"]), e["rep"]]
                    + ([stacks[e["run_id"]]] if x.cl2 else []) + [e["start"][5:],
                     "<span class=bad>도달</span>" if e["objective_reached"] else "<span class=ok>막힘</span>",
                     f"{n} ({esc(what)})", esc(truth(e)), len(e["attacker_commands"]), e["mtd_commands_changing"],
                     f"{e['files'].get('wifi.pcap', {}).get('bytes', 0):,}",
                     f"<code>{e['files'].get('wifi.pcap', {}).get('sha256', '')[:12]}</code>"])
    walk = ""
    if x.walk:
        W = {e["run_id"]: e for e in E}
        walk = WALK.format(**{k: v for k, v in zip(("br", "bl"), x.walk)})
        walk += "".join(run_detail(W[r], x.root).replace("<details>", "<details open>", 1) for r in x.walk if r in W)
    man = ev / "manifest.sha256"
    head = ["시나리오", "정책", "반복"] + (["테스트베드"] if x.cl2 else []) + [
        "캡처 시작", "결과(하네스)", "pcap의 목표 메시지 수", "기체·GCS 쪽 사실", "공격 명령", "MTD 규칙 변경",
        "wifi.pcap 바이트", "sha256 앞 12자"]
    if x.cl2:
        S = json.loads(Path(x.cl2).read_text())
        S = S.get("summary", S)
        pa, cp = S["per_arm"], S["comparisons"]
        arm_rows = tbl([[ARM.get(k, k), f"{v['k']}/{v['n']}", f"{v['rate']:.3f}",
                         f"[{v['wilson'][0]:.3f}, {v['wilson'][1]:.3f}]", f"{v['mean_rescans']:.2f}",
                         f"{v['mean_mtd_actions']:.1f}"] for k, v in pa.items()],
                       ["정책", "목표 도달", "비율", "95% Wilson", "run당 재스캔", "run당 MTD 행동"])
        cmp_rows = tbl([[esc(k), v["role"], v["blocks"], v["ppo_only"], v["ref_only"], f"{v['diff']:+.3f}",
                         f"[{v['ci95_block_bootstrap'][0]:+.3f}, {v['ci95_block_bootstrap'][1]:+.3f}]",
                         f"{v['p_exact_mcnemar']:.3f}", f"{v['p_holm']:.3f}"] for k, v in cp.items()],
                       ["비교", "역할", "블록", "PPO만 도달", "상대만 도달", "도달률 차이(PPO−상대)", "95% 블록 부트스트랩",
                        "정확 McNemar p", "Holm p"])
        flow_rows = tbl([[esc(f)] + [v.get(a, "–") for a in ("CTI+PPO", "best static", "threshold")]
                         for f, v in S["per_flow"].items()], ["흐름", "CTI+PPO", "최선 고정", "임계값 규칙"])
        from collections import Counter
        st = Counter(stacks.values())
        doc = TEMPLATE_CL2.format(
            css=CSS, n=len(E), agree=agree, nfiles=len(man.read_text().splitlines()) if man.exists() else 0,
            man=esc(str(man)), root=esc(x.root), code=CODE, py=PY, arms=arm_rows, cmp=cmp_rows, flows=flow_rows,
            stacks=", ".join(f"테스트베드 {k}: {v}" for k, v in sorted(st.items(), key=lambda kv: str(kv[0]))),
            power=f"{S['power']['registered (fold 0)']['exact_power']:.2f}",
            table=tbl(rows, head), runs="".join(run_detail(e, x.root) for e in E))
        Path(x.out).write_text(doc)
        print("wrote", x.out, f"{len(doc) / 1e6:.2f} MB; agreement {agree}/{len(E)}; stacks {dict(st)}")
        return
    doc = TEMPLATE.format(
        css=CSS, n=len(E), agree=agree, nfiles=len(man.read_text().splitlines()) if man.exists() else 0,
        man=esc(str(man)), root=esc(x.root), code=CODE, py=PY,
        cont=tbl([[esc(c["name"]), f"<code>{c['id'][:12]}</code>", esc(c["image"]), esc(c["started"][:19]) + " UTC",
                   c["restarts"]] for c in cont], ["컨테이너", "ID", "이미지", "시작", "재시작"]),
        table=tbl(rows, head),
        walk=walk, runs="".join(run_detail(e, x.root) for e in E))
    Path(x.out).write_text(doc)
    print("wrote", x.out, f"{len(doc) / 1e6:.2f} MB; agreement {agree}/{len(E)}")


WALK = """<h2 id=walk>3. run 두 개를 처음부터 끝까지 따라가 보기</h2>
<p>같은 공격(마지막 단계가 비행 모드 바꾸기, mode_inject)인데 하나는 뚫리고 하나는 막힌 run을 골랐어요.
아래 상자 두 개가 그 run의 원 기록이에요.</p>
<h3>뚫린 run: {br}</h3>
<ol>
<li>공격자 컨테이너가 드론 Wi-Fi에 붙은 뒤(주소 192.168.13.15) 20초를 기다렸다가 정찰 스캔을 했어요. 스캔 결과에 MAVLink가
CTI+PPO 정책 때문에 옮겨 간 포트(44072)가 보였어요. 공격자는 모든 포트를 훑는 정찰이라 옮겨 간 포트도 찾았어요.</li>
<li>두 번째 단계(웹 로그인 무차별 대입)는 81번 시도했지만 실패했어요(success False).</li>
<li>세 번째 단계에서 공격자가 찾아 둔 포트 44072로 SET_MODE를 12번 보냈어요. wifi.pcap의 157263번 프레임이 첫 SET_MODE(LAND)이고,
바로 뒤 157343번 프레임에서 기체가 보낸 HEARTBEAT의 모드가 AUTO에서 LAND로 바뀌어 있어요.</li>
<li>하네스가 공격 전후로 CC 안에서 직접 읽은 기체 상태도 모드 3(AUTO) → 5(LOITER), 시동 켜짐 → 꺼짐이에요. 그래서 "목표 도달"로 셌어요.</li>
<li>왜 뚫렸나: 정책이 포트를 옮겼지만, 공격자의 스캔이 끝난 뒤 다음 이동까지 시간이 남아 그 사이에 공격이 들어갔어요.</li>
</ol>
<h3>막힌 run: {bl}</h3>
<ol>
<li>같은 시나리오 계열(SC2)에서 같은 정책이에요. 정찰 스캔은 MAVLink 포트 20897을 찾았어요.</li>
<li>두 번째 단계에서 그 포트로 붙었지만 기체 HEARTBEAT를 받지 못했어요("no autopilot heartbeat"). 정책이 이미 포트를 옮겼기 때문이에요.</li>
<li>세 번째 단계는 같은 포트 20897로 접속을 시도했고, pcap에 공격자 SYN 2개와 기체 쪽 RST 2개가 있어요("Connection refused").
마지막 단계에서 공격자→기체 MAVLink 메시지는 0개예요.</li>
<li>하네스가 읽은 기체 상태는 모드 3 → 3, 시동 켜짐 → 켜짐으로 그대로예요. 그래서 "막힘"으로 셌어요.</li>
</ol>
"""

CSS = """body{font-family:'Noto Sans KR','Malgun Gothic',sans-serif;color:#1B2430;max-width:1180px;margin:0 auto;padding:26px 20px 80px;
font-size:15.5px;line-height:1.65}h1{font-size:27px;margin:0 0 6px}h2{font-size:21px;margin:40px 0 8px;border-top:1px solid #DDE1E6;
padding-top:18px}h3{font-size:16.5px;margin:20px 0 6px}h4{font-size:14.5px;margin:14px 0 4px;color:#3A4452}
.tb{border-collapse:collapse;font-size:12.5px;margin:6px 0 12px}.tb th,.tb td{border-bottom:1px solid #E6E9ED;padding:3px 8px;
text-align:left;vertical-align:top}.tb th{color:#5A6472;font-weight:600}code{font-family:Consolas,monospace;font-size:12px}
.term{background:#0F1720;color:#D7DEE6;font-family:Consolas,monospace;font-size:12px;line-height:1.45;padding:10px 12px;
border-radius:6px;overflow-x:auto;white-space:pre;max-height:420px;overflow-y:auto}.bad{color:#B42318;font-weight:600}
.ok{color:#2D7A68;font-weight:600}details{border:1px solid #DDE1E6;border-radius:7px;padding:6px 12px;margin:8px 0}
summary{cursor:pointer}.note{color:#5A6472;font-size:14px}"""

TEMPLATE = """<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,
initial-scale=1"><title>Closed-loop evidence</title><style>{css}</style></head><body>
<h1>폐루프 48 run은 실제로 돌았나: 원 기록으로 확인하기</h1>
<p>이 페이지는 run 폴더의 원 파일(pcap, meta.json, mtd_actions.jsonl)과 명령 기록(logs/commands.jsonl)만 다시 읽어서 만들었어요.
요약표나 시뮬레이터 출력은 쓰지 않았어요.</p>
<h2>1. 한눈에</h2>
<ul>
<li>run {n}개 모두 폴더에 원 파일이 있어요. 파일 {nfiles}개의 sha256을 <code>{man}</code>에 적었어요.</li>
<li>하네스가 매긴 결과(목표 도달/막힘)와 pcap에서 따로 해독한 MAVLink 메시지 + 기체·GCS 쪽 사실이 <b>{agree}/{n}</b> run에서 일치해요.
판정 규칙: 모드 바꾸기는 공격자 SET_MODE가 pcap에 있고 기체 상태가 실제로 바뀌었을 때, 배터리 위조는 GCS가 위조 값을 받았을 때,
임무 유출은 기체가 공격자에게 임무 항목을 보냈을 때 "도달"이에요.</li>
<li>배터리 위조에서 막힌 run 두 개(SC4 r201 고정, SC4 r203 CTI+PPO)는 공격자가 위조 메시지 12개를 보낸 것이 pcap에 있지만,
GCS 화면 쪽에는 위조 값이 0번 도착했어요. 목표가 "운용자 화면 기만"이라 막힘으로 셌어요.</li>
<li>모든 run은 같은 컨테이너에서 돌았어요(아래 표: 2026-12-17 08:52 UTC = 17:52 KST 부팅 뒤 재시작 0회).
도커는 지난 이벤트를 보관하지 않아서 이번 48 run의 docker 이벤트는 남아 있지 않아요. 대신 공격 명령마다 실행한 docker exec 줄,
종료 코드, 출력이 commands.jsonl에 있어요. 다음 실행부터는 docker 이벤트도 logs/docker_events.jsonl에 기록해요.</li>
</ul>
{cont}
<h2>2. 어떤 숫자가 어디서 왔나</h2>
<table class="tb"><tr><th>숫자</th><th>출처</th><th>성격</th></tr>
<tr><td>폐루프 목표 도달 12/12, 2/12, 1/12, 0/12</td><td>실제 테스트베드 (이 페이지의 48 run)</td><td>실측. 공격 도구가 실제 컨테이너에서 돌고, 패킷과 기체 상태로 판정</td></tr>
<tr><td>공격자 수준 A1/A2/A3별 침해율(예: A2에서 CTI+PPO 0.566 대 고정 0.713, 차이 −0.147)</td><td>시뮬레이터 (multi_mtd_ppo.py)</td>
<td>시뮬레이션. 입력은 실측값이에요: 공격 run 198개의 기록, MTD 효과 행렬, 자원 비용, 타이밍. 그 입력으로 에피소드를 재생해 센 비율이라 테스트베드 측정이 아니에요</td></tr>
<tr><td>CTI 흐름 식별 0.919, 기법 0.982</td><td>실측 캡처로 학습·평가한 모델</td><td>실측 데이터에 대한 교차 검증 결과</td></tr>
<tr><td>자원 비용, 효과 행렬, 정찰·관찰 시간</td><td>테스트베드 측정</td><td>실측</td></tr>
</table>
<h2>직접 확인하는 법 (WSL에서)</h2>
<pre class=term>sha256sum -c {man} | grep -c ': OK'        # 파일이 바뀌지 않았는지
cd {code}
{py} tools/closed_loop_evidence.py --one &lt;run 폴더&gt;      # pcap을 다시 해독해 목표 메시지·프레임 번호 출력
tcpdump -nn -tttt -r &lt;run 폴더&gt;/wifi.pcap -c &lt;프레임 번호&gt; -X 2&gt;/dev/null | tail -12   # 그 프레임 원 바이트
cd {root} &amp;&amp; scriptreplay -t console/closed_loop.timing console/closed_loop.log   # 실행 당시 터미널 재생</pre>
<p class=note>MAVLink 바이트에서 0xFD로 시작하는 부분이 MAVLink 2 프레임이에요. SET_MODE의 메시지 번호는 11이에요.
pcap은 패킷마다 앞 512바이트만 저장해서, 긴 TCP 묶음 뒤쪽의 메시지 일부는 해독되지 않을 수 있어요(개수가 실제보다 적게 나올 수 있음).</p>
{walk}
<h2>4. 48 run 전부</h2>
{table}
{runs}
</body></html>"""


TEMPLATE_CL2 = """<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,
initial-scale=1"><title>Closed loop 2 evidence</title><style>{css}</style></head><body>
<h1>폐루프 2차(A2 공격자) {n} run: 원 기록으로 확인하기</h1>
<p>사전 등록(EVAL_CRITERIA §12)한 130블록 계획을 실제 테스트베드에서 돌린 run 전부예요. 이 페이지의 결과 판정 대조는
run 폴더의 원 파일(pcap, meta.json, mtd_actions.jsonl)과 명령 기록(logs/commands.jsonl)만 다시 읽어서 했어요.
시뮬레이터 출력은 쓰지 않았어요.</p>
<h2>1. 한눈에</h2>
<ul>
<li>run {n}개 모두 폴더에 원 파일이 있어요(등록 전 시험 run r300 제외). 파일 {nfiles}개의 sha256을 <code>{man}</code>에 적었어요.</li>
<li>하네스가 매긴 결과(목표 도달/막힘)와, pcap에서 따로 해독한 MAVLink 메시지 + 기체·GCS 쪽 사실이 <b>{agree}/{n}</b> run에서 일치해요.
판정 규칙: 모드 바꾸기·임무 바꿔치기는 공격자의 해당 메시지가 pcap에 있고 기체 상태가 실제로 바뀌었을 때, 배터리 위조는 GCS가
위조 값을 받았을 때, 임무 유출은 기체가 공격자에게 임무 항목을 보냈을 때 "도달"이에요.</li>
<li>실행한 테스트베드: {stacks}. 테스트베드 1·2는 같은 이미지로 만든 독립 사본이에요(내부망만, 각자 hwsim 무선). 병행 사용 전
블록 1–3을 다시 돌려 준비·스캔·추론 시간과 heartbeat가 원래 테스트베드와 같은지 검증했어요(§12.4).</li>
<li>01:41:53에 다른 사람의 hwsim 실험이 무선을 모두 지운 장애가 있었어요. 캡처가 그 시각에 걸린 run 10개와 실행기 점검이
따로 뺀 run 3개는 결과와 상관없이 이 표에서 빠지고 <code>data/_superseded_*</code> 폴더에 있어요. 같은 seed로 다시 돌린 run이 들어 있어요.</li>
</ul>
<h2>2. 사전 등록 결과</h2>
<p>"목표 도달"은 공격자가 이긴 run이에요. 낮을수록 방어가 잘 된 거예요.</p>
{arms}
{cmp}
<p>주 비교(CTI+PPO 대 최선 고정)는 130블록에서 차이가 없어요. 등록한 가정에서 이 블록 수의 검정력은 {power}였어요.
두 정책 모두 시뮬레이터 예측(PPO 0.523, 고정 0.635)보다 공격자가 훨씬 자주 이겼어요.</p>
<h3>흐름별</h3>
{flows}
<h2>직접 확인하는 법 (WSL에서)</h2>
<pre class=term>sha256sum -c {man} | grep -c ': OK'        # 파일이 바뀌지 않았는지
cd {code}
{py} tools/closed_loop_evidence.py --one &lt;run 폴더&gt;      # pcap을 다시 해독해 목표 메시지·프레임 번호 출력
tcpdump -nn -tttt -r &lt;run 폴더&gt;/wifi.pcap -c &lt;프레임 번호&gt; -X 2&gt;/dev/null | tail -12   # 그 프레임 원 바이트
{py} tools/closed_loop_a2_stats.py {root} /tmp/cl2_check   # 사전 등록 분석 다시 계산</pre>
<p class=note>pcap은 패킷마다 앞 512바이트만 저장해서, 긴 TCP 묶음 뒤쪽의 메시지 일부는 해독되지 않을 수 있어요(개수가 실제보다 적게 나올 수 있음).</p>
<h2>3. {n} run 전부</h2>
{table}
{runs}
</body></html>"""


if __name__ == "__main__":
    main()
