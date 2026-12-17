"""Third pass on Fig. 1 (applied on top of edit_fig1_extra.py output): add the five elements of the
current system that the revised figure still lacked, in the figure's own style (no redraw).

  12  Wi-Fi attack path       Phase1 -> Phase2 arrow label: 'Wired + Wi-Fi Capture & Telemetry Logs'
  13  experiment scale        Phase 1 item 2: '(40 flows, 148 runs)'
  14  hierarchical TCN CTI    Phase 2 item 3 'Training & Calibrating Hierarchical TCN' + output '(Stage, Next Technique)'
  15  budget / PPO-Lagrangian Phase 3 item 3 'Init. PPO-Lagrangian MTD Policy', item 6 'Pick MTD Combo & Intensity in Budget'
  16  9 MTD mechanisms        under 'Multi-MTD Action Vector': '(9 MTD Mechanisms)'
  17  legitimate-ops impact   Phase 4 item 4 'Attack Outcome & Ops-Impact Assessment'

usage: edit_fig1_v2.py revised/fig_1_revised.png revised/fig_1_revised_v2.png marked/fig_1_revised_v2_marked.png
Coordinates are in the 3985 x 1044 pixel frame of the manuscript PNG.
"""
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont

SRC, OUT, OUTM = sys.argv[1:4]
B = '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf'
R = '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'
BG = (242, 242, 242)
INK = (0, 0, 0)
S = 3985 / 2576  # coordinates measured on a 2576-px preview -> original px

im = Image.open(SRC).convert('RGB')
assert im.size == (3985, 1044), im.size
a = np.array(im)


def refill_pattern(x0, x1, y0, y1, sx, ymax_src=None):
    """Fill [x0,x1)x[y0,y1) by tiling the 14-px background stripe that starts at column sx."""
    for y in range(y0, y1):
        ys = y
        if ymax_src is not None and y > ymax_src:
            ys = y - 14 * int(np.ceil((y - ymax_src) / 14))
        for x in range(x0, x1):
            a[y, x] = a[ys, sx + ((x - sx) % 14)]


def flat(x0, x1, y0, y1):
    a[y0:y1, x0:x1] = BG


# ---- erase the text that changes ----
flat(1020, 1520, 150, 256)                                   # 12 arrow label (old 'Log (QoS, System, etc)')
refill_pattern(1588, 2488, 326, 388, 1566)                   # 14 Phase 2 item 3
refill_pattern(3069, 3912, 322, 390, 3038)                   # 15 Phase 3 item 3
refill_pattern(3040, 3905, 915, 985, 3862)                   # 15 Phase 3 item 6
refill_pattern(1584, 2486, 950, 1004, 1566, ymax_src=958)    # 17 Phase 4 item 4

im = Image.fromarray(a)
d = ImageDraw.Draw(im)
body = ImageFont.truetype(B, 43)          # the size of the figure's own box items
off = body.getbbox('1')[1]
marks = []


def narrow_text(xy, text, size, scale, font=B, anchor='l'):
    f = ImageFont.truetype(font, size)
    l, t, r, b = f.getbbox(text)
    layer = Image.new('RGBA', (r - l + 4, b + 6), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((-l + 2, 0), text, font=f, fill=INK + (255,))
    layer = layer.resize((max(1, int(layer.width * scale)), layer.height), Image.LANCZOS)
    x, y = xy
    if anchor == 'c':
        x -= layer.width // 2
    im.paste(layer, (int(x), int(y - t)), layer)
    return (int(x), int(y), int(x) + layer.width, int(y) + (b - t))


def item(x, top, s, maxw):
    """a box item in the figure's style (bold 43 px); squeezed horizontally only if it does not fit"""
    w = d.textlength(s, font=body)
    if w <= maxw:
        d.text((x, top - off), s, font=body, fill=INK, stroke_width=1, stroke_fill=INK)
        return (int(x), top, int(x + w), top + 34)
    l, t, r, b = body.getbbox(s)
    layer = Image.new('RGBA', (r - l + 8, b + 8), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((-l + 2, 0), s, font=body, fill=INK + (255,), stroke_width=1, stroke_fill=INK + (255,))
    layer = layer.resize((int(maxw), layer.height), Image.LANCZOS)
    im.paste(layer, (int(x), int(top - off)), layer)
    print(f'squeezed to {maxw / w:.2f}: {s}')
    return (int(x), top, int(x + maxw), top + 34)


# 12 Wi-Fi path on the Phase1 -> Phase2 arrow
b1 = narrow_text((1263, 138), 'Wired + Wi-Fi Capture', 50, 0.80, anchor='c')
b2 = narrow_text((1263, 195), '& Telemetry Logs', 50, 0.80, anchor='c')
marks.append(((min(b1[0], b2[0]) - 10, 128, max(b1[2], b2[2]) + 10, 250), '12'))
# 13 run counts in Phase 1 item 2
x2 = 84 + d.textlength('    on DVD Testbed ', font=body)
d.text((x2, 303 - off), '(40 flows, 148 runs)', font=ImageFont.truetype(R, 43), fill=INK)
marks.append(((int(x2) - 8, 292, int(x2 + d.textlength('(40 flows, 148 runs)', font=ImageFont.truetype(R, 43))) + 8, 350), '13'))
# 14 hierarchical TCN + its outputs on the CTI arrow
bb = item(1590, 331, '3) Training & Calibrating Hierarchical TCN', 2480 - 1590)
marks.append(((bb[0] - 8, 318, bb[2] + 8, 384), '14'))
bb = narrow_text((int(1730 * S), int(190 * S)), '(Stage, Next Technique)', 43, 0.72, font=R, anchor='c')
marks.append(((bb[0] - 8, bb[1] - 8, bb[2] + 8, bb[3] + 12), '14'))
# 15 PPO-Lagrangian + resource budget
bb = item(3070, 335, '3) Init. PPO-Lagrangian MTD Policy', 3905 - 3070)
marks.append(((bb[0] - 8, 322, bb[2] + 8, 386), '15'))
bb = item(3055, 928, '6) Pick MTD Combo & Intensity in Budget', 3900 - 3055)
marks.append(((bb[0] - 8, 915, bb[2] + 8, 982), '15'))
# 16 nine mechanisms under 'Multi-MTD Action Vector'
bb = narrow_text((int(1805 * S), int(560 * S)), '(9 MTD Mechanisms)', 44, 0.80, font=R, anchor='c')
marks.append(((bb[0] - 8, bb[1] - 8, bb[2] + 8, bb[3] + 12), '16'))
# 17 legitimate-operation impact
bb = item(1587, 965, '4) Attack Outcome & Ops-Impact Assessment', 2480 - 1587)
marks.append(((bb[0] - 8, 952, bb[2] + 8, 1012), '17'))
im.save(OUT)

mk = im.copy()
md = ImageDraw.Draw(mk)
tag = ImageFont.truetype(B, 30)
RED = (210, 30, 30)
for (x0, y0, x1, y1), n in marks:
    for xs in range(x0, x1, 24):
        md.line([(xs, y0), (min(xs + 12, x1), y0)], fill=RED, width=5)
        md.line([(xs, y1), (min(xs + 12, x1), y1)], fill=RED, width=5)
    for ys in range(y0, y1, 24):
        md.line([(x0, ys), (x0, min(ys + 12, y1))], fill=RED, width=5)
        md.line([(x1, ys), (x1, min(ys + 12, y1))], fill=RED, width=5)
    md.ellipse([x1 - 26, y0 - 26, x1 + 26, y0 + 26], fill=RED)
    md.text((x1, y0), n, font=tag, fill=(255, 255, 255), anchor='mm')
mk.save(OUTM)

# legibility at IEEE double-column width: 7.16 in across 3985 px
ppi = 3985 / 7.16
for nm, px in (('box items (bold 43 px)', 43), ('arrow labels (50 px)', 50)):
    print(f'{nm}: {px / ppi * 72:.1f} pt at 7.16 in')
print('ok', im.size)
