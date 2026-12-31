"""Small helpers for editing the manuscript's box-diagram PNGs in place."""
import numpy as np
from PIL import Image, ImageDraw, ImageFont

FB = '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf'
FR = '/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'
FBI = '/usr/share/fonts/truetype/liberation/LiberationSans-BoldItalic.ttf'
FSI = '/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf'
FS = '/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf'
FDJ = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'


class Fig:
    def __init__(self, path):
        self.im = Image.open(path).convert('RGBA')
        self.d = ImageDraw.Draw(self.im)
        self.marks = []

    # ---------- measuring ----------
    def ink_bbox(self, rect, thr=200):
        a = np.array(self.im.convert('L').crop(rect))
        ys, xs = np.where(a < thr)
        x0, y0 = rect[0], rect[1]
        return (x0 + xs.min(), y0 + ys.min(), x0 + xs.max() + 1, y0 + ys.max() + 1)

    @staticmethod
    def fit_size(text, width, font):
        for s in range(8, 200):
            f = ImageFont.truetype(font, s)
            l, t, r, b = f.getbbox(text)
            if r - l >= width:
                return s
        return 200

    # ---------- painting ----------
    def fill(self, rect, color):
        self.d.rectangle([rect[0], rect[1], rect[2] - 1, rect[3] - 1], fill=color)

    def color_at(self, x, y):
        return self.im.getpixel((x, y))

    def dashed_rect(self, rect, color=(4, 36, 51, 255), on=9, off=7, w=2, fill=None):
        x0, y0, x1, y1 = rect
        if fill is not None:
            self.fill(rect, fill)
        for x in range(x0, x1, on + off):
            self.d.rectangle([x, y0, min(x + on, x1) - 1, y0 + w - 1], fill=color)
            self.d.rectangle([x, y1 - w, min(x + on, x1) - 1, y1 - 1], fill=color)
        for y in range(y0, y1, on + off):
            self.d.rectangle([x0, y, x0 + w - 1, min(y + on, y1) - 1], fill=color)
            self.d.rectangle([x1 - w, y, x1 - 1, min(y + on, y1) - 1], fill=color)

    def text(self, xy, s, size, font=FR, anchor='mm', fill=(0, 0, 0, 255), maxw=None, stroke=0):
        """Draw text; anchor as PIL anchors. If maxw is given, shrink horizontally to fit."""
        f = ImageFont.truetype(font, size)
        if maxw is None:
            self.d.text(xy, s, font=f, fill=fill, anchor=anchor, stroke_width=stroke, stroke_fill=fill)
            return
        l, t, r, b = f.getbbox(s, anchor='lt')
        w = r - l
        if w <= maxw:
            self.d.text(xy, s, font=f, fill=fill, anchor=anchor, stroke_width=stroke, stroke_fill=fill)
            return
        layer = Image.new('RGBA', (w + 8, b + 8), (0, 0, 0, 0))
        ImageDraw.Draw(layer).text((4 - l, 4), s, font=f, fill=fill, anchor='lt',
                                   stroke_width=stroke, stroke_fill=fill)
        layer = layer.resize((int(layer.width * maxw / w), layer.height), Image.LANCZOS)
        x, y = xy
        ha, va = anchor[0], anchor[1]
        if ha == 'm':
            x -= layer.width // 2
        elif ha == 'r':
            x -= layer.width
        # vertical: use the font's middle for 'm'
        asc, desc = f.getmetrics()
        if va == 'm':
            y -= 4 + (asc - desc) // 2 + desc // 2
        self.im.alpha_composite(layer, (int(x), int(y)))

    def rich(self, xy, parts, anchor='m'):
        """parts: list of (text, size, font, dy). Draw left-to-right, centred on xy horizontally."""
        fonts = [ImageFont.truetype(p[2], p[1]) for p in parts]
        widths = [self.d.textlength(p[0], font=f) for p, f in zip(parts, fonts)]
        x = xy[0] - sum(widths) / 2 if anchor == 'm' else xy[0]
        for p, f, w in zip(parts, fonts, widths):
            dy = p[3] if len(p) > 3 else 0
            self.d.text((x, xy[1] + dy), p[0], font=f, fill=(0, 0, 0, 255), anchor='ls')
            x += w

    def arrow(self, p0, p1, color=(0, 0, 0, 255), w=6, head=22, dashed=False):
        x0, y0 = p0
        x1, y1 = p1
        v = np.array([x1 - x0, y1 - y0], float)
        L = np.linalg.norm(v)
        u = v / L
        n = np.array([-u[1], u[0]])
        tip = np.array([x1, y1], float)
        base = tip - u * head
        if dashed:
            s = 0.0
            while s < L - head:
                a = np.array([x0, y0]) + u * s
                b = np.array([x0, y0]) + u * min(s + 18, L - head)
                self.d.line([tuple(a), tuple(b)], fill=color, width=w)
                s += 30
        else:
            self.d.line([(x0, y0), tuple(base)], fill=color, width=w)
        self.d.polygon([tuple(tip), tuple(base + n * head * 0.55), tuple(base - n * head * 0.55)], fill=color)

    def mark(self, rect, n):
        self.marks.append((rect, str(n)))

    def save(self, out_clean, out_marked=None):
        self.im.save(out_clean)
        if out_marked:
            mk = self.im.copy()
            md = ImageDraw.Draw(mk)
            tag = ImageFont.truetype(FB, 30)
            RED = (210, 30, 30, 255)
            for (x0, y0, x1, y1), n in self.marks:
                for xs in range(x0, x1, 22):
                    md.line([(xs, y0), (min(xs + 11, x1), y0)], fill=RED, width=4)
                    md.line([(xs, y1), (min(xs + 11, x1), y1)], fill=RED, width=4)
                for ys in range(y0, y1, 22):
                    md.line([(x0, ys), (x0, min(ys + 11, y1))], fill=RED, width=4)
                    md.line([(x1, ys), (x1, min(ys + 11, y1))], fill=RED, width=4)
                md.ellipse([x1 - 22, y0 - 22, x1 + 22, y0 + 22], fill=RED)
                md.text((x1, y0), n, font=tag, fill=(255, 255, 255, 255), anchor='mm')
            mk.save(out_marked)


def retext(F, rect, s, size, font=FR, inset=7, bg=None, pad=5, maxw=None, cx=None, cy=None, stroke=0):
    """Erase the ink inside rect (inset so borders survive) and write s centred in rect."""
    x0, y0, x1, y1 = rect
    r = (x0 + inset, y0 + inset, x1 - inset, y1 - inset)
    if bg is None:
        bg = F.color_at(r[0] + 1, r[1] + 1)
    try:
        # look a little further up/down for descenders, ignoring dashed border rows/cols
        rr = (r[0], y0 + 2, r[2], y1 - 2)
        m = np.array(F.im.convert('L').crop(rr)) < 200
        rows = m.mean(1) > 0.3
        rows[8:-8] = False
        m[rows, :] = False
        cols = m.mean(0) > 0.3
        cols[8:-8] = False
        m[:, cols] = False
        ys, xs = np.where(m)
        bb = (rr[0] + xs.min(), rr[1] + ys.min(), rr[0] + xs.max() + 1, rr[1] + ys.max() + 1)
        r = (r[0], rr[1] + 1, r[2], rr[3] - 1)
        F.fill((max(r[0], bb[0] - pad), max(r[1], bb[1] - pad), min(r[2], bb[2] + pad), min(r[3], bb[3] + pad)), bg)
    except ValueError:
        pass
    cx = (x0 + x1) / 2 if cx is None else cx
    cy = (y0 + y1) / 2 if cy is None else cy
    if '_' in s:
        subtext(F, (cx, cy), s, size, font)
    else:
        F.text((cx, cy), s, size, font=font, anchor='mm', maxw=maxw if maxw else (x1 - x0 - 2 * inset - 10), stroke=stroke)
    return rect


def subtext(F, center, s, size, font=FR):
    """Centred text where '_x' makes the single next token x a subscript (e.g. 'o_t', 'λ_k')."""
    import re
    parts = []
    for i, chunk in enumerate(re.split(r'_(\w)', s)):
        parts.append((chunk, i % 2 == 1))
    f = ImageFont.truetype(font, size)
    fs = ImageFont.truetype(font, int(size * 0.68))
    w = sum(F.d.textlength(t, font=fs if sub else f) for t, sub in parts)
    x = center[0] - w / 2
    asc, desc = f.getmetrics()
    base = center[1] + (asc - desc) / 2 - desc * 0.15
    for t, sub in parts:
        ff = fs if sub else f
        F.d.text((x, base + (size * 0.22 if sub else 0)), t, font=ff, fill=(0, 0, 0, 255), anchor='ls')
        x += F.d.textlength(t, font=ff)
