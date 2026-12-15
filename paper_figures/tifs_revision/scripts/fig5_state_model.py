"""Fig. 5 (revised): attack-stage model with the normalised competing-event kernel.

Notation follows the adopted reformulation (POMDP, noisy-OR defence, CMDP):
  T(S5|Si,a) = d_i,  T(S_{i+1}|Si,a) = g_i = (1-d_i) p_i^(l) (1-h_i),  T(Si|Si,a) = 1-d_i-g_i.
Usage: python fig5_state_model.py OUT_PREFIX   (writes OUT_PREFIX.pdf and OUT_PREFIX.png)
"""
import sys
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, FancyArrowPatch, FancyBboxPatch

plt.rcParams.update({
    'font.family': 'serif', 'font.serif': ['Times New Roman', 'Liberation Serif', 'DejaVu Serif'],
    'mathtext.fontset': 'cm', 'font.size': 8.5,
})
INK, MUTE, DEF, BRE = '#1a1a1a', '#555555', '#1f5fa8', '#b22222'

fig, ax = plt.subplots(figsize=(7.16, 3.65))
ax.set_xlim(0, 14.6)
ax.set_ylim(0, 7.45)
ax.axis('off')

R = 0.46
Y = 5.05
X = {0: 1.0, 1: 3.7, 2: 6.6, 3: 9.5, 4: 12.6}
pos = {k: (x, Y) for k, x in X.items()}
pos[5] = (7.35, 2.55)
names = {0: 'Initial', 1: 'Recon', 2: 'Discovery', 3: 'Exploit', 4: 'Breach', 5: 'Defended'}
tech = {1: 'Wi-Fi / port scan', 2: 'MAVLink fingerprint,\nweb brute force',
        3: 'param./mission read, cmd.\ninjection, link flooding', 4: 'final goal of SC$k$'}


def state(k, absorbing=False, color=INK):
    x, y = pos[k]
    ax.add_patch(Circle((x, y), R, fill=False, lw=1.3, ec=color))
    if absorbing:
        ax.add_patch(Circle((x, y), R * 0.8, fill=False, lw=1.0, ec=color))
    ax.text(x, y, f'$S_{k}$', ha='center', va='center', fontsize=12, color=color)


def arrow(p0, p1, rad=0.0, color=INK, lw=1.1, ls='-'):
    ax.add_patch(FancyArrowPatch(p0, p1, connectionstyle=f'arc3,rad={rad}', arrowstyle='-|>',
                                 mutation_scale=9, lw=lw, color=color, ls=ls, shrinkA=0, shrinkB=0))


for k in range(6):
    state(k, absorbing=k in (4, 5), color=BRE if k == 4 else DEF if k == 5 else INK)
for k in range(5):
    x, y = pos[k]
    ax.text(x, y + R + 0.62, names[k], ha='center', va='bottom', fontsize=8.5, weight='bold',
            color=BRE if k == 4 else INK)
    if k in tech:
        ax.text(x, y + R + 1.08, tech[k], ha='center', va='bottom', fontsize=6.6, color=MUTE, linespacing=1.0,
                style='italic')
x5, y5 = pos[5]
ax.text(x5, y5 - R - 0.12, 'Defended', ha='center', va='top', fontsize=8.5, weight='bold', color=DEF)

# S0 -> S1: the scenario starts
arrow((X[0] + R, Y), (X[1] - R, Y))
ax.text((X[0] + X[1]) / 2, Y + 0.12, 'scenario\nstart', ha='center', va='bottom', fontsize=7, color=MUTE)

# forward edges g_i
for i in (1, 2, 3):
    arrow((X[i] + R, Y), (X[i + 1] - R, Y))
    ax.text((X[i] + X[i + 1]) / 2, Y + 0.10, f'$g_{i}$', ha='center', va='bottom', fontsize=10)

# self-loops (hold)
for i in (1, 2, 3):
    x, y = pos[i]
    ax.add_patch(FancyArrowPatch((x - 0.22, y + R - 0.04), (x + 0.22, y + R - 0.04),
                                 connectionstyle='arc3,rad=-1.9', arrowstyle='-|>', mutation_scale=8,
                                 lw=1.0, color=INK, shrinkA=0, shrinkB=0))
    ax.text(x + 0.58, y + R + 0.30, f'$1-d_{i}-g_{i}$', ha='left', va='center', fontsize=7.5)

# defended edges d_i to S5
for i, rad in ((1, 0.18), (2, 0.0), (3, -0.18)):
    x, y = pos[i]
    sx = x + (0.30 if i == 1 else -0.30 if i == 3 else 0)
    ex = x5 + (-0.32 if i == 1 else 0.32 if i == 3 else -0.0)
    arrow((sx, y - R + 0.1 if i != 2 else y - R), (ex, y5 + R - 0.12 if i != 2 else y5 + R),
          rad=rad, color=DEF, lw=1.2)
lab = {1: (4.75, 3.55), 2: (6.85, 3.85), 3: (9.0, 3.55)}
for i, (lx, ly) in lab.items():
    ax.text(lx, ly, f'$d_{i}(\\mathbf{{a}}_t,\\ell)$', ha='center', va='center', fontsize=9, color=DEF,
            bbox=dict(boxstyle='square,pad=0.08', fc='white', ec='none'))

# kernel / defence box (bottom left)
def panel(x, y, w, h, title, lines, fs=7.0):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle='round,pad=0.02,rounding_size=0.08',
                                fc='white', ec=INK, lw=0.8))
    ax.text(x + 0.12, y + h - 0.12, title, ha='left', va='top', fontsize=7.6, weight='bold')
    for n, ln in enumerate(lines):
        ax.text(x + 0.14, y + h - 0.62 - n * 0.37, ln, ha='left', va='top', fontsize=fs)


panel(0.05, 0.05, 6.5, 2.55, 'Kernel at stage $i\\in\\{1,2,3\\}$ (each row sums to 1)', [
    '$g_i=(1-d_i)\\,p_i^{(\\ell)}\\,(1-h_i)$   advance (attack step succeeds)',
    '$d_i=1-(1-d_0)\\Pi_{j\\in\\mathcal{A}_i}(1-\\kappa_\\ell\\,\\alpha_j\\,\\bar a_{j,t})$   noisy-OR',
    '$h_i=1-\\Pi_{j\\in\\mathcal{A}_i}(1-\\beta_j\\,\\bar a_{j,t})$   MTD blocks this step',
    '$p_i^{(\\ell)}$: per-level success rate measured on DVD runs',
    '$S_4$, $S_5$ absorbing;  BR $=\\Pi_{i=1}^{3} g_i/(g_i+d_i)$',
])
panel(8.75, 0.05, 5.75, 2.55, 'Multi-MTD action $\\mathbf{a}_t\\in\\{0,0.5,0.75,1\\}^{9}$', [
    'shuffle: IP shuffle, MAVLink port hop, web port hop',
    'deception: MAVLink decoy',
    'hardening: rate limit, source quarantine',
    'diversity: FC telemetry stream rate',
    'link: Wi-Fi PSK rotation, channel hop (not in flight)',
], fs=7.0)

# observation note (top right)
ax.text(14.5, 2.95, 'Defender sees $o_t=[x^{\\mathrm{ops}}_t,\\hat{\\pi}_t,u_t]$, not $S_i$\n'
        'Attack level $\\ell\\in\\{0,\\dots,4\\}$, scenarios SC1–SC7',
        ha='right', va='bottom', fontsize=7.2, color=MUTE, linespacing=1.35)

out = sys.argv[1]
fig.savefig(out + '.pdf', bbox_inches='tight', pad_inches=0.02)
fig.savefig(out + '.png', dpi=330, bbox_inches='tight', pad_inches=0.02)
print('ok')
