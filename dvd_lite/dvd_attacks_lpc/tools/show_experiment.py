#!/usr/bin/env python3
"""끝난 테스트베드 실험을 순서대로 다시 보여 주는 HTML 한 장을 만든다. 읽기 전용이며 표준 라이브러리만 쓴다.

  python3 show_experiment.py                      실험 폴더를 ~/tifs 아래에서 찾아 화면을 만들고 브라우저로 연다
  python3 show_experiment.py --runs DIR           실험 폴더를 직접 지정 (runs/*/meta.json 이 있는 곳)
  python3 show_experiment.py --out FILE --no-open

화면: 1. 한 번의 실험이 진행되는 순서  2. 공격과 방어의 재생(블록 하나, 조건별)  3. 조건별 결과
시간은 모두 공격자의 시계다. 하니스가 기체 상태를 읽느라 멈춘 시간은 뺀다 (tifs/metrics/progress.py 와 같은 정의).
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
from pathlib import Path

DESKTOP = Path("/mnt/c/Users/user/Desktop/tifs_view")
STEP = {"recon_scan": "정찰 (포트 스캔)", "mavlink_fingerprint": "MAVLink 확인", "cc_bruteforce": "웹 비밀번호 대입",
        "param_extract": "기체 설정 유출", "mission_extract": "임무 정보 유출", "waypoint_inject": "비행 경로 변조",
        "mode_inject": "비행 모드 변경", "battery_spoof": "배터리 표시 위조", "flight_termination": "비행 종료 명령",
        "link_flood": "통신 링크 마비", "benign": "정상"}
MOVE = {"mav_port_hop": "MAVLink 포트 이동", "web_port_hop": "웹 포트 이동", "ip_shuffle": "IP 이동",
        "fc_stream_div": "텔레메트리 경로 변경", "web_cred_rot": "웹 비밀번호 교체"}
ARM = {"none": "방어 없음 (허용 목록만)", "constant": "고정 방어", "ppo": "PPO (CTI 사용)", "ppo_nocti": "PPO (CTI 제외)",
       "address_L4": "IP 이동만", "ports_L4": "포트 이동만", "decoys_L4": "가짜 서비스만", "ports_decoys_L4": "포트 이동과 가짜 서비스",
       "all_L4": "모든 방어", "all_L1": "모든 방어 (약한 공격자)", "none_L4": "방어 없음 (허용 목록만)"}


def attack_clock(t, pauses):
    return t - max((total for end, total in pauses if end <= t), default=0.0)


def attempts(meta):
    out = []
    for st in meta.get("steps", []):
        early = (st.get("seeker") or {}).get("attempts_before_last", [])
        out += [{**e, "i": st["i"], "technique": st["technique"]} for e in early] + [st]
    return sorted(out, key=lambda a: a["t_start"])


def load(meta_file):
    """한 실행에서 화면에 쓸 것만 뽑는다. 공격이 없거나 무효인 실행은 None."""
    m = json.loads(Path(meta_file).read_text(encoding="utf-8"))
    rec = m.get("attacker") or {}
    if not m.get("valid_run") or not m.get("steps") or not rec.get("t_start"):
        return None
    t0, T, pauses = rec["t_start"], float(m["window_s"]), rec.get("pauses", [])
    clock = lambda t: round(attack_clock(t, pauses) - t0, 1)  # noqa: E731
    acts = [{"i": a["i"], "a": max(0.0, clock(a["t_start"])), "b": round(a.get("t_attack_end", a["t_end"] - t0), 1),
             "r": "ok" if a["achieved"] else "decoy" if a.get("deceived") and a["technique"] != "recon_scan" else "fail",
             "ep": a.get("endpoint")} for a in attempts(m)]
    depth, area, last = 0, 0.0, 0.0
    for a in sorted((a for a in acts if a["r"] == "ok" and a["b"] <= T), key=lambda a: a["b"]):
        if a["i"] + 1 > depth:
            area, depth, last = area + depth * (a["b"] - last), a["i"] + 1, a["b"]
    n = len(m["path"])
    ports, prev = [], None
    for e in m.get("endpoint_timeline", []):
        now = (e["endpoints"].get("mavlink"), e["endpoints"].get("web"))
        if now != prev and e["t"] <= rec.get("t_end", e["t"]):    # 공격이 끝나면 방어를 끄고 처음 포트로 돌린다
            ports.append([clock(e["t"]) if e["t"] else -1e6, *now])
            prev = now
    cti, seen = [], None
    for w in m.get("mtd_log", []):
        if w.get("cti_top") != seen and w.get("t_decision"):
            seen = w["cti_top"]
            cti.append([clock(w["t_decision"]), STEP.get(seen, seen)])
    return {"arm": m["arm"], "block": m.get("block"), "scenario": m["scenario"], "objective": m["objective"],
            "path": [STEP.get(p, p) for p in m["path"]], "T": T, "acts": acts, "ports": ports, "cti": cti,
            "moves": [[clock(x["t"]), MOVE.get(x["mech"], x["mech"])] for x in m.get("moves", [])
                      if t0 <= x["t"] <= rec.get("t_end", x["t"]) and clock(x["t"]) <= T],
            "overrun": bool(m.get("attacker_overrun")),
            "P": round((area + depth * (T - last)) / (n * T), 4)}


def find_runs():
    """~/tifs 아래에서 캠페인 B, 없으면 가장 최근에 끝난 실험 폴더"""
    base = Path("/home/user/tifs") if Path("/home/user/tifs").exists() else Path.home() / "tifs"
    if (base / "runs/campaign_b/progress.jsonl").exists():
        return base / "runs/campaign_b"
    skip = {".git", ".venv", ".venv_gpu", "node_modules", "data"}
    found = []
    for d, subs, files in os.walk(base):
        depth = len(Path(d).relative_to(base).parts)
        subs[:] = [] if depth >= 6 or "progress.jsonl" in files else [s for s in subs if s not in skip]
        if "progress.jsonl" in files and (Path(d) / "runs").is_dir():
            found.append(Path(d))
    if not found:
        sys.exit(f"{base} 아래에서 실험 폴더를 찾지 못했습니다. --runs 로 폴더를 지정하세요.")
    named = [d for d in found if d.name == "campaign_b"]
    return max(named or found, key=lambda d: (d / "progress.jsonl").stat().st_mtime)


def collect(folder):
    files = sorted(Path(folder).glob("runs/**/meta.json")) or sorted(Path(folder).glob("**/meta.json"))
    runs, unread = {}, []
    for f in files:
        try:
            r = load(f)
        except PermissionError:
            unread.append(f)
            continue
        except (ValueError, KeyError) as e:
            print(f"건너뜀: {f} ({e!r})", file=sys.stderr)
            continue
        if r:
            runs[(r["block"], r["arm"])] = r          # 이름이 시각 순이므로 다시 돌린 유효 실행이 남는다
    if unread:
        sys.exit(f"{len(unread)}개 파일을 읽을 권한이 없습니다. 같은 명령 앞에 sudo 를 붙여 다시 실행하세요.")
    if not runs:
        sys.exit(f"{folder} 에 보여 줄 유효한 실행이 없습니다.")
    return list(runs.values())


def summary(runs):
    order = [a for a in ARM if any(r["arm"] == a for r in runs)]
    order += sorted({r["arm"] for r in runs} - set(order))
    full = [b for b in sorted({r["block"] for r in runs}) if {r["arm"] for r in runs if r["block"] == b} >= set(order)]
    use = [r for r in runs if r["block"] in full]
    return order, full, [{"arm": a, "name": ARM.get(a, a), "n": len(p), "mean": round(statistics.mean(p), 3), "p": p,
                          "goal": sum(any(x["r"] == "ok" and x["i"] == len(r["path"]) - 1 and x["b"] <= r["T"] for x in r["acts"])
                                      for r in use if r["arm"] == a),
                          "moves": round(statistics.mean(len(r["moves"]) for r in use if r["arm"] == a), 1)}
                         for a in order if (p := [r["P"] for r in use if r["arm"] == a])]


PAGE = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>드론 MTD 실험 다시 보기</title><style>
:root{color-scheme:light;--bg:#fff;--ink:#191919;--sub:#666;--line:#e3e3e3;--soft:#f5f5f4;--ok:#257de0;--decoy:#f47230;--fail:#a3a3a3;--move:#6a4ce2}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#191919;--ink:#efefef;--sub:#a3a3a3;--line:#383838;--soft:#242424;--ok:#338ced;--decoy:#e76624;--fail:#7a7a7a;--move:#9887ef}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Pretendard,"Malgun Gothic","Apple SD Gothic Neo",sans-serif}
main{max-width:1240px;margin:auto;padding:32px 24px 72px}h1{font-size:28px;margin:0 0 4px}h2{font-size:20px;margin:44px 0 10px}p{margin:6px 0;max-width:80ch}
.sub{color:var(--sub)}ol.flow{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:20px;padding:0;list-style:none;counter-reset:n}
ol.flow li{counter-increment:n;border-top:2px solid var(--ink);padding-top:8px;font-size:14px;color:var(--sub)}ol.flow li b{display:block;color:var(--ink);font-size:16px}ol.flow li b:before{content:counter(n) ". "}
.bar{position:sticky;top:0;background:var(--bg);padding:10px 0;display:flex;gap:10px;align-items:center;flex-wrap:wrap;border-bottom:1px solid var(--line);z-index:2}
button,select{font:inherit;color:inherit;background:var(--soft);border:1px solid var(--line);border-radius:6px;padding:6px 12px;cursor:pointer}#block{max-width:min(100%,420px)}button.main{background:var(--ink);color:var(--bg);min-width:84px}
input[type=range]{flex:1;min-width:160px;accent-color:var(--ink)}#clock{font-variant-numeric:tabular-nums;min-width:96px}
.lanes{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,540px),1fr));gap:26px 32px;margin-top:16px}
.lane h3{margin:0;font-size:17px}.lane .now{font-size:14px;color:var(--sub);min-height:44px;font-variant-numeric:tabular-nums}svg{display:block;width:100%;height:auto;overflow:visible}
svg text{fill:var(--sub);font-size:12px}svg text.s{fill:var(--ink);font-size:13px}.key{display:flex;gap:18px;flex-wrap:wrap;font-size:14px;margin-top:10px}.key i{display:inline-block;width:14px;height:10px;border-radius:2px;margin-right:6px}
table{border-collapse:collapse;margin-top:14px;font-variant-numeric:tabular-nums}td,th{padding:7px 18px 7px 0;border-bottom:1px solid var(--line);text-align:right;font-weight:400}th{color:var(--sub);font-size:14px}td:first-child,th:first-child{text-align:left}
.wrap{overflow-x:auto}#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--bg);padding:6px 10px;border-radius:6px;font-size:13px;display:none;z-index:9;max-width:300px}
</style></head><body><main>
<h1>드론 MTD 실험 다시 보기</h1><p class="sub" id="meta"></p>
<h2>한 번의 실험이 진행되는 순서</h2><ol class="flow">
<li><b>기체 준비</b>모의 드론을 새로 켜고 이륙시켜 임무 비행을 시작합니다.</li><li><b>방어 시작</b>조건에 맞는 방어를 켜고 잠시 정상 통신을 기록합니다.</li>
<li><b>공격</b>모든 조건에서 같은 시간 동안, 공격자가 막혀도 다시 찾아 시도합니다.</li><li><b>기록</b>공격 시도, 방어의 이동, 통신을 시각과 함께 저장합니다.</li>
<li><b>비교</b>공격자가 얼마나 빨리, 깊이 들어갔는지를 조건끼리 비교합니다.</li></ol>
<h2>공격과 방어 재생</h2><p id="goal"></p>
<div class="bar"><button class="main" id="play">재생</button><select id="speed" aria-label="재생 속도"><option value="5">5배속</option><option value="15" selected>15배속</option><option value="40">40배속</option></select>
<select id="block" aria-label="블록"></select><input type="range" id="pos" min="0" step="0.5" value="0" aria-label="공격 시간"><span id="clock"></span></div>
<div class="key"><span><i style="background:var(--ok)"></i>공격 성공</span><span><i style="background:var(--decoy)"></i>가짜 서비스에 속음</span><span><i style="background:var(--fail)"></i>실패</span><span><i style="background:var(--move);width:3px"></i>방어가 주소나 포트를 옮김</span></div>
<div class="lanes" id="lanes"></div>
<h2>조건별 결과</h2><p id="rtext"></p><div id="dots"></div><div class="wrap"><table id="tab"></table></div><p class="sub" id="note"></p>
</main><div id="tip"></div><script>
const D=/*DATA*/;const $=s=>document.querySelector(s),NS='http://www.w3.org/2000/svg';
const el=(n,a,p,t)=>{const e=document.createElementNS(NS,n);for(const k in a)e.setAttribute(k,a[k]);if(t!=null)e.textContent=t;p&&p.append(e);return e};
const h=(n,t,p,c)=>{const e=document.createElement(n);if(t!=null)e.textContent=t;if(c)e.className=c;p&&p.append(e);return e};
const tip=(e,t)=>{e.addEventListener('pointermove',v=>{const b=$('#tip');b.textContent=t;b.style.display='block';b.style.left=Math.min(v.clientX+14,innerWidth-300)+'px';b.style.top=v.clientY+16+'px'});e.addEventListener('pointerleave',()=>$('#tip').style.display='none')};
const name=a=>D.names[a]||a,RES={ok:'공격 성공',decoy:'가짜 서비스에 속음',fail:'실패'};
$('#meta').textContent=D.meta;let lanes=[],T=300,t=0,on=false,last=0;
const W=600,L=136,R=W-14,H=30;
function build(){const b=+$('#block').value,rs=D.order.map(a=>D.runs.find(r=>r.block===b&&r.arm===a)).filter(Boolean);
 T=Math.max(...rs.map(r=>r.T));$('#pos').max=T;$('#goal').textContent='공격자의 최종 목표: '+rs[0].objective+'. 위에서 아래로 갈수록 공격이 깊어집니다.';
 const box=$('#lanes');box.replaceChildren();lanes=rs.map(r=>{const d=h('div',null,box,'lane');h('h3',name(r.arm),d);const now=h('div','',d,'now');
  const n=r.path.length,y0=6,yb=y0+n*H,ht=yb+48,x=s=>L+(R-L)*s/T,s=el('svg',{viewBox:`0 0 ${W} ${ht}`,role:'img','aria-label':name(r.arm)+' 공격 진행'},d);
  r.path.forEach((p,i)=>{el('text',{x:0,y:y0+i*H+19,class:'s'},s,(i+1)+'. '+p);el('line',{x1:L,x2:R,y1:y0+(i+1)*H,y2:y0+(i+1)*H,stroke:'var(--line)'},s)});
  el('text',{x:0,y:yb+18},s,'방어의 이동');for(let k=0;k<=T;k+=60)el('text',{x:x(k),y:yb+42,'text-anchor':'middle'},s,k+(k?'':'초'));
  const marks=[];r.acts.filter(a=>a.a<T).forEach(a=>{const e=el('rect',{x:x(a.a),y:y0+a.i*H+8,height:14,rx:3,width:0,fill:`var(--${a.r})`},s);tip(e,`${r.path[a.i]}: ${RES[a.r]}, ${a.a.toFixed(0)}~${a.b.toFixed(0)}초${a.ep?', 대상 '+a.ep:''}`);marks.push(q=>{e.setAttribute('width',q<=a.a?0:Math.max(2.5,x(Math.min(q,a.b,T))-x(a.a)));e.setAttribute('fill-opacity',q<a.b?.45:1)})});
  r.moves.forEach(m=>{const g=el('g',{},s);el('rect',{x:x(m[0])-4,y:yb+4,width:8,height:20,fill:'transparent'},g);el('rect',{x:x(m[0])-1,y:yb+6,width:2,height:16,fill:'var(--move)'},g);tip(g,m[1]+', '+m[0].toFixed(0)+'초');marks.push(q=>g.style.display=q>=m[0]?'':'none')});
  const cur=el('line',{y1:y0,y2:yb+26,stroke:'var(--ink)','stroke-width':1},s);
  return q=>{marks.forEach(f=>f(q));cur.setAttribute('x1',x(q));cur.setAttribute('x2',x(q));
   const deep=Math.max(-1,...r.acts.filter(a=>a.r==='ok'&&a.b<=Math.min(q,T)).map(a=>a.i)),pt=r.ports.filter(p=>p[0]<=q).pop(),c=r.cti.filter(p=>p[0]<=q).pop();
   now.textContent=`${n}단계 중 ${deep+1}단계 도달${deep+1===n?' (최종 목표 달성)':''}. 방어 이동 ${r.moves.filter(m=>m[0]<=q).length}회.`+(pt?` 현재 MAVLink 포트 ${pt[1]}, 웹 포트 ${pt[2]}.`:'')+(c?` CTI 판단${r.arm==='ppo'?'':'(방어에는 쓰지 않음)'}: ${c[1]}.`:'')+(r.overrun?' 참고: 이 실행은 기록 장치의 시간 한도 때문에 끝나기 전에 방어가 먼저 꺼져, 마지막에 포트가 처음 값으로 돌아갑니다. 공격 깊이에는 영향이 없습니다.':'')}});draw()}
function draw(){lanes.forEach(f=>f(t));$('#pos').value=t;$('#clock').textContent=Math.floor(t)+' / '+T+'초'}
function tick(n){if(!on)return;t=Math.min(T,t+(n-last)/1000*$('#speed').value);last=n;draw();if(t>=T)stop();else requestAnimationFrame(tick)}
function stop(){on=false;$('#play').textContent=t>=T?'다시 재생':'재생'}
$('#play').onclick=()=>{if(on)return stop();if(t>=T)t=0;on=true;last=performance.now();$('#play').textContent='멈춤';requestAnimationFrame(tick)};
$('#pos').oninput=e=>{t=+e.target.value;stop();draw()};
D.blocks.forEach(b=>{const o=h('option',`블록 ${b}: ${D.runs.find(r=>r.block===b).objective}`,$('#block'));o.value=b});$('#block').onchange=()=>{t=0;stop();build()};
const S=D.summary;$('#rtext').textContent='평균 공격 깊이는 0에서 1 사이이며, 낮을수록 공격이 늦거나 얕게 끝났다는 뜻입니다. 점 하나가 실행 한 번이고, 세로선이 평균입니다.';
{const h1=S.length*40+34,s=el('svg',{viewBox:`0 0 900 ${h1}`,style:'max-width:900px',role:'img','aria-label':'조건별 평균 공격 깊이'},$('#dots')),x=v=>220+660*v;
 for(let k=0;k<=4;k++){el('line',{x1:x(k/4),x2:x(k/4),y1:4,y2:S.length*40+6,stroke:'var(--line)'},s);el('text',{x:x(k/4),y:h1-6,'text-anchor':'middle'},s,(k/4).toString())}
 S.forEach((r,i)=>{const y=26+i*40;el('text',{x:0,y:y+4,class:'s'},s,r.name);r.p.forEach((v,j)=>{const c=el('circle',{cx:x(v),cy:y+((j*7)%5-2)*3.5,r:4,fill:'var(--ok)','fill-opacity':.45,stroke:'var(--bg)'},s);tip(c,r.name+': '+v.toFixed(3))});el('rect',{x:x(r.mean)-1.5,y:y-14,width:3,height:28,fill:'var(--ink)'},s)})}
{const tb=$('#tab'),row=(c,k)=>{const r=h('tr',null,tb);c.forEach(v=>h(k,v,r))};row(['조건','실행 수','평균 공격 깊이','최종 목표 달성','실행당 방어 이동'],'th');S.forEach(r=>row([r.name,r.n,r.mean.toFixed(3),r.goal+' / '+r.n,r.moves.toFixed(1)],'td'))}
$('#note').textContent=D.note;build();
</script></body></html>"""


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", help="실험 폴더")
    ap.add_argument("--out", help="만들 HTML 파일")
    ap.add_argument("--no-open", action="store_true", help="브라우저를 열지 않는다")
    a = ap.parse_args()
    folder = Path(a.runs).expanduser() if a.runs else find_runs()
    print("실험 폴더:", folder)
    runs = collect(folder)
    order, blocks, table = summary(runs)
    if not blocks:
        sys.exit("모든 조건이 끝난 블록이 없습니다.")
    note = f"모든 조건이 유효하게 끝난 블록 {len(blocks)}개만 셌습니다."
    if set(order) == {"none", "constant", "ppo", "ppo_nocti"}:
        note += (" 등록된 분석에서 고정 방어와 PPO, CTI를 쓴 PPO와 뺀 PPO 사이의 차이는 확인되지 않았습니다."
                 " 이 그림만으로 조건의 순위를 말할 수 없습니다.")
    else:
        note += " 조건별 실행 수가 적으면 순위를 말할 수 없습니다."
    data = {"runs": [r for r in runs if r["block"] in blocks], "order": order, "blocks": blocks, "names": ARM, "summary": table,
            "note": note, "meta": f"{folder.name}, 유효한 블록 {len(blocks)}개, 조건 {len(order)}개. 실제 테스트베드 기록을 재생합니다."}
    out = Path(a.out) if a.out else (DESKTOP if DESKTOP.is_dir() else Path.cwd()) / "experiment_replay.html"
    out.write_text(PAGE.replace("/*DATA*/", json.dumps(data, ensure_ascii=False).replace("</", "<\\/")), encoding="utf-8")
    for r in table:
        print(f"  {r['name']}: 실행 {r['n']}회, 평균 공격 깊이 {r['mean']:.3f}, 최종 목표 달성 {r['goal']}회")
    print("만든 화면:", out)
    if not a.no_open and shutil.which("explorer.exe") and shutil.which("wslpath"):
        win = subprocess.run(["wslpath", "-w", str(out)], capture_output=True, text=True).stdout.strip()
        subprocess.run(["explorer.exe", win], check=False)


if __name__ == "__main__":
    main()
