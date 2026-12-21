#!/usr/bin/env python3
"""Render the engraved hero artwork for the solution sub-pages.

The four hub pages use hand-made halftone illustrations. Each service page
beneath them gets its own scene, drawn here as a greyscale value study and
then printed through a line-screen so it matches the hub art: navy ground,
cobalt engraving lines that thicken with brightness.

    python3 tools/make-hero-art.py            # all scenes
    python3 tools/make-hero-art.py trading    # one scene

Output: assets/img/hero/<slug>.jpg (1536 × 1024).
"""
import math
import os
import random
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "img", "hero")
W, H = 1536, 1024
SS = 2  # supersampling for the value study

FONT_DIR = "/System/Library/Fonts/Supplemental"


def font(name, size):
    paths = {
        "serif": os.path.join(FONT_DIR, "Georgia.ttf"),
        "serif-b": os.path.join(FONT_DIR, "Georgia Bold.ttf"),
        "mono": os.path.join(FONT_DIR, "Courier New.ttf"),
        "mono-b": os.path.join(FONT_DIR, "Courier New Bold.ttf"),
        "times": os.path.join(FONT_DIR, "Times New Roman.ttf"),
    }
    try:
        return ImageFont.truetype(paths[name], int(size))
    except OSError:
        return ImageFont.load_default()


def v(x):
    return int(max(0, min(1, x)) * 255)


# --------------------------------------------------------------- canvas ----


class Scene:
    def __init__(self, seed):
        random.seed(seed)
        np.random.seed(seed)
        self.img = Image.new("L", (W * SS, H * SS), 0)
        self.d = ImageDraw.Draw(self.img)
        self.glow = Image.new("L", (W * SS, H * SS), 0)
        self.gd = ImageDraw.Draw(self.glow)
        self.lights = []

    # coordinates are authored in 1536×1024 space
    def P(self, pts):
        return [(x * SS, y * SS) for x, y in pts]

    def poly(self, pts, val, outline=None, width=1):
        self.d.polygon(self.P(pts), fill=v(val), outline=None if outline is None else v(outline), width=width * SS)

    def line(self, pts, val, width=2, glow=0):
        self.d.line(self.P(pts), fill=v(val), width=max(1, int(width * SS)), joint="curve")
        if glow:
            self.gd.line(self.P(pts), fill=v(glow), width=max(1, int(width * SS * 5)))

    def ellipse(self, box, val=None, outline=None, width=1):
        x0, y0, x1, y1 = box
        self.d.ellipse(
            [x0 * SS, y0 * SS, x1 * SS, y1 * SS],
            fill=None if val is None else v(val),
            outline=None if outline is None else v(outline),
            width=int(width * SS),
        )

    def rect(self, box, val, outline=None, width=1, radius=0):
        x0, y0, x1, y1 = box
        self.d.rounded_rectangle(
            [x0 * SS, y0 * SS, x1 * SS, y1 * SS],
            radius=radius * SS,
            fill=None if val is None else v(val),
            outline=None if outline is None else v(outline),
            width=int(width * SS),
        )

    def text(self, xy, s, size, val, face="serif", anchor="la"):
        self.d.text((xy[0] * SS, xy[1] * SS), s, font=font(face, size * SS), fill=v(val), anchor=anchor)

    def light(self, cx, cy, r, amt):
        """Soft radial light: glows the ground and shapes the lighting pass."""
        self.lights.append((cx, cy, r))
        yy, xx = np.mgrid[0 : H * SS : SS * 4, 0 : W * SS : SS * 4]
        g = np.exp(-(((xx / SS - cx) ** 2 + (yy / SS - cy) ** 2) / (2 * r * r))) * amt
        layer = Image.fromarray((g * 255).clip(0, 255).astype("uint8")).resize(self.img.size, Image.BILINEAR)
        self.glow = Image.fromarray(np.maximum(np.asarray(self.glow), np.asarray(layer)))
        self.gd = ImageDraw.Draw(self.glow)

    def paste_quad(self, tex, quad, opacity=1.0):
        """Warp a flat texture (L image) onto a quadrilateral: TL, TR, BR, BL."""
        tw, th = tex.size
        dst = [(x * SS, y * SS) for x, y in quad]
        src = [(0, 0), (tw, 0), (tw, th), (0, th)]
        coeffs = perspective_coeffs(dst, src)
        warped = tex.transform(self.img.size, Image.PERSPECTIVE, coeffs, Image.BICUBIC)
        mask = Image.new("L", tex.size, int(255 * opacity)).transform(self.img.size, Image.PERSPECTIVE, coeffs, Image.BILINEAR)
        self.img.paste(warped, (0, 0), mask)

    def value(self):
        base = self.img.filter(ImageFilter.GaussianBlur(0.6 * SS)).resize((W, H), Image.LANCZOS)
        glow = self.glow.resize((W, H), Image.BILINEAR).filter(ImageFilter.GaussianBlur(20))
        a = np.asarray(base, dtype=np.float32) / 255
        g = np.asarray(glow, dtype=np.float32) / 255
        # lighting pass: surfaces fall off away from the light, corners sink
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        lm = np.zeros((H, W), dtype=np.float32)
        for cx, cy, r in self.lights or [(W * 0.7, H * 0.4, 500)]:
            lm = np.maximum(lm, np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * (r * 1.35) ** 2)))
        vignette = 1 - 0.55 * (((xx - W * 0.66) / (W * 0.8)) ** 2 + ((yy - H * 0.45) / (H * 0.9)) ** 2)
        a = a * (0.28 + 0.9 * lm) * np.clip(vignette, 0.25, 1)
        a = np.clip(a + g * 0.6 * (1 - a), 0, 1)
        return a


def perspective_coeffs(dst, src):
    """Coefficients mapping output (dst) points back to texture (src) points."""
    m = []
    for (x, y), (u, w) in zip(dst, src):
        m.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        m.append([0, 0, 0, x, y, 1, -w * x, -w * y])
    A = np.array(m, dtype=np.float64)
    B = np.array(src, dtype=np.float64).reshape(8)
    return np.linalg.solve(A, B).tolist()


def tex(w, h, val=0.0):
    im = Image.new("L", (int(w), int(h)), v(val))
    return im, ImageDraw.Draw(im)


def lerp(a, b, t):
    return a + (b - a) * t


def quad_point(q, u, t):
    (ax, ay), (bx, by), (cx, cy), (dx, dy) = q
    top = (lerp(ax, bx, u), lerp(ay, by, u))
    bot = (lerp(dx, cx, u), lerp(dy, cy, u))
    return (lerp(top[0], bot[0], t), lerp(top[1], bot[1], t))


def iso_box(s, x, y, w, d, h, top=0.62, left=0.34, right=0.2, edge=None):
    """Isometric box whose bottom-front corner sits at (x, y)."""
    c, sn = math.cos(math.radians(30)), math.sin(math.radians(30))
    fl = (x - w * c, y - w * sn)
    fr = (x + d * c, y - d * sn)
    back = (fl[0] + d * c, fl[1] - d * sn)
    up = lambda p: (p[0], p[1] - h)
    s.poly([fl, (x, y), up((x, y)), up(fl)], left)
    s.poly([(x, y), fr, up(fr), up((x, y))], right)
    s.poly([up(fl), up((x, y)), up(fr), up(back)], top)
    if edge is not None:
        s.line([up(fl), up((x, y)), up(fr)], edge, 1.5)
        s.line([(x, y), up((x, y))], edge, 1.5)
    return {"fl": fl, "fr": fr, "front": (x, y), "back": back, "top": [up(fl), up((x, y)), up(fr), up(back)]}


def ground(s, horizon=700, near=0.16, far=0.04):
    for i in range(H - horizon):
        t = i / (H - horizon)
        s.line([(0, horizon + i), (W, horizon + i)], lerp(far, near, t), 1)


# -------------------------------------------------------------- textures ---


def chart_tex(seed, w=640, h=400, candles=34):
    rnd = random.Random(seed)
    im, d = tex(w, h, 0.2)
    for gx in range(0, w, 80):
        d.line([(gx, 0), (gx, h)], fill=v(0.32), width=2)
    for gy in range(0, h, 64):
        d.line([(0, gy), (w, gy)], fill=v(0.32), width=2)
    px = h * 0.55
    step = (w - 60) / candles
    closes = []
    for i in range(candles):
        o = px
        px += rnd.uniform(-22, 20) - (i / candles) * 3
        px = min(h - 60, max(70, px))
        c = px
        hi, lo = min(o, c) - rnd.uniform(4, 20), max(o, c) + rnd.uniform(4, 20)
        x = 30 + i * step
        d.line([(x + step * 0.3, hi), (x + step * 0.3, lo)], fill=v(0.95), width=3)
        box = [x + step * 0.05, min(o, c), x + step * 0.55, max(o, c) + 2]
        if c < o:
            d.rectangle(box, outline=v(1), width=3)
        else:
            d.rectangle(box, fill=v(0.92))
        closes.append((x + step * 0.3, c))
    d.line([(x, y - 34) for x, y in closes], fill=v(0.7), width=4)
    d.text((18, 12), rnd.choice(["NVDA  131.42", "SPX  5,412.8", "EURUSD 1.0873", "US10Y 4.21%", "BTC  64,120"]), font=font("mono-b", 26), fill=v(0.9))
    for i in range(5):
        d.rectangle([w - 120, 60 + i * 26, w - 20, 72 + i * 26], fill=v(rnd.uniform(0.3, 0.7)))
    return im


def page_tex(seed, w=600, h=780, title=None, seal=False, sign=False, highlight=0, base=0.62, cols=1):
    rnd = random.Random(seed)
    im, d = tex(w, h, base)
    y = 70
    if title:
        d.text((w / 2, 60), title, font=font("serif-b", 42), fill=v(0.18), anchor="mt")
        d.line([(60, 120), (w - 60, 120)], fill=v(0.25), width=3)
        y = 160
    hl = set(rnd.sample(range(6, 30), highlight)) if highlight else set()
    row = 0
    colw = (w - 120 - (cols - 1) * 30) / cols
    while y < h - (180 if sign else 70):
        for ci in range(cols):
            x0 = 60 + ci * (colw + 30)
            lw = colw * (rnd.uniform(0.55, 0.98) if rnd.random() < 0.2 else 1)
            if row in hl:
                d.rectangle([x0 - 8, y - 8, x0 + lw + 8, y + 16], fill=v(0.9))
            d.rectangle([x0, y, x0 + lw, y + 8], fill=v(0.3))
        y += 30 if rnd.random() > 0.12 else 56
        row += 1
    if seal:
        cx, cy = w - 140, h - 120
        for r, val in ((66, 0.3), (58, base), (50, 0.35), (36, base)):
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=v(val))
    if sign:
        d.line([(60, h - 110), (w * 0.55, h - 110)], fill=v(0.25), width=2)
        pts = [(80 + i * 7, h - 140 + math.sin(i * 0.7) * 16 - i * 0.6) for i in range(38)]
        d.line(pts, fill=v(0.15), width=4, joint="curve")
    return im


def ledger_tex(seed, w=700, h=860):
    rnd = random.Random(seed)
    im, d = tex(w, h, 0.64)
    for y in range(120, h - 40, 34):
        d.line([(30, y), (w - 30, y)], fill=v(0.4), width=1)
    for x in (120, 420, 560):
        d.line([(x, 80), (x, h - 40)], fill=v(0.3), width=2)
    d.text((40, 36), "GENERAL LEDGER", font=font("serif-b", 32), fill=v(0.2))
    mono = font("mono", 24)
    for i, y in enumerate(range(128, h - 70, 34)):
        d.text((36, y), f"06/{(i % 28) + 1:02d}", font=mono, fill=v(0.22))
        d.rectangle([140, y + 8, 140 + rnd.uniform(90, 260), y + 16], fill=v(0.35))
        amt = f"{rnd.uniform(200, 98000):,.2f}"
        d.text((550, y), amt, font=mono, fill=v(0.18), anchor="ra")
        if rnd.random() < 0.7:
            d.line([(598, y + 12), (608, y + 22), (626, y - 2)], fill=v(0.12), width=4)
    return im


def facade_tex(seed, w=260, h=900, lit=0.3, cols=5):
    rnd = random.Random(seed)
    im, d = tex(w, h, 0.22)
    gw = w / cols
    for r in range(int(h / 34)):
        for c in range(cols):
            val = rnd.uniform(0.55, 0.9) if rnd.random() < lit else rnd.uniform(0.08, 0.16)
            d.rectangle([c * gw + 6, r * 34 + 8, (c + 1) * gw - 6, r * 34 + 28], fill=v(val))
    return im


def spines_tex(seed, w=900, h=300, labels=()):
    rnd = random.Random(seed)
    im, d = tex(w, h, 0.05)
    x = 0
    li = 0
    while x < w:
        bw = rnd.uniform(26, 58)
        bh = rnd.uniform(0.72, 0.98) * h
        val = rnd.uniform(0.28, 0.55)
        d.rectangle([x + 2, h - bh, x + bw, h], fill=v(val))
        for by in (h - bh + 18, h - 28):
            d.rectangle([x + 6, by, x + bw - 4, by + 5], fill=v(val + 0.25))
        x += bw + 2
        li += 1
    return im


def rack_tex(seed, w=300, h=620):
    rnd = random.Random(seed)
    im, d = tex(w, h, 0.18)
    for y in range(20, h - 20, 44):
        d.rectangle([18, y, w - 18, y + 34], fill=v(0.3))
        for k in range(6):
            d.rectangle([34 + k * 22, y + 12, 46 + k * 22, y + 22], fill=v(0.12))
        d.ellipse([w - 60, y + 11, w - 48, y + 23], fill=v(0.95 if rnd.random() < 0.6 else 0.4))
        d.ellipse([w - 40, y + 11, w - 28, y + 23], fill=v(0.9 if rnd.random() < 0.4 else 0.35))
    return im


def gear_points(cx, cy, r, teeth, depth=0.14, rot=0.0):
    pts = []
    n = teeth * 4
    for i in range(n):
        a = rot + i / n * math.tau
        phase = i % 4
        rr = r * (1 + depth) if phase in (1, 2) else r
        pts.append((cx + math.cos(a) * rr, cy + math.sin(a) * rr))
    return pts


# ---------------------------------------------------------------- scenes ---


def scene_trading(s):
    s.light(1060, 330, 470, 0.6)
    # a wall of screens, the nearest on the right
    cols = [(470, 0.7), (760, 0.9), (1090, 1.1), (1460, 1.3)]
    for ci, (cx, sc) in enumerate(cols):
        for row in range(2):
            mw, mh = 290 * sc, 190 * sc
            top = 110 + row * (mh + 22 * sc) - (sc - 1) * 120
            skew = (1.3 - sc) * 34
            q = [(cx - mw / 2, top + skew), (cx + mw / 2, top), (cx + mw / 2, top + mh), (cx - mw / 2, top + mh - skew)]
            bez = [(q[0][0] - 12, q[0][1] - 12), (q[1][0] + 12, q[1][1] - 12), (q[2][0] + 12, q[2][1] + 12), (q[3][0] - 12, q[3][1] + 12)]
            s.poly(bez, 0.05)
            s.paste_quad(chart_tex(ci * 7 + row), q)
            s.gd.polygon(s.P(q), fill=v(0.55))
    # desk
    s.poly([(300, 700), (1536, 650), (1536, 1024), (180, 1024)], 0.14)
    s.line([(300, 700), (1536, 650)], 0.7, 4, glow=0.4)
    for x, y in [(640, 770), (980, 752)]:
        s.poly([(x, y), (x + 300, y - 12), (x + 330, y + 40), (x + 20, y + 52)], 0.26)
        for k in range(12):
            s.line([(x + 30 + k * 24, y + 8 - k * 0.4), (x + 40 + k * 24, y + 40 - k * 0.4)], 0.45, 2)
    # trader, seen from behind, lit by the screens
    bust(s, 1150, 360, 1.25, 0.03, 0.5)


def scene_risk(s):
    s.light(1080, 420, 460, 0.45)
    # loss distribution with the tail beyond VaR shaded
    base_y, x0, x1 = 470, 640, 1500
    mu, sig = 960, 150
    curve = []
    for k in range(121):
        x = lerp(x0, x1, k / 120)
        z = (x - mu) / sig
        y = base_y - 330 * math.exp(-z * z / 2) * (1 + 0.25 * max(0, z) ** 1.2)
        curve.append((x, y))
    var_x = 1250
    tail = [p for p in curve if p[0] >= var_x]
    s.poly([(var_x, base_y)] + tail + [(x1, base_y)], 0.45)
    s.gd.polygon(s.P([(var_x, base_y)] + tail + [(x1, base_y)]), fill=v(0.6))
    s.line(curve, 0.75, 5, glow=0.35)
    s.line([(x0, base_y), (x1, base_y)], 0.35, 2)
    s.line([(var_x, base_y + 10), (var_x, 150)], 0.85, 3)
    s.text((var_x + 16, 150), "VaR 95%", 34, 0.85, "mono-b")
    for k in range(9):
        x = lerp(x0, x1, k / 8)
        s.line([(x, base_y), (x, base_y + 12)], 0.35, 2)
    # isometric exposure towers
    rnd = random.Random(4)
    for gy in range(6, -1, -1):
        for gx in range(7):
            x = 760 + gx * 70 - gy * 70
            y = 990 - gx * 40 - gy * 40
            hot = math.exp(-(((gx - 4.5) ** 2 + (gy - 2) ** 2) / 5))
            h = 24 + hot * 250 + rnd.uniform(0, 30)
            b = iso_box(s, x + 400, y, 54, 54, h, top=0.3 + hot * 0.6, left=0.14 + hot * 0.3, right=0.08 + hot * 0.2)
            if hot > 0.7:
                s.gd.polygon(s.P(b["top"]), fill=v(0.9))


def scene_compliance(s):
    s.light(1080, 480, 460, 0.45)
    ground(s, 620, 0.1, 0.03)
    for i, (dx, dy, rot) in enumerate([(0, 40, -8), (60, 10, 4), (20, -20, -2)]):
        base = [(620 + dx, 560 + dy), (1180 + dx, 480 + dy + rot), (1420 + dx, 900 + dy), (800 + dx, 1010 + dy)]
        s.paste_quad(page_tex(i + 11, title="DISCLOSURE" if i == 2 else None, seal=i == 2, base=0.5 + i * 0.07), base)
    # magnifier
    cx, cy, r = 1090, 520, 210
    lens = Image.new("L", (W * SS, H * SS), 0)
    ld = ImageDraw.Draw(lens)
    ld.ellipse([(cx - r) * SS, (cy - r) * SS, (cx + r) * SS, (cy + r) * SS], fill=255)
    zoom = page_tex(99, 700, 700, highlight=3, base=0.78).resize((int(2 * r * SS), int(2 * r * SS)))
    layer = Image.new("L", (W * SS, H * SS), 0)
    layer.paste(zoom, (int((cx - r) * SS), int((cy - r) * SS)))
    s.img.paste(layer, (0, 0), lens)
    s.ellipse((cx - r, cy - r, cx + r, cy + r), outline=0.85, width=26)
    s.ellipse((cx - r + 18, cy - r + 18, cx + r - 18, cy + r - 18), outline=0.35, width=6)
    s.gd.ellipse([(cx - r) * SS, (cy - r) * SS, (cx + r) * SS, (cy + r) * SS], outline=v(0.9), width=40 * SS)
    a = math.radians(40)
    hx, hy = cx + math.cos(a) * (r + 10), cy + math.sin(a) * (r + 10)
    L, T = 300, 36
    nx, ny = -math.sin(a) * T, math.cos(a) * T
    s.poly([(hx + nx, hy + ny), (hx + math.cos(a) * L + nx, hy + math.sin(a) * L + ny), (hx + math.cos(a) * L - nx, hy + math.sin(a) * L - ny), (hx - nx, hy - ny)], 0.3)
    s.line([(hx + nx * 0.5, hy + ny * 0.5), (hx + math.cos(a) * L + nx * 0.5, hy + math.sin(a) * L + ny * 0.5)], 0.6, 5)


def scene_wealth(s):
    s.light(1120, 380, 480, 0.5)
    ground(s, 760, 0.12, 0.04)
    # rising line
    pts = [(560 + i * 50, 640 - (i ** 1.35) * 14 + math.sin(i * 1.3) * 20) for i in range(20)]
    s.line(pts, 0.8, 5, glow=0.6)
    s.poly([pts[-1], (pts[-1][0] - 40, pts[-1][1] + 6), (pts[-1][0] - 12, pts[-1][1] + 36)], 0.85)
    # coin stacks
    for k, (x, n) in enumerate([(700, 5), (860, 9), (1030, 14), (1210, 20), (1400, 27)]):
        rx, ry, th = 70, 24, 13
        base_y = 930 - k * 6
        for i in range(n):
            y = base_y - i * th
            s.poly([(x - rx, y), (x + rx, y), (x + rx, y + th), (x - rx, y + th)], 0.3 if i % 2 else 0.24)
            s.ellipse((x - rx, y + th - ry, x + rx, y + th + ry), 0.28)
        y = base_y - n * th
        s.ellipse((x - rx, y + th - ry, x + rx, y + th + ry), 0.68, outline=0.9, width=3)
        s.ellipse((x - rx + 18, y + th - ry + 7, x + rx - 18, y + th + ry - 7), outline=0.45, width=3)
        for i in range(n):
            yy = base_y - i * th + th
            s.line([(x - rx, yy), (x + rx, yy)], 0.5, 1)
    # statement card
    s.paste_quad(page_tex(51, title="PORTFOLIO", base=0.55, cols=2), [(1180, 120), (1480, 170), (1440, 520), (1130, 470)], 0.9)


def scene_accounting(s):
    s.light(1060, 520, 480, 0.45)
    ground(s, 520, 0.1, 0.03)
    spine_top, spine_bot = (1010, 330), (960, 980)
    left_page = [(560, 420), spine_top, spine_bot, (430, 1024)]
    right_page = [spine_top, (1480, 300), (1536, 1024), spine_bot]
    s.poly([(540, 440), (1500, 320), (1536, 1024), (410, 1024)], 0.08)
    s.paste_quad(ledger_tex(3), left_page)
    s.paste_quad(ledger_tex(8), right_page)
    s.line([spine_top, spine_bot], 0.08, 10)
    # pencil
    a = math.radians(-24)
    x0, y0, L, T = 620, 360, 520, 14
    nx, ny = -math.sin(a) * T, math.cos(a) * T
    ex, ey = x0 + math.cos(a) * L, y0 + math.sin(a) * L
    s.poly([(x0 + nx, y0 + ny), (ex + nx, ey + ny), (ex - nx, ey - ny), (x0 - nx, y0 - ny)], 0.55)
    s.poly([(x0 + nx, y0 + ny), (x0 - nx, y0 - ny), (x0 - math.cos(a) * 60, y0 - math.sin(a) * 60)], 0.8)
    # calculator
    q = [(1210, 520), (1470, 470), (1520, 820), (1250, 880)]
    calc, cd = tex(260, 360, 0.2)
    cd.rectangle([20, 20, 240, 90], fill=v(0.55))
    cd.text((226, 30), "412,806.55", font=font("mono-b", 30), fill=v(0.12), anchor="ra")
    for r in range(5):
        for c in range(4):
            cd.rounded_rectangle([20 + c * 56, 110 + r * 48, 64 + c * 56, 146 + r * 48], 6, fill=v(0.45 if c < 3 else 0.7))
    s.paste_quad(calc, q)


def scene_lms(s):
    s.light(1080, 420, 460, 0.5)
    # transit lines behind
    for k, off in enumerate((0, 70, 140)):
        pts = [(520, 260 + off), (820, 260 + off), (900, 180 + off), (1240, 180 + off), (1320, 260 + off), (1536, 260 + off)]
        s.line(pts, 0.28 + k * 0.08, 14)
        for p in pts[1:-1]:
            s.ellipse((p[0] - 16, p[1] - 16, p[0] + 16, p[1] + 16), 0.1, outline=0.6, width=6)
    ground(s, 800, 0.12, 0.05)
    # books
    y = 960
    for i, (w, h, val) in enumerate([(560, 70, 0.3), (520, 64, 0.4), (540, 72, 0.34)]):
        b = iso_box(s, 1080 + i * 10, y - i * 72, w * 0.5, w * 0.62, h, top=0.62, left=val, right=val - 0.12)
        s.line([b["front"], (b["front"][0], b["front"][1] - h)], 0.6, 2)
        s.text((b["fl"][0] + 40, b["fl"][1] - h * 0.62 - 20), ["CURRICULUM", "PEDAGOGY", "ASSESSMENT"][i], 26, 0.75, "serif")
    top_y = y - 3 * 72 - 24
    cx = 1110
    board = [(cx - 300, top_y - 40), (cx, top_y - 190), (cx + 320, top_y - 40), (cx, top_y + 110)]
    s.poly([(cx - 150, top_y), (cx + 150, top_y), (cx + 150, top_y + 90), (cx - 150, top_y + 90)], 0.2)
    s.ellipse((cx - 150, top_y + 50, cx + 150, top_y + 130), 0.22)
    s.poly(board, 0.5, outline=0.85, width=3)
    s.gd.polygon(s.P(board), fill=v(0.5))
    s.ellipse((cx - 16, top_y - 56, cx + 16, top_y - 24), 0.85)
    s.line([(cx, top_y - 40), (cx + 250, top_y - 20), (cx + 262, top_y + 150)], 0.75, 5)
    s.poly([(cx + 248, top_y + 140), (cx + 278, top_y + 140), (cx + 290, top_y + 230), (cx + 236, top_y + 230)], 0.7)


def scene_api(s):
    s.light(1100, 440, 460, 0.5)
    ground(s, 760, 0.12, 0.04)
    racks = []
    for i, x in enumerate((760, 980, 1200)):
        b = iso_box(s, x, 900 - i * 30, 90, 150, 520, top=0.45, left=0.12, right=0.08)
        fl, front = b["fl"], b["front"]
        q = [(fl[0], fl[1] - 520), (front[0], front[1] - 520), front, fl]
        s.paste_quad(rack_tex(i), q)
        racks.append(b)
    nodes = [(640, 250), (1000, 150), (1380, 230), (1470, 560)]
    for i, (nx, ny) in enumerate(nodes):
        hexp = [(nx + math.cos(a) * 60, ny + math.sin(a) * 60) for a in [math.radians(30 + 60 * k) for k in range(6)]]
        start = racks[min(i, 2)]["top"][2]
        mid = ((start[0] + nx) / 2, min(start[1], ny) - 80)
        curve = [(lerp(lerp(start[0], mid[0], t), lerp(mid[0], nx, t), t), lerp(lerp(start[1], mid[1], t), lerp(mid[1], ny, t), t)) for t in [k / 30 for k in range(31)]]
        s.line(curve, 0.55, 5, glow=0.35)
        s.poly(hexp, 0.2, outline=0.9, width=5)
        s.gd.polygon(s.P(hexp), fill=v(0.6))
        s.text((nx, ny), ["{ }", "</>", "API", "⇄"][i], 38, 0.9, "mono-b", anchor="mm")


def envelope(s, cx, cy, w, rot, val):
    h = w * 0.62
    a = math.radians(rot)
    def R(x, y):
        return (cx + x * math.cos(a) - y * math.sin(a), cy + x * math.sin(a) + y * math.cos(a))
    body = [R(-w / 2, -h / 2), R(w / 2, -h / 2), R(w / 2, h / 2), R(-w / 2, h / 2)]
    s.poly(body, val)
    s.line([R(-w / 2, -h / 2), R(0, h * 0.1), R(w / 2, -h / 2)], min(1, val + 0.3), max(2, w / 90))
    s.line([R(-w / 2, h / 2), R(-w * 0.1, 0), ], val - 0.1, max(1, w / 160))
    s.line([R(w / 2, h / 2), R(w * 0.1, 0)], val - 0.1, max(1, w / 160))
    return body


def scene_email(s):
    s.light(1100, 420, 480, 0.5)
    rnd = random.Random(21)
    for i in range(16):
        t = i / 15
        x = lerp(520, 1380, t) + rnd.uniform(-40, 40)
        y = lerp(620, 330, t) + math.sin(i * 1.7) * 120
        w = lerp(60, 280, t ** 1.4)
        s.line([(x - w * 1.6, y + w * 0.3), (x - w * 0.6, y + w * 0.05)], 0.25 + t * 0.2, max(1, w / 60))
        body = envelope(s, x, y, w, rnd.uniform(-18, 12), 0.25 + t * 0.45)
        if t > 0.75:
            s.gd.polygon(s.P(body), fill=v(0.4))
    # open letter in the foreground
    s.poly([(1080, 760), (1480, 700), (1536, 1024), (1120, 1024)], 0.3)
    s.paste_quad(page_tex(5, 520, 420, base=0.7), [(1130, 600), (1450, 560), (1490, 860), (1150, 900)])
    s.poly([(1080, 760), (1300, 880), (1480, 700), (1536, 1024), (1120, 1024)], 0.36)


def scene_docauto(s):
    s.light(1080, 420, 480, 0.5)
    ground(s, 820, 0.1, 0.04)
    cx, cy = 1120, 560
    for i, rot in enumerate((-26, -14, -3, 8)):
        a = math.radians(rot)
        w, h = 430, 560
        def R(x, y):
            return (cx + 120 * i - 180 + x * math.cos(a) - y * math.sin(a), cy + x * math.sin(a) + y * math.cos(a))
        q = [R(-w / 2, -h / 2), R(w / 2, -h / 2), R(w / 2, h / 2), R(-w / 2, h / 2)]
        s.poly([(x + 14, y + 18) for x, y in q], 0.04)
        s.paste_quad(page_tex(30 + i, title="AGREEMENT" if i == 3 else None, highlight=3 if i == 3 else 0, base=0.42 + i * 0.1, sign=i == 3), q)
    rnd = random.Random(9)
    for k in range(14):
        t = k / 13
        x, y = lerp(520, 980, t), 380 + math.sin(k * 1.1) * 150
        bw = rnd.uniform(40, 120)
        s.rect((x, y, x + bw, y + 16), 0.35 + t * 0.5, radius=4)
        s.gd.rectangle([x * SS, y * SS, (x + bw) * SS, (y + 16) * SS], fill=v(0.5 * t))


def scene_kb(s):
    s.light(1120, 360, 460, 0.55)
    ground(s, 800, 0.1, 0.03)
    spine = (1080, 760)
    lp = [(640, 700), (1060, 640), spine, (600, 900)]
    rp = [(1100, 640), (1500, 690), (1540, 900), spine]
    s.poly([(580, 930), (1080, 790), (1536, 930), (1536, 1000), (1080, 850), (560, 1000)], 0.2)
    s.paste_quad(page_tex(71, 500, 360, base=0.62), lp)
    s.paste_quad(page_tex(72, 500, 360, base=0.66), rp)
    rnd = random.Random(33)
    pts = []
    for i in range(70):
        r = rnd.uniform(40, 330) ** 1.0
        a = rnd.uniform(0, math.tau)
        x = 1080 + math.cos(a) * r * 1.25
        y = 330 + math.sin(a) * r * 0.75 - (330 - r) * 0.2
        pts.append((x, y, rnd.random()))
    for i, (x, y, z) in enumerate(pts):
        for j in range(i + 1, len(pts)):
            x2, y2, _ = pts[j]
            if math.hypot(x - x2, y - y2) < 95:
                s.line([(x, y), (x2, y2)], 0.25 + 0.2 * z, 1.4)
    for x, y, z in pts:
        r = 5 + z * 9
        s.ellipse((x - r, y - r, x + r, y + r), 0.5 + z * 0.45)
        s.gd.ellipse([(x - r * 3) * SS, (y - r * 3) * SS, (x + r * 3) * SS, (y + r * 3) * SS], fill=v(0.6 * z))
    for k in range(9):
        x = lerp(760, 1400, k / 8)
        s.line([(x, 700 - abs(k - 4) * 8), (lerp(x, 1080, 0.3), 560)], 0.3, 2)


def scene_realestate(s):
    s.light(1100, 300, 440, 0.55)
    ground(s, 900, 0.14, 0.06)
    # back row, darker and shorter
    for i, (x, w, h) in enumerate([(520, 150, 360), (700, 120, 470), (1330, 160, 420), (1480, 120, 520)]):
        s.poly([(x, 910 - h), (x + w, 910 - h), (x + w, 910), (x, 910)], 0.1)
        s.paste_quad(facade_tex(40 + i, int(w), int(h), lit=0.12, cols=4), [(x + 8, 918 - h), (x + w - 8, 918 - h), (x + w - 8, 910), (x + 8, 910)], 0.55)
    # front row with a side face for depth
    towers = [(600, 200, 520, 0.22, 5), (840, 230, 700, 0.3, 6), (1090, 250, 740, 0.5, 6), (1370, 210, 600, 0.28, 5)]
    for i, (x, w, h, lit, cols) in enumerate(towers):
        top = 930 - h
        side_w = 46
        s.poly([(x + w, top), (x + w + side_w, top + 22), (x + w + side_w, 930), (x + w, 930)], 0.07)
        s.poly([(x, top), (x + side_w, top - 22), (x + w + side_w, top - 22), (x + w, top)], 0.3)
        s.paste_quad(facade_tex(i, int(w), int(h), lit=lit, cols=cols), [(x, top), (x + w, top), (x + w, 930), (x, 930)])
        s.line([(x, top), (x + w, top)], 0.7, 3)
        if i == 2:
            mid = x + w / 2
            s.poly([(x + 24, top - 10), (mid + 23, top - 170), (x + w - 2, top - 10)], 0.55)
            s.line([(mid + 23, top - 170), (mid + 23, top - 270)], 0.85, 5, glow=0.9)
            s.gd.rectangle([x * SS, top * SS, (x + w) * SS, 930 * SS], fill=v(0.3))
    s.poly([(0, 930), (W, 930), (W, H), (0, H)], 0.12)
    for k in range(14):
        x = 480 + k * 80
        s.line([(x, 975), (x + 44, 975)], 0.45, 3)


def scene_legaldoc(s):
    s.light(1060, 520, 460, 0.45)
    ground(s, 560, 0.1, 0.03)
    q = [(700, 300), (1320, 220), (1500, 1024), (760, 1024)]
    s.poly([(x + 30, y + 30) for x, y in q], 0.04)
    s.paste_quad(page_tex(41, 620, 900, title="CONTRACT", seal=True, sign=True, base=0.6), q)
    # fountain pen, diagonal
    a = math.radians(-38)
    tipx, tipy = 1010, 830
    L = 760
    def along(d, off):
        return (tipx + math.cos(a) * d - math.sin(a) * off, tipy + math.sin(a) * d + math.cos(a) * off)
    s.poly([along(0, 0), along(90, -26), along(150, -30), along(150, 30), along(90, 26)], 0.78)
    s.line([along(8, 0), along(100, 0)], 0.2, 3)
    s.ellipse((along(96, 0)[0] - 7, along(96, 0)[1] - 7, along(96, 0)[0] + 7, along(96, 0)[1] + 7), 0.2)
    s.poly([along(150, -36), along(L, -44), along(L + 30, 0), along(L, 44), along(150, 36)], 0.2)
    s.line([along(170, -30), along(L - 10, -38)], 0.55, 4)
    for d in (260, 280, 620):
        s.poly([along(d, -40), along(d + 14, -41), along(d + 14, 41), along(d, 40)], 0.7)
    s.gd.line(s.P([along(0, 0), along(150, 0)]), fill=v(0.9), width=60 * SS)


def scene_workflow(s):
    s.light(1080, 440, 460, 0.5)
    gears = [(1000, 520, 190, 18, 0.0, 0.5), (1300, 330, 130, 12, 0.13, 0.38), (1290, 760, 150, 14, 0.1, 0.44), (780, 260, 90, 9, 0.2, 0.3)]
    for cx, cy, r, teeth, rot, val in gears:
        s.poly(gear_points(cx, cy, r, teeth, rot=rot), val, outline=min(1, val + 0.35), width=3)
        s.ellipse((cx - r * 0.72, cy - r * 0.72, cx + r * 0.72, cy + r * 0.72), val - 0.2)
        for k in range(6):
            ang = rot + k * math.tau / 6
            s.line([(cx, cy), (cx + math.cos(ang) * r * 0.72, cy + math.sin(ang) * r * 0.72)], val + 0.1, r * 0.1)
        s.ellipse((cx - r * 0.2, cy - r * 0.2, cx + r * 0.2, cy + r * 0.2), val + 0.3)
        s.gd.polygon(s.P(gear_points(cx, cy, r, teeth, rot=rot)), fill=v(val))
    # flow ribbon with checkpoints
    pts = [(520, 860), (700, 820), (860, 900), (1060, 860), (1480, 940)]
    curve = []
    for i in range(len(pts) - 1):
        for t in [k / 20 for k in range(20)]:
            curve.append((lerp(pts[i][0], pts[i + 1][0], t), lerp(pts[i][1], pts[i + 1][1], t) + math.sin(t * math.pi) * -20))
    s.line(curve, 0.55, 8, glow=0.4)
    for x, y in pts[1:-1]:
        s.ellipse((x - 26, y - 26, x + 26, y + 26), 0.1, outline=0.85, width=5)
        s.line([(x - 10, y), (x - 2, y + 9), (x + 12, y - 9)], 0.9, 5)


def bust_outline(cx, cy, sc):
    """Head-and-shoulders silhouette; (cx, cy) is the top of the head."""
    pts = []
    hw, hh = 62 * sc, 84 * sc
    hc = (cx, cy + hh)
    for k in range(0, 181, 6):  # crown, from right ear over to left ear
        a = math.radians(k)
        pts.append((hc[0] + math.cos(a) * hw, hc[1] - math.sin(a) * hh))
    # left jaw, neck, shoulder
    pts += [
        (cx - hw * 0.92, cy + hh * 1.35),
        (cx - hw * 0.55, cy + hh * 1.85),
        (cx - hw * 0.62, cy + hh * 2.2),
    ]
    for k in range(0, 11):
        t = k / 10
        pts.append((lerp(cx - hw * 0.62, cx - 270 * sc, t ** 0.7), lerp(cy + hh * 2.2, cy + hh * 2.2 + 120 * sc, t ** 1.6)))
    pts += [(cx - 300 * sc, cy + 900 * sc), (cx + 300 * sc, cy + 900 * sc)]
    for k in range(10, -1, -1):
        t = k / 10
        pts.append((lerp(cx + hw * 0.62, cx + 270 * sc, t ** 0.7), lerp(cy + hh * 2.2, cy + hh * 2.2 + 120 * sc, t ** 1.6)))
    pts += [(cx + hw * 0.62, cy + hh * 2.2), (cx + hw * 0.55, cy + hh * 1.85), (cx + hw * 0.92, cy + hh * 1.35)]
    return pts


def bust(s, cx, cy, sc, val=0.03, rim=0.55):
    pts = bust_outline(cx, cy, sc)
    if rim:
        s.poly([(x + (3 if x > cx else -3) * sc, y - 3 * sc) for x, y in pts], rim)
    s.poly(pts, val)


def person(s, cx, cy, scale, val):
    hr = 34 * scale
    s.ellipse((cx - hr, cy - hr, cx + hr, cy + hr), val)
    s.d.pieslice(
        [(cx - 80 * scale) * SS, (cy + 44 * scale) * SS, (cx + 80 * scale) * SS, (cy + 204 * scale) * SS],
        180, 360, fill=v(val),
    )


def scene_crm(s):
    s.light(1080, 440, 480, 0.5)
    people = [(1080, 420, 1.4, 0.62), (700, 260, 0.7, 0.32), (820, 640, 0.9, 0.4), (1380, 250, 0.85, 0.4), (1440, 640, 1.0, 0.45), (560, 520, 0.6, 0.28), (1240, 820, 0.75, 0.36), (960, 150, 0.55, 0.26)]
    cx, cy = people[0][0], people[0][1] + 60
    for x, y, sc, val in people[1:]:
        s.line([(cx, cy), (x, y + 50 * sc)], 0.3 + sc * 0.15, 2 + sc * 2, glow=0.2)
    for x, y, sc, val in sorted(people, key=lambda p: p[2]):
        person(s, x, y, sc, val)
        s.gd.ellipse([(x - 120 * sc) * SS, (y - 60 * sc) * SS, (x + 120 * sc) * SS, (y + 200 * sc) * SS], fill=v(val * 0.8))
    for bx, by, bw in ((1180, 250, 200), (640, 440, 150)):
        s.rect((bx, by, bx + bw, by + bw * 0.5), 0.55, radius=24)
        s.poly([(bx + 30, by + bw * 0.5), (bx + 70, by + bw * 0.5), (bx + 26, by + bw * 0.5 + 34)], 0.55)
        for k in range(3):
            s.rect((bx + 26, by + 22 + k * 24, bx + bw - 26 - k * 30, by + 32 + k * 24), 0.25, radius=4)
    ground(s, 960, 0.1, 0.04)



def scene_sis(s):
    """Student information systems: department records converge on one record."""
    dx = 70
    s.light(1100 + dx, 420, 480, 0.55)
    # campus hall behind: pediment, columns, steps
    s.poly([(760 + dx, 300), (1110 + dx, 170), (1460 + dx, 300)], 0.2)
    s.rect((760 + dx, 300, 1460 + dx, 330), 0.24)
    for k in range(8):
        x = 790 + dx + k * 92
        s.rect((x, 340, x + 34, 640), 0.16 + 0.03 * (k % 2))
        s.rect((x - 8, 330, x + 42, 344), 0.26)
    for k in range(4):
        s.rect((740 + dx - k * 20, 640 + k * 18, 1480 + dx + k * 20, 658 + k * 18), 0.12 + k * 0.02)
    ground(s, 720, 0.12, 0.04)
    # the unified record, front and centre
    rec = [(940 + dx, 420), (1290 + dx, 400), (1310 + dx, 860), (920 + dx, 880)]
    s.paste_quad(page_tex(81, 520, 700, title="STUDENT RECORD", highlight=4, base=0.72), rec)
    s.gd.polygon(s.P(rec), fill=v(0.45))
    hub = quad_point(rec, 0.5, 0.18)
    # departmental records around it, each wired into the record
    cards = [
        ((640 + dx, 380), "TRANSCRIPT"), ((630 + dx, 620), "FINANCIAL AID"), ((690 + dx, 840), "HEALTH"),
        ((1400, 330), "REGISTRAR"), ((1430, 600), "DEGREE AUDIT"), ((1410, 840), "FACULTY"),
    ]
    for i, ((cx, cy), label) in enumerate(cards):
        w, h = 170, 120
        q = [(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2 - 6), (cx + w / 2 + 4, cy + h / 2), (cx - w / 2 + 2, cy + h / 2 + 6)]
        s.paste_quad(page_tex(90 + i, 340, 240, base=0.5), q, 0.95)
        s.text((cx, cy - h / 2 - 22), label, 20, 0.7, "mono", anchor="mm")
        edge = (cx + (w / 2 if cx < hub[0] else -w / 2), cy)
        s.line([edge, (lerp(edge[0], hub[0], 0.5), edge[1]), hub], 0.55, 3, glow=0.35)
        s.ellipse((edge[0] - 7, edge[1] - 7, edge[0] + 7, edge[1] + 7), 0.9)
    s.ellipse((hub[0] - 14, hub[1] - 14, hub[0] + 14, hub[1] + 14), 0.95)
    s.gd.ellipse([(hub[0] - 60) * SS, (hub[1] - 60) * SS, (hub[0] + 60) * SS, (hub[1] + 60) * SS], fill=v(0.8))


def scene_enrollment(s):
    """Enrollment: applications pour into a funnel and leave as admissions."""
    s.light(1110, 380, 470, 0.55)
    ground(s, 760, 0.12, 0.04)
    rnd = random.Random(52)
    # incoming applications, fanned across the top
    for i in range(14):
        x = rnd.uniform(780, 1450)
        y = rnd.uniform(170, 330)
        a = rnd.uniform(-0.5, 0.5)
        w, h = rnd.uniform(110, 150), rnd.uniform(74, 96)
        c, sn = math.cos(a), math.sin(a)
        pts = [(x + dx * c - dy * sn, y + dx * sn + dy * c) for dx, dy in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2))]
        s.poly(pts, rnd.uniform(0.45, 0.75), outline=0.85, width=2)
        s.line([pts[0], ((pts[0][0] + pts[2][0]) / 2, (pts[0][1] + pts[2][1]) / 2), pts[1]], 0.3, 2)
    # the funnel
    top_l, top_r, neck_l, neck_r = (780, 400), (1440, 400), (1060, 600), (1160, 600)
    s.poly([top_l, top_r, neck_r, neck_l], 0.22)
    s.ellipse((780, 360, 1440, 440), 0.34, outline=0.8, width=4)
    for k in range(1, 6):
        t = k / 6
        l = (lerp(top_l[0], neck_l[0], t), lerp(top_l[1], neck_l[1], t))
        r = (lerp(top_r[0], neck_r[0], t), lerp(top_r[1], neck_r[1], t))
        s.line([l, r], 0.3 + t * 0.25, 2)
    s.rect((1060, 600, 1160, 680), 0.3)
    s.gd.rectangle([1070 * SS, 560 * SS, 1150 * SS, 720 * SS], fill=v(0.75))
    # stages printed on the funnel walls
    for k, label in enumerate(["APPLIED", "REVIEWED", "ADMITTED"]):
        t = (k + 0.6) / 3.2
        y = lerp(425, 590, t)
        s.text((lerp(800, 1070, t) - 20, y), label, 20, 0.75, "mono", anchor="rm")
    # the acceptance letter that comes out
    letter = [(990, 700), (1250, 692), (1262, 900), (982, 908)]
    s.paste_quad(page_tex(61, 520, 460, title="ADMITTED", seal=True, sign=True, base=0.74), letter)
    s.gd.polygon(s.P(letter), fill=v(0.5))


def house(s, x, y, w, h, roof, val=0.2, lit=0.6, rnd=None):
    """A gabled house whose bottom-left corner sits at (x, y)."""
    rnd = rnd or random
    s.poly([(x, y - h), (x + w, y - h), (x + w, y), (x, y)], val)
    s.poly([(x - 14, y - h), (x + w / 2, y - h - roof), (x + w + 14, y - h)], val + 0.12)
    s.line([(x - 14, y - h), (x + w / 2, y - h - roof), (x + w + 14, y - h)], 0.6, 3)
    for k in range(2):
        wx = x + w * (0.18 + k * 0.46)
        on = rnd.random() < lit
        s.rect((wx, y - h * 0.72, wx + w * 0.2, y - h * 0.42), 0.85 if on else 0.08)
        if on:
            s.gd.rectangle([wx * SS, (y - h * 0.8) * SS, (wx + w * 0.2) * SS, (y - h * 0.3) * SS], fill=v(0.5))
    s.rect((x + w * 0.42, y - h * 0.38, x + w * 0.58, y), 0.12)


def bubble(s, x, y, w, h, val, tail="left"):
    s.rect((x, y, x + w, y + h), val, radius=22)
    tx = x + 26 if tail == "left" else x + w - 26
    s.poly([(tx - 12, y + h - 2), (tx + 12, y + h - 2), (tx - (18 if tail == "left" else -18), y + h + 22)], val)
    for k in range(2):
        s.rect((x + 22, y + 20 + k * 22, x + w - 22 - k * 40, y + 30 + k * 22), 0.3, radius=4)


def scene_residential(s):
    """Residential: a street of homes, a for-sale sign, and a lead texting back."""
    rnd = random.Random(71)
    s.light(1140, 420, 470, 0.55)
    ground(s, 860, 0.13, 0.05)
    for i, (x, w, h, roof) in enumerate([(560, 170, 150, 90), (760, 210, 190, 120), (1300, 190, 170, 110), (1520, 160, 150, 90)]):
        house(s, x, 880, w, h, roof, 0.14 + i * 0.02, 0.5, rnd)
    # yard sign
    s.line([(1010, 900), (1010, 700)], 0.55, 6)
    s.line([(1010, 712), (1150, 712)], 0.55, 5)
    s.rect((1040, 726, 1140, 800), 0.75, radius=4)
    s.text((1090, 763), "SOLD", 30, 0.12, "serif-b", anchor="mm")
    # the phone, front and centre
    ph = (1130, 230, 1370, 700)
    s.rect((ph[0] - 10, ph[1] - 10, ph[2] + 10, ph[3] + 10), 0.08, radius=46)
    s.rect(ph, 0.2, radius=38)
    s.gd.rounded_rectangle([ph[0] * SS, ph[1] * SS, ph[2] * SS, ph[3] * SS], radius=38 * SS, fill=v(0.5))
    bubble(s, 1150, 290, 180, 74, 0.62, "left")
    bubble(s, 1170, 400, 180, 74, 0.9, "right")
    bubble(s, 1150, 510, 160, 74, 0.62, "left")
    s.ellipse((1230, 630, 1270, 670), 0.45)
    ground(s, 960, 0.12, 0.08)


def scene_feasibility(s):
    """Feasibility & development ERP: a parcel plan, a tower crane, and a pro forma."""
    s.light(1080, 420, 480, 0.55)
    ground(s, 760, 0.12, 0.04)
    # parcel grid in perspective
    for r in range(5):
        for c in range(6):
            x0 = 640 + c * 150 - r * 40
            y0 = 790 + r * 46
            val = 0.45 if (r, c) in {(1, 2), (1, 3), (2, 2), (2, 3)} else 0.16 + 0.03 * ((r + c) % 2)
            s.poly([(x0, y0), (x0 + 140, y0), (x0 + 100, y0 + 40), (x0 - 40, y0 + 40)], val, outline=0.4, width=1)
    s.gd.polygon(s.P([(860, 836), (1140, 836), (1060, 918), (780, 918)]), fill=v(0.6))
    # the building going up on the highlighted lots
    for k in range(7):
        y = 830 - k * 52
        s.rect((880, y - 46, 1080, y), 0.2 + 0.02 * k, outline=0.55, width=2)
        for c in range(5):
            s.rect((894 + c * 38, y - 36, 916 + c * 38, y - 14), 0.55 if (c + k) % 3 else 0.12)
    s.rect((880, 430, 1080, 466), 0.12, outline=0.5, width=2)
    # tower crane
    s.line([(1180, 900), (1180, 170)], 0.7, 8)
    for k in range(14):
        y = 900 - k * 52
        s.line([(1168, y), (1192, y - 52)], 0.45, 2)
    s.line([(760, 190), (1500, 190)], 0.75, 7)
    s.line([(1180, 120), (900, 190)], 0.55, 3)
    s.line([(1180, 120), (1440, 190)], 0.55, 3)
    s.rect((1430, 196, 1500, 240), 0.35)
    s.line([(980, 196), (980, 360)], 0.6, 2, glow=0.4)
    s.rect((950, 360, 1010, 396), 0.7)
    # the pro forma sheet
    pf = [(1260, 500), (1500, 486), (1512, 820), (1270, 834)]
    s.paste_quad(page_tex(33, 480, 680, title="PRO FORMA", highlight=3, base=0.72), pf)
    s.gd.polygon(s.P(pf), fill=v(0.45))


def scene_syndication(s):
    """Property CRM & syndication: investors wired to one asset, with a capital stack."""
    s.light(1100, 420, 480, 0.55)
    ground(s, 900, 0.12, 0.05)
    x, w, h = 1000, 220, 560
    hub = (x + w / 2, 560)
    people = [(640, 300, 0.7, 0.34), (600, 620, 0.8, 0.38), (760, 800, 0.6, 0.3), (1460, 250, 0.75, 0.36), (1480, 560, 0.8, 0.4)]
    # wires first, so the tower sits in front of them
    for px, py, sc, val in people:
        s.line([(px, py + 60 * sc), hub], 0.3 + sc * 0.2, 2 + sc * 2, glow=0.25)
    s.poly([(x + w, 340), (x + w + 50, 362), (x + w + 50, 900), (x + w, 900)], 0.08)
    s.poly([(x, 340), (x + 50, 318), (x + w + 50, 318), (x + w, 340)], 0.32)
    s.paste_quad(facade_tex(5, w, h, lit=0.45, cols=5), [(x, 340), (x + w, 340), (x + w, 900), (x, 900)])
    s.gd.rectangle([x * SS, 340 * SS, (x + w) * SS, 900 * SS], fill=v(0.3))
    for px, py, sc, val in people:
        person(s, px, py, sc, val)
    # capital stack: senior debt, mezzanine, equity
    yb = 900
    for hgt, val in [(170, 0.35), (110, 0.6), (70, 0.88)]:
        s.rect((1320, yb - hgt, 1400, yb), val, outline=0.8, width=2)
        yb -= hgt + 4


def scene_realestate_hub(s):
    """Real estate hub: towers, a crane, and a street of homes on one skyline."""
    rnd = random.Random(19)
    s.light(1100, 380, 500, 0.55)
    ground(s, 900, 0.13, 0.05)
    for i, (x, w, h, lit, cols) in enumerate([(700, 170, 560, 0.28, 5), (900, 210, 700, 0.45, 6), (1140, 160, 480, 0.25, 4)]):
        top = 920 - h
        s.poly([(x + w, top), (x + w + 40, top + 18), (x + w + 40, 920), (x + w, 920)], 0.07)
        s.paste_quad(facade_tex(60 + i, int(w), int(h), lit=lit, cols=cols), [(x, top), (x + w, top), (x + w, 920), (x, 920)])
        s.line([(x, top), (x + w, top)], 0.7, 3)
    s.gd.rectangle([900 * SS, 220 * SS, 1110 * SS, 920 * SS], fill=v(0.3))
    # crane over the skyline
    s.line([(1360, 920), (1360, 230)], 0.65, 7)
    for k in range(13):
        y = 920 - k * 53
        s.line([(1349, y), (1371, y - 53)], 0.42, 2)
    s.line([(1040, 250), (1560, 250)], 0.72, 6)
    s.line([(1360, 180), (1100, 250)], 0.5, 3)
    s.line([(1360, 180), (1520, 250)], 0.5, 3)
    s.line([(1180, 256), (1180, 420)], 0.6, 2, glow=0.4)
    s.rect((1150, 420, 1210, 450), 0.7)
    # homes in the foreground
    for i, (x, w, h, roof) in enumerate([(560, 150, 130, 80), (1300, 170, 150, 90), (1490, 140, 120, 76)]):
        house(s, x, 940, w, h, roof, 0.16 + i * 0.02, 0.6, rnd)
    s.poly([(0, 940), (W, 940), (W, H), (0, H)], 0.1)



def container(s, x, y, w, h, val):
    """A shipping container side: corrugated, with door bars."""
    s.rect((x, y, x + w, y + h), val, outline=min(1, val + 0.3), width=2)
    for k in range(1, int(w / 14)):
        s.line([(x + k * 14, y + 4), (x + k * 14, y + h - 4)], max(0, val - 0.08), 2)


def truck(s, x, y, sc, val):
    s.rect((x, y - 90 * sc, x + 200 * sc, y), val, outline=val + 0.25, width=2)
    s.poly([(x + 206 * sc, y - 64 * sc), (x + 250 * sc, y - 64 * sc), (x + 276 * sc, y - 34 * sc), (x + 276 * sc, y), (x + 206 * sc, y)], val + 0.08)
    s.rect((x + 216 * sc, y - 56 * sc, x + 252 * sc, y - 34 * sc), 0.75)
    for wx in (x + 40 * sc, x + 150 * sc, x + 236 * sc):
        s.ellipse((wx - 18 * sc, y - 10 * sc, wx + 18 * sc, y + 26 * sc), 0.06, outline=0.5, width=3)


def scene_supply_hub(s):
    """Supply chain hub: a distribution centre, trucks at the docks, a container stack."""
    s.light(1100, 400, 500, 0.55)
    ground(s, 880, 0.13, 0.05)
    # the distribution centre
    s.poly([(620, 560), (1240, 560), (1240, 880), (620, 880)], 0.16)
    s.poly([(600, 560), (930, 470), (1260, 560)], 0.26)
    for k in range(6):
        x = 650 + k * 98
        s.rect((x, 720, x + 74, 880), 0.08 if k % 2 else 0.5, outline=0.6, width=2)
        if k % 2 == 0:
            s.gd.rectangle([x * SS, 700 * SS, (x + 74) * SS, 880 * SS], fill=v(0.45))
    s.rect((660, 600, 1200, 640), 0.4)
    s.text((930, 620), "DISTRIBUTION", 26, 0.12, "mono-b", anchor="mm")
    # containers stacked to the right
    cols = [0.55, 0.32, 0.7, 0.42, 0.62, 0.36]
    for r in range(3):
        for c in range(2):
            container(s, 1290 + c * 120 - r * 6, 820 - r * 64, 116, 60, cols[(r * 2 + c) % 6])
    # trucks backing in
    truck(s, 420, 900, 0.9, 0.3)
    truck(s, 1000, 960, 1.15, 0.38)


def scene_3pl(s):
    """3PL & WMS: pallet racking in perspective, a forklift, and a container ship."""
    s.light(1080, 420, 480, 0.55)
    ground(s, 860, 0.12, 0.05)
    # racking
    for bay in range(4):
        x0 = 640 + bay * 150
        s.line([(x0, 860), (x0, 300)], 0.55, 6)
        s.line([(x0 + 140, 860), (x0 + 140, 300)], 0.55, 6)
        for lvl in range(5):
            y = 860 - lvl * 110
            s.line([(x0, y), (x0 + 140, y)], 0.7, 5)
            for p in range(2):
                if (bay + lvl + p) % 4:
                    px = x0 + 10 + p * 66
                    s.rect((px, y - 80, px + 56, y - 6), 0.32 + 0.1 * ((bay + p) % 3), outline=0.6, width=2)
                    s.rect((px + 18, y - 52, px + 38, y - 40), 0.85)
    s.gd.rectangle([640 * SS, 300 * SS, 1240 * SS, 860 * SS], fill=v(0.22))
    # forklift
    s.rect((1290, 780, 1430, 900), 0.4, outline=0.7, width=2)
    s.line([(1290, 640), (1290, 900)], 0.75, 6)
    s.line([(1250, 880), (1290, 880)], 0.75, 5)
    s.rect((1210, 800, 1280, 870), 0.6, outline=0.85, width=2)
    for wx in (1320, 1410):
        s.ellipse((wx - 26, 880, wx + 26, 932), 0.08, outline=0.6, width=4)
    # ship on the horizon
    s.poly([(1300, 330), (1520, 330), (1490, 380), (1320, 380)], 0.3)
    for c in range(5):
        container(s, 1320 + c * 36, 290, 34, 38, 0.4 + 0.08 * (c % 3))


def scene_supplier_risk(s):
    """Supplier & risk management: a multi-tier supplier network over a world grid."""
    rnd = random.Random(23)
    s.light(1100, 440, 520, 0.55)
    # latitude / longitude grid
    for k in range(9):
        s.ellipse((620, 140 + k * 10, 1580, 860 - k * 10), None, outline=0.12 + 0.02 * k, width=1)
    for k in range(7):
        x = 640 + k * 150
        s.line([(x, 160), (x + 30, 860)], 0.12, 1)
    hub = (1100, 500)
    tier1 = [(880, 340), (1320, 320), (900, 680), (1330, 690)]
    tier2 = [(700, 240), (720, 470), (1500, 220), (1520, 470), (720, 800), (1500, 820), (1040, 190), (1160, 840)]
    for t2 in tier2:
        t1 = min(tier1, key=lambda p: (p[0] - t2[0]) ** 2 + (p[1] - t2[1]) ** 2)
        s.line([t2, t1], 0.35, 2)
    for t1 in tier1:
        s.line([t1, hub], 0.6, 4, glow=0.35)
    for x, y in tier2:
        s.ellipse((x - 14, y - 14, x + 14, y + 14), 0.45, outline=0.7, width=2)
    for i, (x, y) in enumerate(tier1):
        s.ellipse((x - 26, y - 26, x + 26, y + 26), 0.7 if i != 3 else 0.95, outline=0.9, width=3)
    # the flagged single point of failure
    x, y = tier1[3]
    s.ellipse((x - 54, y - 54, x + 54, y + 54), None, outline=0.85, width=3)
    s.gd.ellipse([(x - 90) * SS, (y - 90) * SS, (x + 90) * SS, (y + 90) * SS], fill=v(0.7))
    s.ellipse((hub[0] - 46, hub[1] - 46, hub[0] + 46, hub[1] + 46), 0.9)
    s.gd.ellipse([(hub[0] - 120) * SS, (hub[1] - 120) * SS, (hub[0] + 120) * SS, (hub[1] + 120) * SS], fill=v(0.75))


def scene_erp_retail(s):
    """Supply chain ERP & retail: regional hub feeding storefronts, with a forecast."""
    s.light(1100, 420, 500, 0.55)
    ground(s, 860, 0.12, 0.05)
    # storefronts
    for i, x in enumerate((620, 1340)):
        s.rect((x, 640, x + 220, 880), 0.18, outline=0.5, width=2)
        for k in range(5):
            s.poly([(x + k * 44, 640), (x + (k + 1) * 44, 640), (x + (k + 1) * 44 - 6, 690), (x + k * 44 - 6, 690)], 0.6 if k % 2 else 0.3)
        s.rect((x + 20, 720, x + 120, 880), 0.55)
        s.gd.rectangle([(x + 20) * SS, 720 * SS, (x + 120) * SS, 880 * SS], fill=v(0.5))
        s.rect((x + 140, 760, x + 200, 880), 0.1)
    # regional hub in the middle
    s.poly([(900, 620), (1280, 620), (1280, 880), (900, 880)], 0.22)
    s.poly([(880, 620), (1090, 540), (1300, 620)], 0.32)
    for k in range(4):
        s.rect((930 + k * 88, 760, 1000 + k * 88, 880), 0.45 if k % 2 == 0 else 0.1, outline=0.6, width=2)
    # flows from hub to stores
    for xs in (840, 1340):
        s.line([(1090, 600), (xs, 600)], 0.6, 3, glow=0.4)
    # forecast fan chart above the scene
    base = [(700 + k * 60, 420 - k * 9 - (k % 3) * 8) for k in range(14)]
    s.poly(base[7:] + [(p[0], p[1] - 40 - (i * 10)) for i, p in reversed(list(enumerate(base[7:])))], 0.25)
    s.poly(base[7:] + [(p[0], p[1] + 40 + (i * 10)) for i, p in reversed(list(enumerate(base[7:])))], 0.25)
    s.line(base, 0.9, 5, glow=0.6)
    s.line([(1120, 250), (1120, 520)], 0.5, 2)



def window_tex(seed, kind, w=560, h=360):
    """A browser window showing one kind of demo screen."""
    rnd = random.Random(seed)
    im, d = tex(w, h, 0.16)
    d.rectangle([0, 0, w, 34], fill=v(0.3))
    for k in range(3):
        d.ellipse([14 + k * 20, 11, 26 + k * 20, 23], fill=v(0.7))
    d.rounded_rectangle([100, 9, w - 100, 25], radius=8, fill=v(0.2))
    d.rectangle([0, 34, 96, h], fill=v(0.12))
    for k in range(5):
        d.rounded_rectangle([14, 56 + k * 30, 82, 68 + k * 30], radius=4, fill=v(0.55 if k == 0 else 0.3))
    x0, y0 = 116, 52
    if kind == "chat":
        d.rounded_rectangle([w - 260, y0, w - 20, y0 + 34], radius=12, fill=v(0.85))
        d.rounded_rectangle([x0, y0 + 50, w - 120, y0 + 150], radius=10, fill=v(0.34))
        for k in range(4):
            d.line([(x0 + 16, y0 + 70 + k * 20), (x0 + 16 + rnd.randint(180, 300), y0 + 70 + k * 20)], fill=v(0.78), width=5)
            d.ellipse([x0 + 330, y0 + 64 + k * 20, x0 + 342, y0 + 76 + k * 20], fill=v(0.9))
        for k in range(3):
            d.rounded_rectangle([x0, y0 + 168 + k * 40, w - 20, y0 + 198 + k * 40], radius=8, outline=v(0.5), width=2)
    elif kind == "dash":
        for k in range(3):
            xx = x0 + k * 146
            d.rounded_rectangle([xx, y0, xx + 132, y0 + 70], radius=8, fill=v(0.3))
            d.line([(xx + 14, y0 + 22), (xx + 70, y0 + 22)], fill=v(0.55), width=4)
            d.line([(xx + 14, y0 + 46), (xx + 100, y0 + 46)], fill=v(0.95), width=9)
        base = y0 + 260
        for k in range(14):
            bh = rnd.randint(40, 160)
            d.rectangle([x0 + 8 + k * 30, base - bh, x0 + 28 + k * 30, base], fill=v(0.75 if k == 11 else 0.45))
    elif kind == "map":
        for gx in range(x0, w, 36):
            d.line([(gx, y0), (gx, h - 10)], fill=v(0.24), width=2)
        for gy in range(y0, h, 36):
            d.line([(x0, gy), (w - 10, gy)], fill=v(0.24), width=2)
        pts = [(x0 + 30, h - 50), (x0 + 120, h - 120), (x0 + 210, h - 110), (x0 + 300, 150), (w - 50, 90)]
        d.line(pts, fill=v(0.95), width=6, joint="curve")
        for (px, py) in pts[::2]:
            d.ellipse([px - 11, py - 11, px + 11, py + 11], fill=v(1), outline=v(0.3), width=3)
    else:  # table
        for k in range(8):
            yy = y0 + k * 36
            d.rectangle([x0, yy, w - 20, yy + 28], fill=v(0.24 if k % 2 else 0.2))
            d.line([(x0 + 12, yy + 14), (x0 + 12 + rnd.randint(90, 160), yy + 14)], fill=v(0.7), width=5)
            d.rounded_rectangle([w - 110, yy + 6, w - 40, yy + 22], radius=8, fill=v(0.85 if k in (1, 4) else 0.45))
    return im


def scene_demos(s):
    """Demos: a fanned cascade of live app windows with a cursor in front."""
    s.light(1080, 430, 520, 0.6)
    wins = [
        ("table", [(820, 150), (1300, 110), (1300, 420), (820, 430)], 0.55),
        ("map", [(1150, 250), (1620, 230), (1620, 540), (1150, 545)], 0.7),
        ("dash", [(700, 430), (1180, 400), (1180, 730), (700, 745)], 0.85),
        ("chat", [(1010, 560), (1520, 540), (1520, 890), (1010, 900)], 1.0),
    ]
    for i, (kind, q, op) in enumerate(wins):
        sh = [(x + 18, y + 22) for x, y in q]
        s.poly(sh, 0.02)
        s.paste_quad(window_tex(40 + i, kind), q, op)
        s.line(q + [q[0]], 0.62 * op + 0.2, 2)
    s.gd.rectangle([1010 * SS, 540 * SS, 1520 * SS, 900 * SS], fill=v(0.28))
    # the cursor, clicking into the front window
    cx, cy = 1290, 735
    s.poly([(cx, cy), (cx, cy + 74), (cx + 18, cy + 56), (cx + 32, cy + 88), (cx + 44, cy + 82), (cx + 30, cy + 51), (cx + 54, cy + 50)], 0.95, outline=0.1, width=3)
    for r in (30, 52):
        s.ellipse((cx - r, cy - r, cx + r, cy + r), None, outline=0.55 if r == 30 else 0.3, width=3)


def site_tex(tier, w=420, h=560):
    """A website page; each tier adds to the last: site, search bar, assistant."""
    im, d = tex(w, h, 0.17)
    d.rectangle([0, 0, w, 32], fill=v(0.32))
    for k in range(3):
        d.ellipse([14 + k * 20, 10, 26 + k * 20, 22], fill=v(0.75))
    # hero photo: a sun over two ridgelines, headline across it
    d.rectangle([0, 32, w, 250], fill=v(0.3))
    d.ellipse([w - 150, 62, w - 74, 138], fill=v(0.92))
    d.polygon([(0, 250), (0, 190), (110, 120), (230, 210), (300, 170), (w, 230), (w, 250)], fill=v(0.5))
    d.polygon([(0, 250), (0, 226), (170, 196), (w, 240), (w, 250)], fill=v(0.2))
    d.line([(28, 72), (210, 72)], fill=v(0.98), width=13)
    d.line([(28, 98), (160, 98)], fill=v(0.98), width=13)
    for k in range(3):
        x = 24 + k * 128
        d.rounded_rectangle([x, 330, x + 112, 430], radius=8, fill=v(0.36))
        d.line([(x + 12, 452), (x + 92, 452)], fill=v(0.7), width=6)
        d.line([(x + 12, 472), (x + 70, 472)], fill=v(0.45), width=5)
    if tier >= 1:  # search bar
        d.rounded_rectangle([44, 268, w - 44, 312], radius=22, fill=v(0.95))
        d.ellipse([62, 279, 80, 297], outline=v(0.2), width=4)
        d.line([(78, 295), (87, 304)], fill=v(0.2), width=4)
        d.line([(104, 290), (250, 290)], fill=v(0.4), width=6)
    else:
        d.line([(28, 290), (300, 290)], fill=v(0.5), width=6)
    if tier >= 2:  # assistant chat
        d.rounded_rectangle([170, 352, w - 18, h - 20], radius=16, fill=v(0.1), outline=v(0.85), width=4)
        d.rounded_rectangle([262, 372, w - 36, 408], radius=12, fill=v(0.92))
        d.rounded_rectangle([188, 422, 350, 482], radius=12, fill=v(0.42))
        d.line([(204, 442), (330, 442)], fill=v(0.95), width=6)
        d.line([(204, 462), (290, 462)], fill=v(0.95), width=6)
        d.rounded_rectangle([188, 500, w - 36, 526], radius=12, outline=v(0.6), width=3)
    return im


def scene_websites(s):
    """Websites: three pages side by side, each doing more than the one before."""
    s.light(1180, 430, 480, 0.55)
    pages = [
        (0, [(640, 330), (860, 300), (860, 700), (640, 670)], 0.6),
        (1, [(880, 268), (1140, 240), (1140, 746), (880, 706)], 0.8),
        (2, [(1164, 206), (1480, 176), (1480, 800), (1164, 748)], 1.0),
    ]
    for tier, q, op in pages:
        s.poly([(x + 16, y + 22) for x, y in q], 0.02)
        s.paste_quad(site_tex(tier), q, op)
        s.line(q + [q[0]], 0.62 * op + 0.25, 2)


def loaf(s, x, y, w, h, val, cuts):
    """A domed loaf standing on a shelf at (x, y), scored across the top."""
    pts = [(x + w / 2 - w / 2 * math.cos(a), y - h * math.sin(a) ** 0.7) for a in [math.pi * k / 24 for k in range(25)]]
    s.poly(pts, val)
    for k in range(cuts):
        cx = x + w * (k + 1) / (cuts + 1)
        s.line([(cx - w * 0.05, y - h * 0.78), (cx + w * 0.05, y - h * 0.4)], 0.12, 4)


def scene_bakery(s):
    """The example bakery on the websites page: its shopfront, lit before dawn."""
    s.light(1090, 600, 400, 0.42)
    # neighbours, asleep
    s.rect((-20, 330, 330, 880), 0.1)
    s.rect((330, 240, 640, 880), 0.13)
    for bx, by in ((40, 400), (180, 400), (390, 320), (520, 320), (40, 560), (180, 560), (390, 500), (520, 500)):
        s.rect((bx, by, bx + 78, by + 110), 0.03, outline=0.2, width=3)
    # facade, cornice, sign
    s.rect((660, 170, 1500, 880), 0.24)
    s.rect((640, 150, 1520, 186), 0.42)
    for k in range(3):
        s.rect((750 + k * 260, 206, 880 + k * 260, 262), 0.05, outline=0.36, width=3)
    s.rect((700, 286, 1460, 372), 0.07, outline=0.6, width=4)
    s.text((1080, 330), "LINDEN  &  RYE", 56, 0.98, "serif-b", anchor="mm")
    # display window, glowing
    x0, y0, x1, y1 = 712, 470, 1210, 806
    s.rect((x0, y0, x1, y1), 0.6)
    s.gd.rectangle([x0 * SS, y0 * SS, x1 * SS, y1 * SS], fill=v(0.34))
    for lx in (836, 1086):
        s.line([(lx, 480), (lx, 520)], 0.12, 4)
        s.poly([(lx - 30, 548), (lx + 30, 548), (lx + 12, 518), (lx - 12, 518)], 0.12)
        s.ellipse((lx - 13, 542, lx + 13, 566), 1)
    for sy in (670, 780):
        s.rect((x0, sy, x1, sy + 9), 0.1)
    for lx, lw, lh, c in ((736, 104, 58, 3), (858, 84, 66, 2), (960, 126, 56, 4), (1106, 84, 64, 2)):
        loaf(s, lx, 670, lw, lh, 0.3, c)
    for lx, lw, lh, c in ((730, 128, 62, 4), (876, 92, 70, 2), (986, 92, 70, 2), (1096, 100, 60, 3)):
        loaf(s, lx, 780, lw, lh, 0.3, c)
    s.rect((x0, y0, x1, y1), None, outline=0.12, width=12)
    s.line([(961, y0), (961, 600)], 0.12, 7)
    # door
    s.rect((1256, 470, 1448, 880), 0.09, outline=0.5, width=5)
    s.rect((1286, 504, 1418, 760), 0.62)
    s.gd.rectangle([1286 * SS, 504 * SS, 1418 * SS, 760 * SS], fill=v(0.3))
    s.rect((1306, 590, 1398, 646), 0.1)
    s.text((1352, 618), "BREAD", 24, 0.95, "serif-b", anchor="mm")
    s.ellipse((1270, 680, 1282, 706), 0.95)
    # striped awning over both, with a scalloped edge
    n, ax, bx = 20, 690, 1470
    step = (bx - ax) / n
    for k in range(n):
        a, b = ax + k * step, ax + (k + 1) * step
        val = 0.86 if k % 2 else 0.2
        s.poly([(lerp(a, 1080, 0.05), 392), (lerp(b, 1080, 0.05), 392), (b, 470), (a, 470)], val)
        s.ellipse((a, 454, b, 490), val)
    # pavement, with the window's light lying across it
    s.rect((-20, 880, W + 20, H + 20), 0.1)
    s.rect((-20, 880, W + 20, 890), 0.34)
    s.poly([(712, 892), (1210, 892), (1300, H + 20), (600, H + 20)], 0.3)
    s.poly([(1286, 892), (1418, 892), (1490, H + 20), (1290, H + 20)], 0.26)


SCENES = {
    "trading": scene_trading,
    "risk-management": scene_risk,
    "compliance": scene_compliance,
    "wealth-management": scene_wealth,
    "accounting": scene_accounting,
    "learning-management-systems": scene_lms,
    "api-integrations": scene_api,
    "automated-email-response": scene_email,
    "document-automation": scene_docauto,
    "knowledge-base-software": scene_kb,
    "commercial-property-management-software": scene_realestate,
    "residential-real-estate": scene_residential,
    "property-feasibility-development-erp": scene_feasibility,
    "property-crm-investor-relations": scene_syndication,
    "custom-real-estate-software": scene_realestate_hub,
    "custom-supply-chain-logistics-software": scene_supply_hub,
    "3pl-freight-warehouse-management-software": scene_3pl,
    "supplier-risk-management-software": scene_supplier_risk,
    "supply-chain-erp-retail-software": scene_erp_retail,
    "documentation-automation": scene_legaldoc,
    "workflow-automation": scene_workflow,
    "client-relations-management": scene_crm,
    "student-information-systems": scene_sis,
    "enrollment-information-systems": scene_enrollment,
    "demos": scene_demos,
    "custom-website-design": scene_websites,
}

# Pictures shown small, inside a page: slug -> (scene, file, screen scale, width).
# Printed on porcelain to sit in the light demo windows. The coarser screen
# keeps the engraved lines as wide on the page as the heroes'.
INSETS = {
    "bakery": (scene_bakery, "assets/img/websites/bakery.jpg", 2.3, 1280),
}


# -------------------------------------------------------------- engraving ---


def engrave_on_paper(L, seed, scale=1):
    """The same line screen printed in cobalt on porcelain: unlit areas stay blank."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    t = np.clip((L - 0.13) / 0.62, 0, 1)
    period = 3.2 * scale
    d = np.abs(((yy + 0.35 * np.sin(xx / 97.0)) % period) / period - 0.5) * 2
    ink = np.clip((t * 1.12 - d) * period / 1.3 + 0.5, 0, 1) * np.clip(t * 14, 0, 1)
    ink *= 0.94 + rng.random((H, W), dtype=np.float32) * 0.06
    paper = np.array([245, 245, 244], dtype=np.float32)
    pale = np.array([150, 172, 236], dtype=np.float32)
    cobalt = np.array([36, 84, 216], dtype=np.float32)
    col = pale + (cobalt - pale) * np.clip(t * 1.3, 0, 1)[..., None]
    rgb = paper + (col - paper) * ink[..., None]
    return Image.fromarray(np.clip(rgb, 0, 255).astype("uint8"))


def engrave(L, seed, scale=1):
    """Print a value study through a horizontal line screen in navy and cobalt."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    L = np.clip(L, 0, 1)
    # slight tonal lift so mid-values carry lines, highlights fill in
    t = np.clip((L - 0.015) / 0.8, 0, 1)
    t = t * t * (3 - 2 * t)
    t = 0.07 + t * 0.93
    period = 3.2 * scale
    d = np.abs(((yy + 0.35 * np.sin(xx / 97.0)) % period) / period - 0.5) * 2
    lines = np.clip((t - d) * period / 1.3 + 0.5, 0, 1)
    # vertical hatching blooms in the brightest passages
    period2 = 3.0 * scale
    d2 = np.abs((xx % period2) / period2 - 0.5) * 2
    hatch = np.clip(((t - 0.62) / 0.38 - d2) * period2 / 1.3 + 0.5, 0, 1) * (t > 0.62)
    ink = np.maximum(lines, hatch * 0.85)
    ink *= 0.92 + rng.random((H, W), dtype=np.float32) * 0.08
    bg = np.array([7, 11, 32], dtype=np.float32)
    dim = np.array([22, 36, 104], dtype=np.float32)
    hi = np.array([118, 150, 236], dtype=np.float32)
    line_col = dim[None, None, :] + (hi - dim)[None, None, :] * (np.clip(L * 1.15, 0, 1)[..., None] ** 0.8)
    base = bg[None, None, :] + np.array([4, 8, 26], dtype=np.float32)[None, None, :] * L[..., None]
    rgb = base + (line_col - base) * ink[..., None]
    return Image.fromarray(np.clip(rgb, 0, 255).astype("uint8"))


def main():
    os.makedirs(OUT, exist_ok=True)
    wanted = sys.argv[1:] or list(SCENES) + list(INSETS)
    for i, slug in enumerate(wanted):
        if slug in INSETS:
            scene, rel, scale, width = INSETS[slug]
            s = Scene(2000)
            scene(s)
            img = engrave_on_paper(s.value(), 2000, scale).resize((width, width * H // W), Image.LANCZOS)
            path = os.path.join(ROOT, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            img.save(path, "JPEG", quality=82, optimize=True, progressive=True)
            print("wrote", rel, f"{os.path.getsize(path) // 1024} KB")
            continue
        s = Scene(1000 + i)
        SCENES[slug](s)
        img = engrave(s.value(), 1000 + i)
        path = os.path.join(OUT, f"{slug}.jpg")
        img.save(path, "JPEG", quality=84, optimize=True, progressive=True)
        print("wrote", os.path.relpath(path, ROOT), f"{os.path.getsize(path) // 1024} KB")


if __name__ == "__main__":
    main()
