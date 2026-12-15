"""Result figures (Figs. 7-10) for the TIFS revision, drawn from per-seed result tables.

All panels show mean and 95% t-confidence interval over training seeds, use one colour per
strategy across every figure, and carry no in-figure titles (IEEE captions carry them).

Input tables (CSV, one folder):
  training.csv   seed, episode, breach (0/1), cost, [stage], lambda_<resource>...
  actions.csv    seed, episode, mechanism, intensity           (mean intensity per episode)
  stage_actions.csv  seed, mechanism, cti_stage, intensity     (final policy, by CTI-predicted stage)
  eval.csv       strategy, seed, level, scenario, breach, t_breach, t_max, cost
  pareto.csv     strategy, seed, budget, br, cost
  cti_sweep.csv  strategy, seed, macro_f1, br

Usage:
  python plot_results_v11.py --data RESULTS_DIR --out FIG_DIR
  python plot_results_v11.py --demo --out FIG_DIR      # synthetic layout preview, watermarked
"""
import argparse
import os

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from scipy import stats

STRATEGIES = ['No MTD', 'Static MTD', 'Heuristic+CTI', 'RL w/o CTI', 'RL-CTI']
COLOR = {'RL-CTI': '#257de0', 'RL w/o CTI': '#f47230', 'Heuristic+CTI': '#00b894',
         'Static MTD': '#f2a600', 'No MTD': '#7a7a7a'}
HATCH = {'No MTD': '', 'Static MTD': '//', 'Heuristic+CTI': '..', 'RL w/o CTI': '\\\\', 'RL-CTI': ''}
MARKER = {'No MTD': 'x', 'Static MTD': 's', 'Heuristic+CTI': '^', 'RL w/o CTI': 'D', 'RL-CTI': 'o'}
MECHANISMS = ['ip_shuffle', 'mav_port_hop', 'mav_decoy', 'web_port_hop', 'rate_limit',
              'src_quarantine', 'fc_stream_div', 'wifi_psk_rot', 'wifi_chan_hop']
MECH_LABEL = {'ip_shuffle': 'IP shuffle', 'mav_port_hop': 'MAVLink port hop', 'mav_decoy': 'MAVLink decoy',
              'web_port_hop': 'Web port hop', 'rate_limit': 'Rate limit', 'src_quarantine': 'Src. quarantine',
              'fc_stream_div': 'FC stream div.', 'wifi_psk_rot': 'Wi-Fi PSK rot.', 'wifi_chan_hop': 'Wi-Fi chan. hop'}
LEVELS = ['L0', 'L1', 'L2', 'L3', 'L4']
COL1, COL2 = 3.5, 7.16  # IEEE column widths (in)

plt.rcParams.update({
    'font.family': 'serif', 'font.serif': ['Times New Roman', 'Liberation Serif', 'DejaVu Serif'],
    'mathtext.fontset': 'stix', 'font.size': 8, 'axes.labelsize': 8, 'axes.titlesize': 8,
    'xtick.labelsize': 7, 'ytick.labelsize': 7, 'legend.fontsize': 7, 'axes.linewidth': 0.6,
    'axes.spines.top': False, 'axes.spines.right': False, 'axes.grid': True, 'grid.color': '#e6e6e6',
    'grid.linewidth': 0.5, 'axes.axisbelow': True, 'lines.linewidth': 1.4, 'savefig.dpi': 600,
    'pdf.fonttype': 42, 'ps.fonttype': 42,
})


def ci95(x):
    """Mean and half-width of the 95% t-interval over seeds."""
    x = np.asarray(x, float)
    x = x[~np.isnan(x)]
    if len(x) < 2:
        return (x.mean() if len(x) else np.nan), 0.0
    return x.mean(), stats.t.ppf(0.975, len(x) - 1) * x.std(ddof=1) / np.sqrt(len(x))


def seed_curve(df, col, window):
    """Rolling mean per seed, then mean and 95% CI across seeds at each episode."""
    piv = df.pivot_table(index='episode', columns='seed', values=col).sort_index()
    piv = piv.rolling(window, min_periods=1).mean()
    n = piv.notna().sum(axis=1).clip(lower=2)
    m = piv.mean(axis=1)
    h = stats.t.ppf(0.975, n - 1) * piv.std(axis=1, ddof=1) / np.sqrt(n)
    return piv.index.values, m.values, h.fillna(0).values


def rmst(t_breach, breach, t_max):
    """Restricted mean survival time from Kaplan-Meier with right-censoring at t_max."""
    t = np.where(breach == 1, t_breach, t_max).astype(float)
    e = (breach == 1) & (t_breach <= t_max)
    order = np.argsort(t)
    t, e = t[order], e[order]
    s, last, area, at_risk = 1.0, 0.0, 0.0, len(t)
    for ti, ei in zip(t, e):
        area += s * (ti - last)
        last = ti
        if ei:
            s *= 1 - 1 / at_risk
        at_risk -= 1
    return area + s * (t_max - last)


def stage_spans(ax, df):
    if 'stage' not in df:
        return
    first = df[df.seed == df.seed.min()].groupby('stage').episode.agg(['min', 'max']).sort_values('min')
    for k, (stg, r) in enumerate(first.iterrows()):
        if k % 2:
            ax.axvspan(r['min'], r['max'], color='#f4f4f4', lw=0, zorder=0)
        ax.text((r['min'] + r['max']) / 2, 1.0, str(stg), transform=ax.get_xaxis_transform(),
                ha='center', va='bottom', fontsize=6, color='#666666')


def watermark(fig, on):
    if on:
        fig.text(0.5, 0.5, 'SYNTHETIC LAYOUT PREVIEW - NOT RESULTS', ha='center', va='center',
                 fontsize=16, color='#d0021b', alpha=0.28, rotation=18, weight='bold')


def save(fig, out, name):
    for ext in ('pdf', 'png'):
        fig.savefig(os.path.join(out, f'{name}.{ext}'), bbox_inches='tight', pad_inches=0.02,
                    dpi=600 if ext == 'png' else None)
    plt.close(fig)


# ---------------------------------------------------------------- Fig. 7
def fig7_training(tr, out, delta, demo, window=50):
    lam_cols = [c for c in tr.columns if c.startswith('lambda_')]
    fig, axes = plt.subplots(3, 1, figsize=(COL1, 4.3), sharex=True)
    x, m, h = seed_curve(tr, 'breach', window)
    ax = axes[0]
    ax.fill_between(x, m - h, m + h, color=COLOR['RL-CTI'], alpha=0.22, lw=0)
    ax.plot(x, m, color=COLOR['RL-CTI'])
    ax.axhline(delta, color='#191919', ls='--', lw=0.8)
    ax.text(x[-1], delta, f' $\\delta$={delta:g}', va='bottom', ha='right', fontsize=7)
    ax.set_ylabel('Breach rate')
    stage_spans(ax, tr)
    x, m, h = seed_curve(tr, 'cost', window)
    ax = axes[1]
    ax.fill_between(x, m - h, m + h, color=COLOR['RL-CTI'], alpha=0.22, lw=0)
    ax.plot(x, m, color=COLOR['RL-CTI'])
    ax.set_ylabel('Resource cost / ep.')
    ax = axes[2]
    greys = ['#191919', '#666666', '#9c9c9c', '#bdbdbd']
    styles = ['-', '--', ':', '-.']
    for k, c in enumerate(lam_cols):
        x, m, h = seed_curve(tr, c, window)
        ax.fill_between(x, m - h, m + h, color=greys[k % 4], alpha=0.12, lw=0)
        ax.plot(x, m, color=greys[k % 4], ls=styles[k % 4], lw=1.1)
        ax.text(x[-1], m[-1], ' ' + c.replace('lambda_', ''), fontsize=6, va='center', ha='left')
    ax.set_ylabel('Multiplier $\\lambda_k$')
    ax.set_xlabel('Training episode')
    for a, tag in zip(axes, 'abc'):
        a.text(-0.17, 1.0, f'({tag})', transform=a.transAxes, fontsize=8, weight='bold', va='top')
    fig.align_ylabels(axes)
    watermark(fig, demo)
    save(fig, out, 'fig_7_training')


# ---------------------------------------------------------------- Fig. 8
def fig8_actions(ac, sa, out, demo, bin_size=50):
    ac = ac.copy()
    ac['bin'] = (ac.episode // bin_size) * bin_size
    piv = ac.groupby(['mechanism', 'bin']).intensity.mean().unstack().reindex(MECHANISMS)
    fig = plt.figure(figsize=(COL2, 2.5))
    gs = fig.add_gridspec(1, 2, width_ratios=[1.55, 1], wspace=0.62)
    ax = fig.add_subplot(gs[0])
    im = ax.imshow(piv.values, aspect='auto', cmap='Blues', vmin=0, vmax=1, interpolation='nearest',
                   extent=[piv.columns.min(), piv.columns.max() + bin_size, len(MECHANISMS) - 0.5, -0.5])
    ax.set_yticks(range(len(MECHANISMS)), [MECH_LABEL[m] for m in MECHANISMS])
    ax.set_xlabel('Training episode')
    ax.grid(False)
    cb = fig.colorbar(im, ax=ax, fraction=0.04, pad=0.02)
    cb.set_label('Mean intensity', fontsize=7)
    cb.ax.tick_params(labelsize=6)
    ax.text(-0.36, 1.02, '(a)', transform=ax.transAxes, fontsize=8, weight='bold')

    ax = fig.add_subplot(gs[1])
    stages = sorted(sa.cti_stage.unique())
    blues = ['#9cc5f2', '#5a9fe8', '#1e5fad'][:len(stages)]
    y = np.arange(len(MECHANISMS))
    hgt = 0.8 / len(stages)
    for k, stg in enumerate(stages):
        g = sa[sa.cti_stage == stg].groupby(['mechanism', 'seed']).intensity.mean().reset_index()
        mh = [ci95(g[g.mechanism == m].intensity) for m in MECHANISMS]
        ax.barh(y - 0.4 + hgt * (k + 0.5), [v[0] for v in mh], height=hgt - 0.03, xerr=[v[1] for v in mh],
                color=blues[k], edgecolor='white', linewidth=0.4, error_kw=dict(lw=0.6, capsize=1.2),
                label=f'CTI: {stg}')
    ax.set_yticks(y, [''] * len(y))
    ax.invert_yaxis()
    ax.set_xlim(0, 1)
    ax.set_xlabel('Final-policy intensity')
    ax.grid(axis='y', visible=False)
    ax.legend(frameon=False, loc='lower right', handlelength=1.0)
    ax.text(-0.08, 1.02, '(b)', transform=ax.transAxes, fontsize=8, weight='bold')
    watermark(fig, demo)
    save(fig, out, 'fig_8_actions')


# ---------------------------------------------------------------- Fig. 9
def per_seed_metrics(ev):
    rows = []
    for (s, seed, lv), g in ev.groupby(['strategy', 'seed', 'level']):
        tmax = g.t_max.iloc[0]
        br = g.breach.mean()
        cost = g.cost.mean()
        rows.append(dict(strategy=s, seed=seed, level=lv, br=br,
                         rmst=rmst(g.t_breach.values, g.breach.values, tmax) / tmax, cost=cost))
    df = pd.DataFrame(rows)
    base = df[df.strategy == 'No MTD'].groupby('level').br.mean()
    df['cer'] = [(base[l] - b) * 100 / c if c > 0 else np.nan for l, b, c in zip(df.level, df.br, df.cost)]
    return df


def fig9_comparison(ev, out, demo):
    df = per_seed_metrics(ev)
    panels = [('br', 'Breach rate (BR)'), ('rmst', 'RMST / $T_{\\max}$'),
              ('cost', 'Resource cost / ep.'), ('cer', 'CER (pp per cost unit)')]
    fig, axes = plt.subplots(2, 2, figsize=(COL2, 4.0))
    xs = np.arange(len(LEVELS))
    w = 0.8 / len(STRATEGIES)
    for ax, (col, lab), tag in zip(axes.flat, panels, 'abcd'):
        for k, s in enumerate(STRATEGIES):
            if col == 'cer' and s == 'No MTD':
                continue
            mh = [ci95(df[(df.strategy == s) & (df.level == lv)][col]) for lv in LEVELS]
            ax.bar(xs - 0.4 + w * (k + 0.5), [v[0] for v in mh], w - 0.02, yerr=[v[1] for v in mh],
                   color=COLOR[s], hatch=HATCH[s], edgecolor='white', linewidth=0.4,
                   error_kw=dict(lw=0.6, capsize=1.5), label=s)
        ax.set_xticks(xs, LEVELS)
        ax.set_ylabel(lab)
        ax.grid(axis='x', visible=False)
        ax.text(-0.13, 1.02, f'({tag})', transform=ax.transAxes, fontsize=8, weight='bold')
    axes[1, 0].set_xlabel('Attacker level')
    axes[1, 1].set_xlabel('Attacker level')
    h, l = axes[0, 0].get_legend_handles_labels()
    fig.legend(h, l, ncol=5, loc='upper center', bbox_to_anchor=(0.5, 1.02), frameon=False)
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    watermark(fig, demo)
    save(fig, out, 'fig_9_comparison')


# ---------------------------------------------------------------- Fig. 10
def fig10_tradeoff(pa, cs, out, demo):
    fig, axes = plt.subplots(1, 2, figsize=(COL2, 2.4))
    ax = axes[0]
    for s in STRATEGIES:
        g = pa[pa.strategy == s]
        if g.empty:
            continue
        pts = []
        for b, gb in g.groupby('budget'):
            (mb, hb), (mc, hc) = ci95(gb.br), ci95(gb.cost)
            pts.append((b, mc, hc, mb, hb))
        pts = sorted(pts, key=lambda p: p[1])
        c = [p[1] for p in pts]
        ax.errorbar(c, [p[3] for p in pts], xerr=[p[2] for p in pts], yerr=[p[4] for p in pts],
                    color=COLOR[s], marker=MARKER[s], ms=4.5, lw=1.2 if len(pts) > 1 else 0,
                    elinewidth=0.6, capsize=1.5, label=s, mec='white', mew=0.5)
        if len(pts) > 1:
            for p in pts:
                ax.annotate(f'B={p[0]:g}', (p[1], p[3]), textcoords='offset points', xytext=(4, 3), fontsize=6,
                            color='#666666')
    ax.set_xlabel('Resource cost / ep.')
    ax.set_ylabel('Breach rate (BR)')
    ax.text(-0.2, 1.02, '(a)', transform=ax.transAxes, fontsize=8, weight='bold')
    ax = axes[1]
    for s in [s for s in STRATEGIES if s in set(cs.strategy)]:
        g = cs[cs.strategy == s]
        xs = sorted(g.macro_f1.unique())
        mh = [ci95(g[g.macro_f1 == x].br) for x in xs]
        m = np.array([v[0] for v in mh])
        h = np.array([v[1] for v in mh])
        ax.fill_between(xs, m - h, m + h, color=COLOR[s], alpha=0.18, lw=0)
        ax.plot(xs, m, color=COLOR[s], marker=MARKER[s], ms=3.5, label=s, mec='white', mew=0.4)
    ax.set_xlabel('CTI macro-F1 (degraded)')
    ax.set_ylabel('Breach rate (BR)')
    ax.text(-0.2, 1.02, '(b)', transform=ax.transAxes, fontsize=8, weight='bold')
    h1, l1 = axes[0].get_legend_handles_labels()
    fig.legend(h1, l1, ncol=5, loc='upper center', bbox_to_anchor=(0.5, 1.08), frameon=False)
    fig.tight_layout()
    watermark(fig, demo)
    save(fig, out, 'fig_10_tradeoff')


# ---------------------------------------------------------------- synthetic preview data
def demo_tables(seed=0):
    """Made-up numbers with the right shape, ONLY to preview layout. Never use in the paper."""
    rng = np.random.default_rng(seed)
    seeds, eps = range(10), np.arange(1500)
    tr, ac, sa = [], [], []
    for s in seeds:
        br = 0.35 * np.exp(-eps / 300) + 0.04 + rng.normal(0, 0.01, len(eps))
        tr.append(pd.DataFrame(dict(seed=s, episode=eps, breach=(rng.random(len(eps)) < br).astype(int),
                                    cost=40 * np.exp(-eps / 500) + 18 + rng.normal(0, 3, len(eps)),
                                    stage=np.select([eps < 300, eps < 700], ['L0-L1', 'L2-L3'], 'L4'),
                                    lambda_C2gap=np.clip(np.cumsum(rng.normal(0.002, 0.02, len(eps))), 0, None),
                                    lambda_CPU=np.clip(np.cumsum(rng.normal(0.001, 0.02, len(eps))), 0, None),
                                    lambda_link=np.clip(np.cumsum(rng.normal(0.0, 0.02, len(eps))), 0, None))))
        for k, m in enumerate(MECHANISMS):
            base = rng.uniform(0.1, 0.8)
            ac.append(pd.DataFrame(dict(seed=s, episode=eps[::10], mechanism=m,
                                        intensity=np.clip(base + 0.2 * np.sin(eps[::10] / 200 + k)
                                                          + rng.normal(0, 0.05, len(eps[::10])), 0, 1))))
            for j, stg in enumerate(['S1', 'S2', 'S3']):
                sa.append(dict(seed=s, mechanism=m, cti_stage=stg,
                               intensity=float(np.clip(base * (0.5 + 0.3 * j) + rng.normal(0, 0.05), 0, 1))))
    ev, pa, cs = [], [], []
    eff = {'No MTD': 0.0, 'Static MTD': 0.4, 'Heuristic+CTI': 0.55, 'RL w/o CTI': 0.6, 'RL-CTI': 0.75}
    cst = {'No MTD': 0.0, 'Static MTD': 12, 'Heuristic+CTI': 30, 'RL w/o CTI': 22, 'RL-CTI': 20}
    for st in STRATEGIES:
        for s in seeds:
            for li, lv in enumerate(LEVELS):
                p = (0.15 + 0.18 * li) * (1 - eff[st]) + rng.normal(0, 0.01)
                n = 50
                b = (rng.random(n) < p).astype(int)
                ev.append(pd.DataFrame(dict(strategy=st, seed=s, level=lv, scenario=rng.integers(1, 8, n),
                                            breach=b, t_breach=rng.integers(20, 200, n), t_max=200,
                                            cost=np.clip(cst[st] + rng.normal(0, 2, n), 0, None))))
            budgets = [0.1, 0.25, 0.5] if st.startswith('RL') else [1.0]
            for bu in budgets:
                scale = 1 if not st.startswith('RL') else (0.6 + bu)
                pa.append(dict(strategy=st, seed=s, budget=bu, cost=cst[st] * scale + rng.normal(0, 1),
                               br=max(0, 0.5 * (1 - eff[st] * min(1, scale)) + rng.normal(0, 0.02))))
            if st in ('Heuristic+CTI', 'RL w/o CTI', 'RL-CTI'):
                for f1 in [0.3, 0.4, 0.5, 0.6, 0.7]:
                    slope = {'Heuristic+CTI': 0.8, 'RL w/o CTI': 0.0, 'RL-CTI': 0.35}[st]
                    cs.append(dict(strategy=st, seed=s, macro_f1=f1,
                                   br=0.12 + slope * (0.7 - f1) + (0.08 if st == 'RL w/o CTI' else 0)
                                   + rng.normal(0, 0.015)))
    return (pd.concat(tr), pd.concat(ac), pd.DataFrame(sa), pd.concat(ev), pd.DataFrame(pa), pd.DataFrame(cs))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data', help='folder with training/actions/stage_actions/eval/pareto/cti_sweep CSVs')
    ap.add_argument('--out', required=True)
    ap.add_argument('--delta', type=float, default=0.05, help='target breach rate of the CMDP')
    ap.add_argument('--demo', action='store_true', help='synthetic, watermarked layout preview')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    if a.demo:
        tr, ac, sa, ev, pa, cs = demo_tables()
    else:
        rd = lambda n: pd.read_csv(os.path.join(a.data, n))
        tr, ac, sa, ev, pa, cs = (rd('training.csv'), rd('actions.csv'), rd('stage_actions.csv'),
                                  rd('eval.csv'), rd('pareto.csv'), rd('cti_sweep.csv'))
    fig7_training(tr, a.out, a.delta, a.demo)
    fig8_actions(ac, sa, a.out, a.demo)
    fig9_comparison(ev, a.out, a.demo)
    fig10_tradeoff(pa, cs, a.out, a.demo)
    print('wrote figures to', a.out)


if __name__ == '__main__':
    main()
