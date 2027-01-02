#!/usr/bin/env python3
"""Attack stage x MTD action heatmap from tools/attack_mtd_matrix.py:  plot_attack_mtd_matrix.py MATRIX.json FIGDIR
Writes attack_mtd_matrix (the moves of the testbed) and attack_mtd_matrix_wide (the wider set by layer) to FIGDIR/paper_en and
FIGDIR/slide_ko (docs/FIGURE_RULES.md)."""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.plotting import style as S  # noqa: E402

STAGES = [("scan", "탐색 중", "scanning"), ("gap_scan", "탐색 직후", "after\nscan"), ("read", "정보 읽는 중", "reading"),
          ("gap_read", "읽은 직후", "after\nreading"), ("act", "기체 조작 중", "tampering"), ("held", "조작한 뒤", "vehicle\ntaken")]
ROWS = [("ip", "IP 주소 이동", "IP address move"), ("mav_port", "MAVLink 포트 이동", "MAVLink port move"),
        ("all", "세 가지 함께 이동", "all three moves"), ("mav_port_decoys", "포트 이동 + 가짜 포트", "port move + decoys"),
        ("all_decoys", "세 가지 + 가짜 포트", "all three + decoys")]
WORLDS = [("today", "지금 공격자, 지금 MTD", "present attacker, present MTD"),
          ("persist", "접속을 붙드는 공격자, 지금 MTD", "persistent attacker, present MTD"),
          ("persist_cut", "접속을 붙드는 공격자, 열린 접속도 끊는 MTD", "persistent attacker, moves end open connections")]

WIDE = [("ip", "네트워크: IP 주소 이동", "network: IP address move"), ("mav_port", "네트워크: MAVLink 포트 이동", "network: MAVLink port move"),
        ("mav_port_decoys", "네트워크: 포트 이동 + 가짜 포트", "network: port move + decoys"),
        ("key", "전파: Wi-Fi 키 교체", "radio: new Wi-Fi key"), ("web_cred", "지상국: 웹 암호 교체", "ground: new web password"),
        ("session", "접속: 열린 접속 끊기", "session: cut open connections"),
        ("refresh", "기체: 임무 복원", "vehicle: restore the mission"),
        ("session_port_decoys_refresh", "함께: 포트+가짜 포트+접속+임무", "port + decoys + session + mission")]


def cells_of(ax, cells, rows):
    v = np.array([[cells[f"{a}|{s}"]["added_s"] for s, *_ in STAGES] for a, *_ in rows])
    im = ax.imshow(v, cmap="Blues", vmin=0, vmax=80, aspect="auto")
    for i, (a, *_) in enumerate(rows):
        for j, (s, *_) in enumerate(STAGES):
            lo, hi = cells[f"{a}|{s}"]["ci95"]
            txt = f"{v[i, j]:+.0f}" if abs(v[i, j]) >= .5 and (lo > 0 or hi < 0) else "0"
            ax.text(j, i, txt, ha="center", va="center", color="white" if v[i, j] > 42 else S.INK if txt != "0" else S.MUTED)
    ax.set_yticks(range(len(rows)), [S.pick(k, e) for _, k, e in rows])
    ax.set_xticks(range(len(STAGES)), [S.pick(k.replace(" ", "\n", 1) if k.count(" ") else k, e) for _, k, e in STAGES])
    ax.tick_params(length=0)
    ax.grid(False)
    ax.spines[:].set_visible(False)
    return im


def draw_wide(data, folder, medium, lang):
    S.use(medium=medium, lang=lang)
    fig, ax = S.figure("double", .5)
    im = cells_of(ax, data["worlds"]["persist_wide"]["mission_s"]["cells"], WIDE)
    ax.axhline(len(WIDE) - 1.5, color="white", lw=4)
    ax.set_xlabel(S.pick("방어한 때의 공격 단계", "Attack stage in which the action was made"))
    fig.colorbar(im, ax=ax, shrink=.8, pad=.02).set_label(S.pick("늘어난 임무 시간 (초)", "Added time on own mission (s)"))
    S.headline(fig, "접속 끊기를 포트 이동과 함께 하면 빼앗긴 뒤에도 효과가 남습니다",
               f"시뮬레이터, 칸마다 방어 1번, 공격 300초 기준 (비행 {data['flights']}번). 0은 차이 미확인.\nWi-Fi 키 교체는 키를 훔친 공격자(절반으로 가정)만 내보냅니다.")
    return S.save(fig, folder / "attack_mtd_matrix_wide", dpi=160 if medium == "slide" else 600)


def draw(data, folder, medium, lang):
    S.use(medium=medium, lang=lang)
    fig, axs = S.figure("double", .84 if medium == "slide" else .78, 3, 1, sharex=True)
    for ax, (w, ko, en), letter in zip(axs, WORLDS, "abc"):
        cells = data["worlds"][w]["mission_s"]["cells"]
        im = cells_of(ax, cells, ROWS)
        S.panel(ax, letter, S.pick(ko, en))
    axs[-1].set_xlabel(S.pick("이동한 때의 공격 단계", "Attack stage in which the action was made"))
    fig.colorbar(im, ax=axs, shrink=.6, pad=.02).set_label(S.pick("늘어난 임무 시간 (초)", "Added time on own mission (s)"))
    S.headline(fig, "공격자가 접속을 붙들면, 지금의 이동은 정보를 읽기 시작한 뒤 힘을 크게 잃습니다",
               f"시뮬레이터, 칸마다 이동 1번, 공격 300초 기준. 0은 차이가 1초가 안 되거나 확인되지 않은 칸 (비행 {data['flights']}번)")
    return S.save(fig, folder / "attack_mtd_matrix", dpi=160 if medium == "slide" else 600)


if __name__ == "__main__":
    d, out = json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2])
    draw(d, out / "paper_en", "paper", "en")
    draw(d, out / "slide_ko", "slide", "ko")
    draw_wide(d, out / "paper_en", "paper", "en")
    draw_wide(d, out / "slide_ko", "slide", "ko")
