"""Second pass on Fig. 1 (applied on top of edit_fig1.py output): align wording with Figs. 2-6."""
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont

SRC, OUT, OUTM = sys.argv[1:4]
B = '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf'
R = '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'
BG = (242, 242, 242)
INK = (0, 0, 0)
im = Image.open(SRC).convert('RGB')
a = np.array(im)


def refill_pattern(x0, x1, y0, y1, sx):
    for x in range(x0, x1):
        a[y0:y1, x] = a[y0:y1, sx + ((x - sx) % 14)]


def flat(x0, x1, y0, y1):
    a[y0:y1, x0:x1] = BG


def narrow_text(img, xy, text, size, scale, font=B, anchor='l'):
    f = ImageFont.truetype(font, size)
    l, t, r, b = f.getbbox(text)
    layer = Image.new('RGBA', (r - l + 4, b + 6), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((-l + 2, 0), text, font=f, fill=INK + (255,))
    layer = layer.resize((max(1, int(layer.width * scale)), layer.height), Image.LANCZOS)
    x, y = xy
    if anchor == 'c':
        x -= layer.width // 2
    img.paste(layer, (int(x), int(y - t)), layer)
    return (int(x), int(y), int(x) + layer.width, int(y) + (b - t))


refill_pattern(62, 992, 176, 408, 950)        # Phase 1 items
refill_pattern(3040, 3905, 800, 985, 3862)     # Phase 3 items 4-6
flat(1822, 2738, 512, 584)                     # feedback label
flat(2640, 2935, 782, 838)                     # MTD policies label
flat(390, 840, 925, 990)                       # legend typo

im = Image.fromarray(a)
d = ImageDraw.Draw(im)
body = ImageFont.truetype(B, 43)
off = body.getbbox('1')[1]
marks = []


def lines(x, tops, ss):
    for t, s in zip(tops, ss):
        d.text((x, t - off), s, font=body, fill=INK, stroke_width=1, stroke_fill=INK)


lines(84, [193, 248, 303, 358], ['1) Select DVD Scenarios by Tactic',
                                 '2) Scenario-based Attack Testing',
                                 '    on DVD Testbed',
                                 '3) Logging Attack Effects & Observations'])
marks.append(((66, 180, 990, 404), '8'))
lines(3055, [818, 873, 928], ['4) Execute DVD Attack Scenarios',
                              '5) Update Policy & Lagrange Multipliers',
                              '6) Derive MTD Policy Decision'])
marks.append(((3040, 804, 3905, 982), '9'))
bb = narrow_text(im, (2282, 527), 'Feedback Data (BR, RMST, Measured Cost)', 50, 0.80, anchor='c')
marks.append(((bb[0] - 10, 512, bb[2] + 10, 584), '5'))
bb = narrow_text(im, (2752, 790), 'Multi-MTD Action Vector', 50, 0.76, anchor='c')
marks.append(((bb[0] - 10, 780, bb[2] + 10, 840), '10'))
narrow_text(im, (397, 932), 'UAS Simulator Process', 50, 0.80, font=R)
marks.append(((388, 922, 845, 992), '11'))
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
print('ok')
