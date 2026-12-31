"""IEEE-style figures for dashboard.html, rendered with tifs.plotting (SciencePlots 'science'+'ieee', Times, 8 pt,
3.5 in / 7.16 in) and returned as inline SVG strings (text kept as text, so it stays sharp at any zoom).

No titles inside figures: the caption is written in the page below each figure ("Fig. n. ..."). Group encoding is
fixed in every figure: PPO-Lagrangian, best static, best threshold, all-max, no MTD (colour + marker + line style)."""
from __future__ import annotations

import io
import json
import re
from collections import defaultdict
from pathlib import Path

import numpy as np

from tifs.plotting import style as S

S.use()
import matplotlib.pyplot as plt  # noqa: E402

RES = Path("/home/user/tifs/results")
GROUPS = ["PPO-Lagrangian", "best static", "best threshold", "all-max", "no MTD"]
GIDX = {"PPO-Lagrangian": 0, "best static": 1, "best threshold": 2, "all-max": 3, "no MTD": 6}
SHORT = {"recon_scan": "recon", "mavlink_fingerprint": "fingerprint", "cc_bruteforce": "cc_brute",
         "param_extract": "param", "mission_extract": "mission", "battery_spoof": "batt_spoof",
         "flight_termination": "terminate", "waypoint_inject": "waypoint", "mode_inject": "mode", "link_flood": "flood"}


def g(name, hollow=False):
    i = GIDX[name]
    kw = {"color": S.OKABE_ITO[i], "marker": S.MARKERS[i], "linestyle": S.DASHES[i], "markeredgewidth": 0.8,
          "markerfacecolor": "white" if hollow else S.OKABE_ITO[i]}
    return kw


def svg(fig, width_px):
    buf = io.StringIO()
    fig.savefig(buf, format="svg")
    plt.close(fig)
    s = buf.getvalue()
    s = s[s.index("<svg"):]
    s = re.sub(r'width="[\d.]+pt" height="[\d.]+pt"', f'width="{width_px}" style="height:auto;max-width:100%"', s, 1)
    return s


def wilson(k, n, z=1.96):
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0, c - h), min(1, c + h)


# ------------------------------------------------------------------------------------------------ budget sweep
def fig_sweep(rows, standings=(("member", "Allow-listed member, no observation"),
                               ("member_obs10", "Member, observation delay 10 s"),
                               ("member_obs1", "Member, observation delay 1 s"),
                               ("outsider", "Outsider (not allow-listed)"))):
    # v3c (fixed move model) for member / outsider; v3b only for the observation-delay cells it left valid
    rows = [r for r in rows if r["sweep"] in ("v3c", "v3b") and r["variant"] == "price0.05"]
    have = [s for s in standings if any(r["standing"] == s[0] for r in rows)]
    if not have:
        return None
    nc = 2
    nr = (len(have) + 1) // 2
    fig, axs = S.figure("double", 0.36 * nr, nrows=nr, ncols=nc, sharex=True, sharey=True)
    axs = np.atleast_1d(axs).ravel()
    for k, (ax, (st, name)) in enumerate(zip(axs, have)):
        sub = [r for r in rows if r["standing"] == st]
        for j, gname in enumerate(GROUPS):
            pts = sorted([r for r in sub if r["policy"] == gname and r["breach_flight"] is not None],
                         key=lambda r: r["budget"])
            if not pts:
                continue
            dx = (j - 2) * 0.012
            x = np.array([r["budget"] for r in pts]) + dx
            y = np.array([r["breach_flight"] for r in pts])
            lo, hi = zip(*[wilson(round(r["breach_flight"] * r["n_flight"]), r["n_flight"]) for r in pts])
            ax.errorbar(x, y, yerr=[y - np.array(lo), np.array(hi) - y], label=gname, elinewidth=0.6, **g(gname))
        a = next((r for r in sub if r["policy"] == "PPO-Lagrangian" and r["budget"] == 0.5), None)
        if a and a.get("paired_vs_static"):
            pv = a["paired_vs_static"]
            p = pv["mcnemar_p"]
            ax.text(0.98, 0.04, f"PPO − static at 0.5: Δ = {pv['mean_diff']:+.3f}\n95% CI [{pv['ci95'][0]:+.3f}, "
                    f"{pv['ci95'][1]:+.3f}], p = {p:.2g}, n = {pv['n']}", transform=ax.transAxes, ha="right",
                    va="bottom", fontsize=6.5, bbox=dict(fc="white", ec="#999999", lw=0.4, pad=1.5))
        ax.text(0.02, 0.96, f"({'abcd'[k]}) {name}", transform=ax.transAxes, va="top", fontsize=7.5)
        ax.set_ylim(-0.04, 1.12)
        ax.set_xticks([0.25, 0.5, 0.75, 1.0])
    for ax in axs[len(have):]:
        ax.axis("off")
    for ax in axs[-nc:]:
        ax.set_xlabel("Resource budget (share of all-at-max use)")
    for ax in axs[::nc]:
        ax.set_ylabel("Breach rate in flight")
    h, lab = axs[0].get_legend_handles_labels()
    fig.legend(h, lab, loc="outside upper center", ncol=5, frameon=True, fontsize=7)
    return svg(fig, 900)


# ------------------------------------------------------------------------------------------------ observation delay
def fig_observe(rows):
    o = json.loads((RES / "mtd_observe/observe_delay.json").read_text()) if (RES / "mtd_observe/observe_delay.json").exists() else None
    d = [h["d_wire_s"] for h in (o or {}).get("hops", []) if h.get("d_wire_s") is not None]
    if not d:
        return None
    fig, (a, b) = S.figure("double", 0.30, ncols=2)
    a.hist(d, bins=np.arange(0, max(5, max(d)) + 0.5, 0.25), color=S.OKABE_ITO[0], edgecolor="white", linewidth=0.4)
    a.axvline(o.get("overlap_s", 3.0), color="black", ls="--", lw=0.8)
    a.text(o.get("overlap_s", 3.0) + 0.08, a.get_ylim()[1] * 0.9, "old port kept\n3 s (overlap)", fontsize=6.5, va="top")
    a.axvline(float(np.median(d)), color=S.OKABE_ITO[1], ls=":", lw=1.0)
    a.text(float(np.median(d)) + 0.08, a.get_ylim()[1] * 0.55, f"median {np.median(d):.1f} s", fontsize=6.5,
           color=S.OKABE_ITO[1])
    S.label(a, "Delay from hop to first GCS connection seen (s)", "Hops")
    a.text(0.98, 0.96, f"n = {len(d)} hops", transform=a.transAxes, ha="right", va="top", fontsize=6.5)
    S.panel(a, "a")
    # simulator: flight breach vs assumed observation delay, budget 0.5
    sub = [r for r in rows if r["sweep"] in ("v3c", "v3b") and r["variant"] == "price0.05" and r["budget"] == 0.5]
    xs = {"member_obs1": 1, "member_obs5": 5, "member_obs10": 10, "member": 14}
    for gname in ("PPO-Lagrangian", "best static", "all-max"):
        pts = sorted([(xs[r["standing"]], r["breach_flight"]) for r in sub if r["policy"] == gname and r["standing"] in xs])
        if pts:
            b.plot(*zip(*pts), label=gname, **g(gname))
    b.axvspan(min(d), max(d), color="#DDDDDD", zorder=0)
    b.text((min(d) + max(d)) / 2, 0.08, "measured", ha="center", fontsize=6.5)
    b.set_xticks([1, 5, 10, 14])
    b.set_xticklabels(["1", "5", "10", "none"])
    b.set_ylim(-0.04, 1.08)
    S.label(b, "Observation delay assumed in simulator (s)", "Breach rate in flight")
    b.legend(loc="lower left", frameon=True, fontsize=6.5)
    S.panel(b, "b")
    return svg(fig, 900)


# ------------------------------------------------------------------------------------------------ effect heatmap
def fig_effect(effect):
    order = [s for s in ("wired outsider", "Wi-Fi outsider", "Wi-Fi allow-listed member", "Wi-Fi GCS-address spoof") if s in effect]
    if not order:
        return None
    fig, axs = S.figure("double", 0.62, nrows=2, ncols=2)
    for k, (ax, st) in enumerate(zip(axs.ravel(), order)):
        e = effect[st]
        mechs = [m for m in e if m != "none"]
        techs = sorted({t for m in e.values() for t in m})

        def blk(c):
            return (c[1] - c[0]) / c[1] if c and c[1] else np.nan
        mechs.sort(key=lambda m: -np.nanmean([blk(e[m].get(t)) for t in techs] or [0]))
        techs.sort(key=lambda t: -np.nanmean([blk(e[m].get(t)) for m in mechs] or [0]))
        M = np.array([[blk(e[m].get(t)) for t in techs] for m in mechs], float)
        ax.imshow(np.ma.masked_invalid(M), cmap="Greys", vmin=0, vmax=1.8, aspect="auto")
        for i, m in enumerate(mechs):
            for j, t in enumerate(techs):
                c = e[m].get(t)
                if c:
                    ax.text(j, i, f"{c[1] - c[0]}/{c[1]}", ha="center", va="center", fontsize=5.2, color="black",
                            fontweight="bold" if M[i, j] >= 0.5 else "normal")
        ax.set_xticks(range(len(techs)))
        ax.set_xticklabels([SHORT.get(t, t) for t in techs], rotation=35, ha="right", fontsize=6)
        ax.set_yticks(range(len(mechs)))
        ax.set_yticklabels(mechs, fontsize=6)
        ax.tick_params(top=False, right=False, length=0)
        ax.grid(False)
        ax.set_title(f"({'abcd'[k]}) {st}", fontsize=7.5, loc="left")
    return svg(fig, 900)


# ------------------------------------------------------------------------------------------------ CTI
def fig_cti(cti):
    fig, (a, b, c) = S.figure("double", 0.30, ncols=3)
    bs = cti["by_step"]
    ks = [1, 2, 3, 4, 5]
    a.plot(ks, [cti["bound"][str(k)] for k in ks], color="black", ls="--", marker="", label="Prefix bound")
    names = {"tcn_hier": "Hier. TCN", "tcn_flat": "Flat TCN", "ngram_prefix": "n-gram"}
    for i, m in enumerate(("tcn_hier", "tcn_flat", "ngram_prefix")):
        d = (bs.get(m) or {}).get("iso") or {}
        if d:
            y = np.array([d[str(k)]["acc"] for k in ks])
            e = np.array([d[str(k)]["acc_sd"] for k in ks])
            a.errorbar(ks, y, yerr=e, label=names[m], elinewidth=0.6, **S.series(i))
    a.set_ylim(0, 1.05)
    a.set_xticks(ks)
    S.label(a, "Attack steps seen", "Flow identification accuracy")
    a.legend(loc="upper left", frameon=True, fontsize=6)
    S.panel(a, "a")
    for i, cal in enumerate(("temp", "iso")):
        d = (bs.get("tcn_hier") or {}).get(cal) or {}
        if d:
            b.errorbar(ks, [d[str(k)]["ece"] for k in ks], yerr=[d[str(k)]["ece_sd"] for k in ks], elinewidth=0.6,
                       label={"temp": "Temperature", "iso": "Isotonic"}[cal], **S.series(i))
    b.axhline(0.1, color="black", ls=":", lw=0.7)
    b.set_xticks(ks)
    b.set_ylim(0, 0.3)
    S.label(b, "Attack steps seen", "ECE")
    b.legend(loc="upper left", frameon=True, fontsize=6)
    S.panel(b, "b")
    det = (cti["detection"].get("cti_live_pooled") or {})
    techs = sorted({t for p in det.values() for t in p}, key=lambda t: (det.get("wired", {}).get(t, [0])[0]))
    y = np.arange(len(techs))
    for k, (p, hatch) in enumerate((("wired", ""), ("Wi-Fi", "////"))):
        v = [det.get(p, {}).get(t, [np.nan])[0] for t in techs]
        c.barh(y + (k - 0.5) * 0.38, v, height=0.36, color=S.OKABE_ITO[k], hatch=hatch, edgecolor="white", lw=0.3,
               label=f"{p} path")
    c.set_yticks(y)
    c.set_yticklabels([SHORT.get(t, t) for t in techs], fontsize=6.5)
    c.set_xlim(0, 1)
    c.tick_params(right=False, top=False)
    S.label(c, "Attack windows detected (share)", "")
    c.legend(loc="lower right", frameon=True, fontsize=6)
    S.panel(c, "c")
    return svg(fig, 900)


# ------------------------------------------------------------------------------------------------ timing race
def fig_timing(t):
    cal = t.get("calibration") or []
    races = t.get("races") or []
    if not cal and not races:
        return None
    fig, (a, b) = S.figure("double", 0.30, ncols=2)
    if races:
        for k, mech in enumerate(("ip_shuffle", "mav_port_hop")):
            rs = [r for r in races if r["spec"].startswith(mech[:6])]
            by = defaultdict(list)
            for r in rs:
                by[r["moves"]].append(r["achieved"])
            xs = sorted(by)
            a.plot(xs, [np.mean(by[x]) for x in xs], label=mech, **S.series(k))
            for x in xs:
                a.text(x, np.mean(by[x]) + 0.05, f"{sum(by[x])}/{len(by[x])}", fontsize=5.5, ha="center")
        a.set_ylim(-0.05, 1.15)
        S.label(a, "Moves between recon and attack", "Attack step achieved (share)")
        a.legend(loc="upper right", frameon=True, fontsize=6.5)
        S.panel(a, "a")
    if cal:
        b.plot([0, 1], [0, 1], color="black", ls=":", lw=0.7, marker="")
        for c in cal:
            b.scatter([c["p_pred"]], [c["failed"]], s=8 + 1.2 * c["n"], color=S.OKABE_ITO[0], edgecolor="white", zorder=3)
            b.text(c["p_pred"] - 0.02, c["failed"], f"n = {c['n']}", ha="right", va="center", fontsize=6.5)
        b.set_xlim(0, 1.05)
        b.set_ylim(0, 1.05)
        S.label(b, "Predicted P(step fails)", "Observed share failed")
        S.panel(b, "b")
    return svg(fig, 900)


# ------------------------------------------------------------------------------------------------ before / after
def fig_before_after(changes):
    P = [c for c in changes if c.get("better") and c.get("before_value") is not None and c.get("after_value") is not None
         and 0 <= c["before_value"] <= 1 and 0 <= c["after_value"] <= 1]
    if not P:
        return None
    fig, ax = S.figure("double", 0.075 * len(P) + 0.12)
    for i, c in enumerate(P):
        y = len(P) - 1 - i
        ax.plot([c["before_value"], c["after_value"]], [y, y], color="#BBBBBB", lw=1.2, marker="", ls="-")
        ax.plot([c["before_value"]], [y], marker="o", color="#7F7F7F", ls="", markersize=4.5)
        honest = c["better"] == "honest"
        ax.plot([c["after_value"]], [y], marker="s" if honest else "o", ls="", markersize=4.5,
                color=S.OKABE_ITO[1] if honest else S.OKABE_ITO[0], markerfacecolor="white" if honest else S.OKABE_ITO[0])
        ax.text(1.02, y, f"{c['before_value']:g} → {c['after_value']:g}", va="center", fontsize=6.5,
                transform=ax.get_yaxis_transform())
    ax.set_yticks(range(len(P)))
    ax.set_yticklabels([c.get("label_en") or c["diff_metric"] for c in reversed(P)], fontsize=6.5)
    ax.set_xlim(0, 1)
    ax.tick_params(right=False)
    S.label(ax, "Value (share, 0–1)", "")
    ax.plot([], [], marker="o", color="#7F7F7F", ls="", label="Before")
    ax.plot([], [], marker="o", color=S.OKABE_ITO[0], ls="", label="After (method change)")
    ax.plot([], [], marker="s", color=S.OKABE_ITO[1], markerfacecolor="white", ls="", label="After (bias removed)")
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=3, frameon=True, fontsize=6.5)
    return svg(fig, 900)


def all_figs(data):
    out = {}
    for name, fn, arg in (("sweep", fig_sweep, data["sweep"]), ("observe", fig_observe, data["sweep"]),
                          ("effect", fig_effect, data["effect"]), ("cti", fig_cti, data["cti"]),
                          ("timing", fig_timing, data["timing"]), ("before_after", fig_before_after, data["changes"])):
        try:
            out[name] = fn(arg)
        except Exception as e:  # noqa: BLE001  one broken figure must not hide the page
            out[name] = f"<p class='err'>figure {name} failed: {e!r}</p>"
    return out
