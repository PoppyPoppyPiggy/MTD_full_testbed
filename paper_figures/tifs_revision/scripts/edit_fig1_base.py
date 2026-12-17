"""Revise Fig. 1 of the TIFS manuscript by editing the original PNG in place."""
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont

SRC, OUT_CLEAN, OUT_MARK = sys.argv[1], sys.argv[2], sys.argv[3]
B = '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf'
R = '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'
BG = (242, 242, 242)
BLUE = (0, 112, 192)
INK = (0, 0, 0)

im = Image.open(SRC).convert('RGB')
a = np.array(im)


def refill_pattern(x0, x1, y0, y1, sx, ymax_src=None):
    """Fill [x0,x1)x[y0,y1) by tiling a 14-px empty column strip starting at sx (same rows)."""
    for y in range(y0, y1):
        ys = y
        if ymax_src is not None and y > ymax_src:
            ys = y - 14 * int(np.ceil((y - ymax_src) / 14))
        for x in range(x0, x1):
            a[y, x] = a[ys, sx + ((x - sx) % 14)]


def flat(x0, x1, y0, y1):
    a[y0:y1, x0:x1] = BG


def narrow_text(img, xy, text, size, scale, font=B, anchor='l'):
    f = ImageFont.truetype(font, size)
    l, t, r, b = f.getbbox(text)
    w, h = r - l, b + 6
    layer = Image.new('RGBA', (w + 4, h), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((-l + 2, 0), text, font=f, fill=INK + (255,))
    layer = layer.resize((max(1, int(layer.width * scale)), layer.height), Image.LANCZOS)
    x, y = xy
    if anchor == 'c':
        x -= layer.width // 2
    elif anchor == 'r':
        x -= layer.width
    img.paste(layer, (int(x), int(y - t)), layer)
    return (int(x), int(y), int(x) + layer.width, int(y) + (b - t))


# 1) erase regions that change
refill_pattern(3069, 3912, 212, 390, 3038)            # Phase 3 items 1-3
refill_pattern(1588, 2488, 326, 388, 1566)            # Phase 2 item 3
refill_pattern(1584, 2486, 788, 1000, 1566, ymax_src=958)  # Phase 4 body
flat(2536, 2996, 188, 244)                            # label Phase2 -> Phase3
flat(1822, 2738, 502, 584)                            # feedback label
flat(234, 792, 546, 604)                              # legend PPO line

im = Image.fromarray(a)
d = ImageDraw.Draw(im)
body = ImageFont.truetype(B, 43)
off = body.getbbox('1')[1]

marks = []


ARW = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 40)


def draw_mixed(x, y, s):
    parts = s.split('\u2192')
    for i, p in enumerate(parts):
        d.text((x, y), p, font=body, fill=INK, stroke_width=1, stroke_fill=INK)
        x += d.textlength(p, font=body) + 2
        if i < len(parts) - 1:
            d.text((x, y + 2), '\u2192', font=ARW, fill=INK)
            x += d.textlength('\u2192', font=ARW) + 8


def body_lines(x, tops, lines):
    for t, s in zip(tops, lines):
        draw_mixed(x, t - off, s)


# Phase 2: classifier is calibrated so that its probabilities can enter the RL state
body_lines(1590, [331], ['3) Training & Calibrating CTI Classifier'])
marks.append(((1575, 322, 2492, 384), '1'))

# Phase 3: observation explicitly contains CTI outputs; attacker dynamics are calibrated
body_lines(3070, [225, 280, 335], [
    '1) Build Observation (Ops + CTI)',
    '2) Init. Calibrated MTD Environment',
    '3) Initialize MTD Policy',
])
marks.append(((3058, 212, 3914, 388), '2'))

# Phase 4: deployment runs the online CTI -> state -> action loop
body_lines(1587, [800, 855, 910, 965], [
    '1) Deploying CTI Agent & MTD Policy',
    '2) Online Loop: CTI → State → Action',
    '3) Evaluating MTD and Making Feedback',
    '4) Security Impact Assessment',
])
marks.append(((1575, 786, 2488, 1002), '3'))

# arrow label Phase 2 -> Phase 3
bb = narrow_text(im, (2768, 197), 'CTI Prob. & Confidence', 50, 0.80, anchor='c')
marks.append(((bb[0] - 10, 186, bb[2] + 10, 246), '4'))

# feedback label with measurable quantities
bb = narrow_text(im, (2282, 527), 'Feedback Data (BR, MTTC, Measured Cost)', 50, 0.80, anchor='c')
marks.append(((bb[0] - 10, 512, bb[2] + 10, 584), '5'))

# legend typo fix
narrow_text(im, (240, 552), '(Proximal Policy Optimization)', 50, 0.80, font=R)
marks.append(((228, 542, 800, 604), '6'))

# new arrow: deployed CTI agent feeds the online loop in Phase 4
d.rectangle([1683, 441, 1697, 590], fill=BLUE)
d.polygon([(1664, 588), (1716, 588), (1690, 627)], fill=BLUE)
narrow_text(im, (1664, 492), 'Deployed CTI Agent', 50, 0.80, anchor='r')
narrow_text(im, (1664, 548), '(Online Inference)', 50, 0.80, anchor='r')
marks.append(((1290, 440, 1724, 628), '7'))

im.save(OUT_CLEAN)

# annotated copy for the revision plan: red dashed boxes with numbers
mk = im.copy()
md = ImageDraw.Draw(mk)
tag = ImageFont.truetype(B, 34)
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
mk.save(OUT_MARK)
print('ok')
