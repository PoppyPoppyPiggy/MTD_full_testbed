"""What happened in each run of a stage campaign, second by second.

One row per run: the shade is how much of the path the attacker had really finished, the marks below are what it spent
its time on and when the defence moved.  A row that stays light is an attacker that was held back.

usage: python tools/stage_timeline.py RUNS_DIR OUT.png
"""
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.metrics.progress import attack_clock, attack_progress, attempts  # noqa: E402

ARMS = {"none_L4": "No MTD", "address_L4": "Address moves", "ports_L4": "Port moves", "decoys_L4": "Decoys",
        "ports_decoys_L4": "Ports + decoys", "all_L4": "All mechanisms", "all_L1": "All, attacker\nrestarts its scan"}
GOAL = {"SC1_mission_hijack": "change mission", "SC3_crash": "crash", "SC6_web_pivot": "mode via web"}
SHADES = ["#EEF2F7", "#BFD3E6", "#7FA8CF", "#3F78B5", "#12457F"]


def steps_done(meta):
    """[(t, share of the path finished)], from the attacker's clock"""
    t0, n, out, depth = meta["attacker"]["t_start"], len(meta["path"]), [(0.0, 0.0)], 0
    for a in sorted((a for a in attempts(meta) if a["achieved"]), key=lambda a: a["t_end"]):
        t = a.get("t_attack_end", a["t_end"] - t0)
        if a["i"] + 1 > depth and t <= meta["window_s"]:
            depth = a["i"] + 1
            out.append((t, depth / n))
    return out


def shade(share):
    return SHADES[0] if share == 0 else SHADES[min(4, 1 + int(share * 3.999))]


def draw(metas, out):
    rows = [(arm, m) for arm in ARMS for m in sorted(metas, key=lambda m: m["block"]) if m["arm"] == arm]
    T = metas[0]["window_s"]
    plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.spines.left": False, "pdf.fonttype": 42})
    fig, ax = plt.subplots(figsize=(7.2, 0.33 * len(rows) + 1.5), layout="constrained")
    y, prev, ticks = 0.0, None, []
    for arm, m in rows:
        y += 1.0 if arm == prev else 1.5
        first, prev, t0 = arm != prev, arm, m["attacker"]["t_start"]
        marks, pauses = steps_done(m), m["attacker"].get("pauses", ())
        at = lambda t: attack_clock(t, pauses) - t0  # noqa: E731
        for (t, s), (t_next, _) in zip(marks, marks[1:] + [(T, None)]):
            ax.barh(y, t_next - t, left=t, height=0.5, color=shade(s), edgecolor="#8A94A3", linewidth=0.3)
        decoy = [at(a["t_start"]) for a in attempts(m) if a.get("deceived") and a["technique"] != "recon_scan"]
        scans = [at(r["t_start"]) for r in m["attacker"].get("rescans", []) if r["mode"] != "probe"]
        moves = [at(e["t"]) for e in m["moves"] if t0 <= e["t"] <= m["t_attack_end"]]
        moves, scans, decoy = ([t for t in ts if t <= T] for ts in (moves, scans, decoy))
        ax.plot(moves, [y - 0.36] * len(moves), "|", ms=4, mew=0.8, color="#333333")
        ax.plot(scans, [y] * len(scans), "o", ms=4, mfc="white", mec="#333333", mew=0.8)
        ax.plot(decoy, [y] * len(decoy), "X", ms=6, mfc="#D55E00", mec="white", mew=0.5)
        ax.text(T + 5, y, f"{attack_progress(m)['progress']:.2f}", va="center", fontsize=8)
        ax.text(T + 32, y, GOAL.get(m["scenario"], m["scenario"]), va="center", fontsize=8)
        if first:
            n = sum(a == arm for a, _ in rows)
            ticks.append((y + (n - 1) / 2, ARMS[arm]))
    ax.text(T + 5, 0.7, "P", va="center", fontsize=8)
    ax.text(T + 32, 0.7, "attack goal", va="center", fontsize=8)
    ax.set_yticks([t for t, _ in ticks], [s for _, s in ticks])
    ax.tick_params(axis="y", length=0)
    ax.set(xlim=(0, T + 100), ylim=(y + 0.8, 0.2), xlabel="Attack time (s)")
    ax.set_xticks(range(0, int(T) + 1, 50))
    ax.spines["bottom"].set_bounds(0, T)
    keys = [Patch(fc=SHADES[0], ec="#8A94A3", label="nothing achieved"), Patch(fc=SHADES[2], ec="#8A94A3", label="part of the path"),
            Patch(fc=SHADES[4], ec="#8A94A3", label="goal reached"),
            Line2D([], [], ls="", marker="X", ms=6, mfc="#D55E00", mec="white", label="attempt on a decoy"),
            Line2D([], [], ls="", marker="o", ms=4, mfc="white", mec="#333333", label="new scan"),
            Line2D([], [], ls="", marker="|", ms=5, color="#333333", label="defence moves")]
    fig.legend(handles=keys, loc="outside lower center", ncols=3, frameon=False, fontsize=8)
    fig.savefig(out, dpi=200)


if __name__ == "__main__":
    found = [json.loads(f.read_text()) for f in sorted(Path(sys.argv[1]).glob("**/meta.json"))]
    draw([m for m in found if m.get("valid_run") and m["level"] != "idle"], sys.argv[2])
