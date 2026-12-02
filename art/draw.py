#!/usr/bin/env python3
"""Draw the costumes of the photo filters as SVG and render them to PNG.

    python3 art/draw.py                 draw everything (needs Chromium and Pillow)
    python3 art/draw.py nikolaus        only this filter

Writes art/svg/<filter>/<name>.svg (the sources, editable e.g. in Inkscape)
and frontend/filters/<filter>/<name>.png (what the photobox uses). The
templates (where are eyes, shoulders, joints?) are explained in
frontend/filters/README.md and written to art/templates/.
"""

from __future__ import annotations

import math
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SIZES = {"head": (1200, 1400, 0.75), "body": (2000, 2600, 0.5), "limb": (400, 1000, 0.5), "hand": (1000, 1000, 0.5), "icon": (400, 400, 0.6)}
INK = "#24130f"

# ---------------------------------------------------------------- drawing helpers


def path(d, fill="none", stroke=INK, width=12, **attrs):
    extra = "".join(f' {k.replace("_", "-")}="{v}"' for k, v in attrs.items())
    return (f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{width}" '
            f'stroke-linejoin="round" stroke-linecap="round"{extra}/>')


def shade(d, fill, opacity=1.0, **attrs):
    return path(d, fill, "none", 0, opacity=opacity, **attrs)


def ellipse(x, y, rx, ry, fill, stroke=INK, width=12, opacity=1.0, rotate=0):
    return (f'<ellipse cx="{x}" cy="{y}" rx="{rx}" ry="{ry}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{width}" opacity="{opacity}" transform="rotate({rotate} {x} {y})"/>')


def blush(x, y, r, color="#e8402f", opacity=0.55):
    gid = f"g{x}{y}{r}".replace(".", "").replace("-", "m")
    return (f'<radialGradient id="{gid}"><stop offset="0" stop-color="{color}" stop-opacity="{opacity}"/>'
            f'<stop offset="1" stop-color="{color}" stop-opacity="0"/></radialGradient>'
            f'<circle cx="{x}" cy="{y}" r="{r}" fill="url(#{gid})"/>')


def mirror(svg, width=1200):
    return f'<g transform="translate({width} 0) scale(-1 1)">{svg}</g>'


def curve(points, closed=True, steps=14):
    """Smooth line (Catmull-Rom) through the points, as many small steps."""
    n = len(points)
    out = []
    for i in range(n if closed else n - 1):
        p = [points[(i + k) % n] if closed else points[max(0, min(n - 1, i + k))] for k in (-1, 0, 1, 2)]
        for s in range(steps):
            t = s / steps
            out.append(tuple(
                0.5 * (2 * p[1][a] + (p[2][a] - p[0][a]) * t + (2 * p[0][a] - 5 * p[1][a] + 4 * p[2][a] - p[3][a]) * t * t
                       + (3 * p[1][a] - p[0][a] - 3 * p[2][a] + p[3][a]) * t**3) for a in (0, 1)))
    if not closed:
        out.append(points[-1])
    return out


def walk(points, step, closed=True):
    """Points at equal distances along a line, each with its direction."""
    pts = points + [points[0]] if closed else points
    length = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
    count = max(3, round(length / step))
    step = length / count
    out, due, done = [], 0.0, 0.0
    for a, b in zip(pts, pts[1:]):
        d = math.dist(a, b)
        while d > 0 and due <= done + d + 1e-6 and len(out) < count:
            t = (due - done) / d
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, (b[0] - a[0]) / d, (b[1] - a[1]) / d))
            due += step
        done += d
    if not closed:
        a, b = pts[-2], pts[-1]
        d = math.dist(a, b) or 1
        out.append((*b, (b[0] - a[0]) / d, (b[1] - a[1]) / d))
    return out


def smooth(points, closed=True):
    pts = curve(points, closed)
    return "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in pts) + (" Z" if closed else "")


def fluffy(points, bump=46, closed=True, puff=0.62):
    """Outline made of round bumps (wool, curls). Points clockwise."""
    marks = walk(curve(points, closed), bump, closed)
    d = f"M{marks[0][0]:.1f} {marks[0][1]:.1f}"
    for m in marks[1:] + ([marks[0]] if closed else []):
        d += f" A{bump * puff:.1f} {bump * puff:.1f} 0 0 1 {m[0]:.1f} {m[1]:.1f}"
    return d + (" Z" if closed else "")


def shaggy(points, step=44, depth=60, seed=1, lean=0.5, gravity=0.6, closed=True):
    """Outline made of pointed tufts (fur, scruffy beard). Points clockwise."""
    rnd = random.Random(seed)
    marks = walk(curve(points, closed), step, closed)
    d = f"M{marks[0][0]:.1f} {marks[0][1]:.1f}"
    seq = marks + ([marks[0]] if closed else [])
    for a, b in zip(seq, seq[1:]):
        h = depth * rnd.uniform(0.6, 1.25)
        nx, ny = a[3], -a[2]  # to the outside
        tx = (a[0] + b[0]) / 2 + nx * h + a[2] * step * lean * rnd.uniform(0.3, 1)
        ty = (a[1] + b[1]) / 2 + ny * h + a[3] * step * lean + depth * gravity * rnd.uniform(0.4, 1)
        mx, my = (a[0] + tx) / 2 + nx * h * 0.15, (a[1] + ty) / 2 + ny * h * 0.15
        d += f" Q{mx:.1f} {my:.1f} {tx:.1f} {ty:.1f} Q{(tx + b[0]) / 2:.1f} {(ty + b[1]) / 2:.1f} {b[0]:.1f} {b[1]:.1f}"
    return d + (" Z" if closed else "")


def tufts(box, n, color, size=60, width=9, seed=3, inside=None):
    """Little fur strokes scattered over an area."""
    rnd = random.Random(seed)
    x0, y0, x1, y1 = box
    out = []
    while len(out) < n:
        x, y = rnd.uniform(x0, x1), rnd.uniform(y0, y1)
        if inside and not inside(x, y):
            continue
        s, l = size * rnd.uniform(0.6, 1.2), rnd.uniform(-0.35, 0.35)
        out.append(path(f"M{x:.0f} {y:.0f} q{s * .1 + l * s:.0f} {s * .6:.0f} {l * s * 1.6:.0f} {s:.0f} "
                        f"q{s * .1:.0f} {-s * .4:.0f} {s * .35:.0f} {-s * .8:.0f}", "none", color, width))
    return "".join(out)


def in_ellipse(cx, cy, rx, ry):
    return lambda x, y: ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 < 1


def capsule(w1, w2, y1=120, y2=880, x=200):
    """Arm or leg from top to bottom with round ends."""
    return (f"M{x - w1} {y1 + w1} A{w1} {w1} 0 0 1 {x + w1} {y1 + w1} L{x + w2} {y2 - w2} "
            f"A{w2} {w2} 0 0 1 {x - w2} {y2 - w2} Z")


def star(x, y, r, fill="#ffe27a", inner=0.42, points=5, **kw):
    pts = [(x + math.sin(i * math.pi / points) * (r if i % 2 == 0 else r * inner),
            y - math.cos(i * math.pi / points) * (r if i % 2 == 0 else r * inner)) for i in range(points * 2)]
    return path("M" + " L".join(f"{a:.0f} {b:.0f}" for a, b in pts) + " Z", fill, **kw)


# ---------------------------------------------------------------- Fette Nikoläuse

RED, RED_D, RED_L = "#d3211f", "#9f1216", "#ee4a3d"
WOOL, WOOL_D = "#fffaf0", "#d9d3cf"


def nikolaus():
    hat = "M398 455 C385 250 500 70 700 78 C880 86 985 235 985 420 C985 452 940 455 925 425 C905 350 870 300 800 290 C812 350 808 405 802 455 Z"
    tail = "M800 290 C785 250 750 215 705 200"
    brim = [(372, 452), (440, 408), (600, 384), (760, 408), (828, 452), (822, 505), (752, 478), (600, 456), (448, 478), (378, 505)]
    beard = [(392, 600), (432, 640), (465, 695), (520, 712), (600, 706), (680, 712), (735, 695), (768, 640), (808, 600),
             (832, 690), (826, 850), (770, 990), (680, 1090), (600, 1140), (520, 1090), (430, 990), (374, 850), (368, 690)]
    hole = "M528 775 C545 742 655 742 672 775 C662 815 538 815 528 775 Z"
    lock = [f"M{x} {y} q{dx} 70 {dx * 0.4:.0f} 140" for x, y, dx in
            ((440, 760, -26), (500, 850, -24), (560, 900, -14), (640, 900, 14), (700, 850, 24), (760, 760, 26), (600, 960, 8), (470, 930, -14), (730, 930, 14))]
    moustache = "M600 712 C560 682 500 690 462 735 C440 762 405 762 388 740 C395 810 470 835 530 805 C565 788 590 765 600 742 Z"
    brow = [(458, 548), (500, 518), (565, 528), (572, 550), (510, 556)]
    head = (
        blush(475, 675, 85) + blush(725, 675, 85) + blush(600, 665, 52, opacity=0.6)
        + path(hat, RED) + shade("M410 450 C400 270 500 100 680 95 C560 140 500 260 505 440 Z", RED_L, 0.65)
        + shade("M800 290 C880 300 915 360 930 430 C950 452 980 445 980 415 C975 270 900 130 760 90 C860 160 880 250 800 290 Z", RED_D, 0.6)
        + path(tail, width=10) + path(fluffy([(960, 375), (1030, 400), (1045, 470), (995, 525), (925, 510), (900, 445)], 48), WOOL)
        + shade("M925 500 C960 525 1020 505 1035 455 C1050 520 960 555 925 500 Z", WOOL_D)
        + path(fluffy(brim, 50), WOOL) + shade("M395 500 C470 470 730 470 805 500 C730 452 470 452 395 500 Z", WOOL_D, 0.9)
        + path(fluffy(beard, 62) + " " + hole, WOOL, fill_rule="evenodd")
        + "".join(path(d, stroke=WOOL_D, width=11) for d in lock)
        + path(moustache, WOOL) + mirror(path(moustache, WOOL))
        + path(fluffy(brow, 26), WOOL, width=9) + mirror(path(fluffy(brow, 26), WOOL, width=9))
    )

    coat = ("M860 452 C780 455 700 490 660 560 C560 700 430 880 410 1080 C395 1260 440 1420 470 1560 "
            "C700 1640 1300 1640 1530 1560 C1560 1420 1605 1260 1590 1080 C1570 880 1440 700 1340 560 C1300 490 1220 455 1140 452 "
            "C1090 500 910 500 860 452 Z")
    hem = [(440, 1540), (700, 1605), (1000, 1625), (1300, 1605), (1560, 1540), (1580, 1640), (1310, 1715), (1000, 1738), (690, 1715), (420, 1640)]
    front = [(958, 520), (1042, 520), (1062, 1000), (1050, 1600), (950, 1600), (938, 1000)]
    collar = [(770, 470), (870, 440), (1000, 490), (1130, 440), (1230, 470), (1190, 560), (1000, 610), (810, 560)]
    belt = "M408 1150 C650 1260 1350 1260 1592 1150 L1586 1275 C1350 1385 650 1385 420 1275 Z"
    body = (
        path(coat, RED, width=16)
        + shade("M680 560 C560 720 440 890 425 1080 C412 1250 450 1410 480 1550 L640 1590 C560 1300 560 900 760 600 Z", RED_D, 0.55)
        + shade("M1180 640 C1330 760 1440 900 1450 1050 C1390 900 1290 780 1150 720 Z", RED_L, 0.8)
        + path("M700 1010 C730 1060 800 1090 860 1095 M1300 1010 C1270 1060 1200 1090 1140 1095", stroke=RED_D, width=12)
        + path(fluffy(front, 66), WOOL, width=14) + path(belt, "#2d2522", width=14)
        + shade("M420 1170 C650 1275 1350 1275 1580 1170 L1580 1190 C1350 1295 650 1295 420 1190 Z", "#5a4a44")
        + path("M870 1205 H1130 V1405 H870 Z M920 1255 V1355 H1080 V1255 Z", "#f3c033", width=14, fill_rule="evenodd")
        + path("M1000 1255 V1330", stroke="#f3c033", width=22)
        + path(fluffy(hem, 74), WOOL, width=14) + path(fluffy(collar, 66), WOOL, width=14)
        + ellipse(1000, 760, 26, 26, "#f3c033", width=10) + ellipse(1000, 940, 26, 26, "#f3c033", width=10)
    )
    arm = path(capsule(112, 100), RED, width=14) + shade("M105 260 C95 450 100 650 115 780 L150 800 C130 600 130 400 150 180 Z", RED_D, 0.55)
    mitten = "M122 770 C95 850 105 960 200 968 C285 968 305 880 285 800 C320 800 345 770 338 735 C330 705 300 712 278 740 Z"
    forearm = (
        path(mitten, "#2f6b3a", width=13) + path(capsule(100, 94, 120, 800), RED, width=14)
        + shade("M115 240 C105 450 108 600 120 720 L150 720 C135 560 135 400 150 200 Z", RED_D, 0.55)
        + path(fluffy([(95, 715), (200, 700), (305, 715), (308, 790), (200, 805), (92, 790)], 46), WOOL, width=12)
    )
    thigh = path(capsule(140, 125), RED_D, width=14)
    boot = (
        path(capsule(122, 110, 120, 800), RED_D, width=14)
        + path("M88 560 H312 L318 800 C390 830 395 905 385 940 H70 C60 850 80 700 88 560 Z", "#2d2522", width=14)
        + shade("M110 610 C105 700 100 800 98 890 L130 890 C130 790 135 700 145 610 Z", "#5a4a44")
        + path(fluffy([(80, 530), (200, 515), (320, 530), (322, 600), (200, 612), (78, 600)], 46), WOOL, width=12)
    )
    return {
        "name": {"de": "Fette Nikoläuse", "en": "Chubby Santas"},
        "order": 10,
        "pictures": {"head": ("head", head), "body": ("body", body), "arm": ("limb", arm), "forearm": ("limb", forearm),
                     "thigh": ("limb", thigh), "boot": ("limb", boot)},
        "sprites": [*legs("thigh", "boot"), ("body", "body", "full"), *arms("arm", "forearm"), ("head", "head", "always")],
    }


def legs(upper, lower):
    return [(upper, "limb", "full", "hip_l", "knee_l"), (upper, "limb", "full", "hip_r", "knee_r", True),
            (lower, "limb", "full", "knee_l", "ankle_l", True), (lower, "limb", "full", "knee_r", "ankle_r")]


def arms(upper, lower, lower_right=None):
    return [(upper, "limb", "full", "shoulder_l", "elbow_l"), (upper, "limb", "full", "shoulder_r", "elbow_r", True),
            (lower, "limb", "full", "elbow_l", "wrist_l"),
            (lower_right or lower, "limb", "full", "elbow_r", "wrist_r", lower_right is None)]


# ---------------------------------------------------------------- Knecht Ruprecht

BROWN, BROWN_D, BROWN_L = "#6b4a2f", "#452d1c", "#86623f"
HAIR, HAIR_L = "#3a2a20", "#6a5040"


def twigs(x, y, length, n=9, spread=0.5, seed=5):
    """A birch rod: twigs fanning out downwards from (x, y)."""
    rnd = random.Random(seed)
    out = ""
    for width, color in ((24, INK), (11, "#a97142")):
        rnd.seed(seed)
        for i in range(n):
            a = (i / (n - 1) - 0.5) * 2 * spread
            l = length * rnd.uniform(0.8, 1.05)
            ex, ey = x + math.sin(a) * l, y + math.cos(a) * l
            mx, my = x + math.sin(a * 0.4) * l * 0.5, y + l * 0.5
            out += path(f"M{x} {y} Q{mx:.0f} {my:.0f} {ex:.0f} {ey:.0f}", stroke=color, width=width)
            out += path(f"M{(mx + ex) / 2:.0f} {(my + ey) / 2:.0f} l{(30 if i % 2 else -30)} 45", stroke=color, width=width * 0.8)
    return out


def ruprecht():
    outer = [(600, 70), (690, 130), (800, 260), (868, 440), (880, 640), (860, 830), (800, 960), (700, 1010), (600, 1020),
             (500, 1010), (400, 960), (340, 830), (320, 640), (332, 440), (400, 260), (520, 130)]
    opening = [(600, 395), (710, 420), (782, 520), (796, 660), (770, 800), (700, 900), (600, 930), (500, 900), (430, 800), (404, 660), (418, 520), (490, 420)]
    beard = [(425, 690), (478, 712), (530, 722), (600, 712), (670, 722), (722, 712), (775, 690), (800, 800), (765, 950), (690, 1070),
             (600, 1120), (510, 1070), (435, 950), (400, 800)]
    hole = "M532 772 C550 745 650 745 668 772 C655 806 545 806 532 772 Z"
    moustache = [(600, 712), (530, 700), (470, 735), (430, 800), (510, 800), (580, 762)]
    brow = [(445, 560), (500, 520), (580, 548), (576, 572), (510, 560)]
    lines = "".join(path(f"M{x} {y} q{d} 60 {d // 2} 120", stroke=HAIR_L, width=9) for x, y, d in
                    ((470, 830, -14), (530, 860, -10), (600, 850, 6), (670, 860, 10), (730, 830, 14), (565, 960, -8), (640, 960, 8)))
    head = (
        path(smooth(outer) + " " + smooth(opening), BROWN, fill_rule="evenodd", width=14)
        + shade("M345 640 C340 400 430 240 560 130 C470 280 400 440 404 660 C410 800 450 900 520 985 C400 960 350 820 345 640 Z", BROWN_D, 0.6)
        + path("M620 120 C700 200 770 300 800 430", stroke=BROWN_L, width=16)
        + path(smooth(opening), stroke=BROWN_D, width=30) + path(smooth(opening), width=8)
        + path("M700 170 h90 v90 h-90 Z", "#8d7a4b", width=10, transform="rotate(24 745 215)", stroke_dasharray="22 14")
        + path(shaggy(beard, 46, 48, seed=4) + " " + hole, HAIR, fill_rule="evenodd") + lines
        + path(shaggy(moustache, 36, 22, seed=2), HAIR, width=10) + mirror(path(shaggy(moustache, 36, 22, seed=2), HAIR, width=10))
        + path(shaggy(brow, 24, 18, seed=6, gravity=0), HAIR, width=8) + mirror(path(shaggy(brow, 24, 18, seed=6, gravity=0), HAIR, width=8))
    )
    robe = ("M850 450 C770 455 720 480 690 560 C640 760 640 900 640 1050 C610 1400 560 1750 520 2080 L585 2050 L640 2110 L710 2060 "
            "L790 2125 L870 2070 L950 2130 L1040 2075 L1120 2130 L1200 2065 L1290 2115 L1360 2050 L1420 2105 L1480 2070 "
            "C1440 1750 1390 1400 1360 1050 C1360 900 1360 760 1310 560 C1280 480 1230 455 1150 450 C1090 500 910 500 850 450 Z")
    body = (
        path(robe, BROWN, width=16)
        + shade("M710 560 C650 800 660 950 650 1060 C620 1400 580 1750 540 2040 L690 2060 C720 1600 730 1000 800 520 Z", BROWN_D, 0.6)
        + path("M900 1150 C880 1450 850 1750 840 2030 M1110 1150 C1130 1450 1160 1750 1190 2030 M1010 1180 V1900", stroke=BROWN_D, width=14)
        + path("M1150 1420 h150 v150 h-150 Z", "#8d7a4b", width=12, transform="rotate(-8 1225 1495)", stroke_dasharray="30 16")
        + path("M800 1650 h130 v140 h-130 Z", "#7c3b2a", width=12, transform="rotate(9 865 1720)", stroke_dasharray="30 16")
        + path("M640 1040 C850 1110 1150 1110 1360 1040", stroke=INK, width=64) + path("M640 1040 C850 1110 1150 1110 1360 1040", stroke="#c9a66b", width=42)
        + path("M640 1040 C850 1110 1150 1110 1360 1040", stroke="#8d6a3a", width=40, stroke_dasharray="8 26")
        + path("M1080 1090 C1100 1200 1090 1300 1070 1400 M1090 1090 C1150 1180 1160 1280 1165 1350", stroke=INK, width=44)
        + path("M1080 1090 C1100 1200 1090 1300 1070 1400 M1090 1090 C1150 1180 1160 1280 1165 1350", stroke="#c9a66b", width=26)
        + ellipse(1082, 1092, 44, 40, "#c9a66b")
        + path(smooth([(760, 470), (880, 500), (1000, 530), (1120, 500), (1240, 470), (1300, 600), (1150, 700), (1000, 730), (850, 700), (700, 600)]), BROWN_L, width=14)
    )
    sack = [(1290, 380), (1400, 430), (1560, 560), (1650, 780), (1640, 1010), (1520, 1140), (1330, 1150), (1200, 1000), (1180, 700), (1220, 500)]
    sack_svg = (
        path(fluffy([(1200, 250), (1290, 215), (1390, 250), (1360, 330), (1230, 330)], 60), "#b58d55", width=14)
        + path(smooth(sack), "#b58d55", width=16) + shade(smooth([(1500, 560), (1620, 780), (1600, 1000), (1500, 1110), (1380, 1120), (1520, 950), (1550, 750)]), "#8d6a3a", 0.7)
        + path("M1225 385 C1290 420 1350 410 1400 380", stroke=INK, width=40) + path("M1225 385 C1290 420 1350 410 1400 380", stroke="#c94f3a", width=22)
        + path("M1440 700 l60 60 m0 -60 l-60 60 M1330 900 l60 60 m0 -60 l-60 60", stroke="#8d6a3a", width=14)
    )
    arm = path(capsule(108, 96), BROWN, width=14) + shade("M108 240 C98 450 104 650 118 780 L150 800 C132 600 132 400 150 180 Z", BROWN_D, 0.6)
    sleeve = "M100 220 A100 100 0 0 1 300 220 L330 760 L285 735 L245 775 L200 738 L155 775 L115 735 L70 760 Z"
    glove = "M135 720 C110 850 120 935 200 940 C280 935 290 850 265 720 Z"
    base = path(glove, "#4a4a4a", width=13) + path(sleeve, BROWN, width=14) + shade("M112 240 C100 450 95 600 88 730 L120 720 C125 560 130 400 150 180 Z", BROWN_D, 0.6)
    rod = (f'<g transform="rotate(160 500 500)">{twigs(500, 600, 360, n=9, spread=0.34)}'
           + path("M500 430 V650", stroke=INK, width=62) + path("M500 430 V650", stroke="#a97142", width=42)
           + path("M472 600 H528 M472 632 H528", stroke="#c94f3a", width=20) + "</g>")
    boot = path("M105 120 H295 L300 800 C370 830 375 905 365 940 H85 C75 850 95 700 105 560 Z", "#2d211a", width=14)
    return {
        "name": {"de": "Knecht Ruprecht", "en": "Knecht Ruprecht"},
        "order": 20,
        "pictures": {"head": ("head", head), "body": ("body", body), "sack": ("body", sack_svg), "arm": ("limb", arm),
                     "forearm": ("limb", base), "rod": ("hand", rod), "boot": ("limb", boot)},
        "sprites": [("sack", "body", "full"), ("boot", "limb", "full", "knee_l", "ankle_l", True), ("boot", "limb", "full", "knee_r", "ankle_r"),
                    ("body", "body", "full"), *arms("arm", "forearm")[:2], ("rod", "hand", "full", "wrist_l"), *arms("arm", "forearm")[2:], ("head", "head", "always")],
    }


# ---------------------------------------------------------------- Krampus

FUR, FUR_D, FUR_L = "#3b2f35", "#1f171b", "#6b5860"
HORN, HORN_D = "#d8c08d", "#8f7443"


def horn():
    """Left horn, curved like a goat's."""
    shape = "M400 470 C300 440 215 330 235 190 C245 120 290 60 350 30 C325 110 335 180 385 240 C430 295 500 330 530 400 Z"
    rings = "".join(path(d, stroke=HORN_D, width=11) for d in
                    ("M345 440 Q400 360 480 340", "M290 385 Q340 310 420 280", "M250 315 Q300 250 365 215", "M236 235 Q280 185 340 160", "M252 155 Q290 125 333 115"))
    return path(shape, HORN, width=14) + shade("M400 470 C300 440 215 330 235 190 C245 150 255 130 270 110 C255 220 280 350 430 440 Z", HORN_D, 0.45) + rings


def cowbell(x, y, s=1.0):
    return (f'<g transform="translate({x} {y}) scale({s})">' + path("M-45 0 H45 L75 130 H-75 Z", "#c9922e", width=13)
            + shade("M-35 10 H-10 L-30 120 H-62 Z", "#f0c76a", 0.8) + ellipse(0, 142, 22, 20, "#6b4a1a", width=10)
            + path("M-22 0 C-22 -40 22 -40 22 0", width=13) + "</g>")


def krampus():
    mane = [(600, 330), (720, 350), (830, 450), (862, 620), (842, 800), (790, 930), (782, 800), (815, 660), (795, 530), (715, 455),
            (600, 432), (485, 455), (405, 530), (385, 660), (418, 800), (410, 930), (358, 800), (338, 620), (370, 450), (480, 350)]
    goatee = [(520, 865), (600, 850), (680, 865), (665, 980), (600, 1120), (535, 980)]
    brow = [(425, 535), (470, 485), (560, 515), (588, 558), (515, 540)]
    ear = "M350 560 C270 530 190 540 140 590 C200 660 290 690 360 665 Z"
    tongue = "M552 778 C560 900 545 1010 590 1120 C620 1185 690 1170 690 1100 C690 1000 645 900 650 778 C620 795 580 795 552 778 Z"
    fang = "M520 762 L552 758 L540 832 Z"
    head = (
        path(ear, FUR, width=13) + shade("M330 590 C270 570 220 575 180 595 C230 635 290 650 335 640 Z", "#a5616a", 0.8)
        + mirror(path(ear, FUR, width=13) + shade("M330 590 C270 570 220 575 180 595 C230 635 290 650 335 640 Z", "#a5616a", 0.8))
        + horn() + mirror(horn())
        + path(shaggy(mane, 44, 46, seed=8, lean=0.4, gravity=0.35), FUR)
        + "".join(path(f"M{x} {y} q{d} 40 {d * 2} 70", stroke=FUR_L, width=9) for x, y, d in
                  ((480, 390, -14), (560, 372, -5), (640, 372, 5), (720, 390, 14), (395, 520, -8), (805, 520, 8), (375, 680, 4), (825, 680, -4), (400, 800, 8), (800, 800, -8)))
        + blush(480, 660, 70, "#6b1414", 0.4) + blush(720, 660, 70, "#6b1414", 0.4)
        + path(shaggy(brow, 26, 20, seed=3, gravity=-0.2), FUR_D, width=8) + mirror(path(shaggy(brow, 26, 20, seed=3, gravity=-0.2), FUR_D, width=8))
        + path(shaggy(goatee, 38, 34, seed=5), FUR)
        + path(tongue, "#d62839") + path("M600 810 C610 920 600 1000 635 1090", stroke="#8f1422", width=13)
        + path(fang, "#fff6e0", width=8) + mirror(path(fang, "#fff6e0", width=8))
    )
    torso = [(860, 455), (1000, 480), (1140, 455), (1270, 500), (1350, 680), (1370, 900), (1340, 1120), (1370, 1330), (1290, 1480), (1140, 1440),
             (1000, 1500), (860, 1440), (710, 1480), (630, 1330), (660, 1120), (630, 900), (650, 680), (730, 500)]
    chain = "M690 560 C850 800 1100 960 1345 1060"
    body = (
        path(shaggy(torso, 76, 84, seed=11), FUR, width=16)
        + tufts((650, 560, 1350, 1420), 60, FUR_L, 80, 12, seed=4, inside=in_ellipse(1000, 980, 330, 440))
        + tufts((650, 560, 1350, 1420), 45, FUR_D, 80, 14, seed=9, inside=in_ellipse(1000, 980, 330, 440))
        + path(chain, stroke=INK, width=58) + path(chain, stroke="#9aa3ab", width=34, stroke_dasharray="34 30") + path(chain, stroke="#5d666e", width=14)
        + path("M640 1120 C850 1200 1150 1200 1360 1120", stroke=INK, width=84) + path("M640 1120 C850 1200 1150 1200 1360 1120", stroke="#7a3b1d", width=60)
        + cowbell(780, 1200, 1.1) + cowbell(1000, 1225, 1.4) + cowbell(1220, 1200, 1.1)
    )
    tail = path("M1250 1300 C1500 1400 1650 1300 1640 1120 C1630 980 1740 900 1800 960", stroke=INK, width=70) + path(
        "M1250 1300 C1500 1400 1650 1300 1640 1120 C1630 980 1740 900 1800 960", stroke=FUR, width=44) + path(
        shaggy([(1780, 900), (1860, 860), (1900, 960), (1830, 1030), (1770, 990)], 50, 50, seed=2), FUR_D)

    def furry(w1, w2, y2, seed):
        line = [(200 - w1, 200), (200, 120), (200 + w1, 200), (200 + w2 + 8, 500), (200 + w2, y2), (200, y2 + 30), (200 - w2, y2), (200 - w2 - 8, 500)]
        return path(shaggy(line, 62, 48, seed=seed), FUR, width=13) + tufts((130, 200, 270, y2 - 60), 14, FUR_L, 60, 10, seed=seed)

    claws = "".join(path(f"M{x - 16} 905 L{x + 16} 905 L{x + d} 985 Z", "#efe3c0", width=9) for x, d in ((145, -12), (200, 0), (255, 12)))
    forearm = claws + path("M118 780 C100 900 130 935 200 935 C270 935 300 900 282 780 Z", "#57343a", width=13) + furry(92, 88, 770, 21)
    hoof = path("M120 800 H280 L320 945 H206 L200 880 L194 945 H80 Z", "#1b1416", width=14) + furry(110, 88, 790, 33)
    return {
        "name": {"de": "Krampus", "en": "Krampus"},
        "order": 30,
        "pictures": {"head": ("head", head), "body": ("body", body), "tail": ("body", tail), "arm": ("limb", furry(104, 92, 820, 13)),
                     "forearm": ("limb", forearm), "thigh": ("limb", furry(135, 110, 820, 17)), "hoof": ("limb", hoof)},
        "sprites": [("tail", "body", "full"), *legs("thigh", "hoof"), ("body", "body", "full"), *arms("arm", "forearm"), ("head", "head", "always")],
    }


# ---------------------------------------------------------------- Engel

GOLD, GOLD_D, GOLD_L = "#f6c94a", "#c98f1c", "#fff0a8"
GOWN, GOWN_D = "#fffdf6", "#cfdcec"


def wing(tips, root, row2, root2):
    """Left wing: long feathers from the root to the tips, a short row on top."""
    def feather(x0, y0, x1, y1, w, color):
        dx, dy = x1 - x0, y1 - y0
        l = math.hypot(dx, dy)
        nx, ny = -dy / l * w, dx / l * w
        return path(f"M{x0:.0f} {y0:.0f} C{x0 + dx * .4 + nx:.0f} {y0 + dy * .4 + ny:.0f} {x0 + dx * .9 + nx:.0f} {y0 + dy * .9 + ny:.0f} {x1:.0f} {y1:.0f} "
                    f"C{x0 + dx * .95 - nx:.0f} {y0 + dy * .95 - ny:.0f} {x0 + dx * .4 - nx:.0f} {y0 + dy * .4 - ny:.0f} {x0:.0f} {y0:.0f} Z", color, width=13)
    return ("".join(feather(*root, *t, 62, "#ffffff") for t in tips) + "".join(feather(*root2, *t, 54, "#e6eefb") for t in row2))


def angel():
    curls = [(390, 800), (366, 690), (372, 570), (405, 465), (480, 385), (600, 352), (720, 385), (795, 465), (828, 570), (834, 690), (810, 800)]
    rnd = random.Random(2)
    hair = ""
    for i, (x, y) in enumerate(curl for pair in zip(curls, curls[1:] + curls[-1:]) for curl in (pair[0], ((pair[0][0] + pair[1][0]) / 2, (pair[0][1] + pair[1][1]) / 2))):
        r = rnd.uniform(48, 68)
        x, y = x + rnd.uniform(-16, 16), y + rnd.uniform(-16, 16)
        hair += ellipse(round(x), round(y), round(r), round(r), GOLD, width=11)
        hair += path(f"M{x + r * .45:.0f} {y:.0f} A{r * .45:.0f} {r * .45:.0f} 0 1 0 {x:.0f} {y + r * .45:.0f} A{r * .25:.0f} {r * .25:.0f} 0 1 0 {x - r * .1:.0f} {y - r * .05:.0f}", stroke=GOLD_D, width=9)
    halo = (ellipse(600, 190, 235, 62, "none", "#fff3b0", 74, 0.35) + ellipse(600, 190, 235, 62, "none", INK, 46) + ellipse(600, 190, 235, 62, "none", GOLD, 28)
            + path("M400 170 C460 135 560 125 640 128", stroke=GOLD_L, width=10))
    head = halo + hair + blush(478, 685, 75, "#ff7d8c", 0.6) + blush(722, 685, 75, "#ff7d8c", 0.6) + star(395, 330, 40, width=8) + star(838, 360, 30, width=8)
    small = wing([(70, 620), (20, 760), (30, 900), (90, 1030), (180, 1130)], (430, 1000), [(190, 740), (160, 860), (190, 960), (250, 1040)], (440, 990))
    behind = small + mirror(small)
    big = wing([(250, 60), (110, 190), (40, 360), (30, 550), (80, 740), (170, 920), (290, 1080), (430, 1210)], (900, 680),
               [(430, 260), (330, 390), (300, 540), (330, 690), (410, 820), (520, 930)], (900, 660))
    wings = big + mirror(big, 2000)
    gown = ("M860 452 C780 455 720 480 700 560 C660 720 700 900 720 1000 C690 1350 560 1800 480 2110 C560 2190 640 2130 700 2170 C780 2220 850 2150 930 2185 "
            "C1010 2215 1080 2150 1160 2180 C1240 2205 1310 2130 1390 2165 C1450 2180 1500 2150 1520 2110 C1440 1800 1310 1350 1280 1000 "
            "C1300 900 1340 720 1300 560 C1280 480 1220 455 1140 452 C1090 520 910 520 860 452 Z")
    trim = "M497 2050 C575 2130 640 2070 705 2110 C785 2160 855 2090 932 2125 C1010 2155 1080 2090 1160 2120 C1240 2145 1310 2070 1385 2105 C1440 2120 1485 2090 1503 2050"
    body = (
        path(gown, GOWN, width=16)
        + shade("M720 560 C680 720 720 900 740 1000 C710 1350 590 1800 510 2090 L690 2130 C760 1700 800 1200 790 1000 C780 850 760 700 800 500 Z", GOWN_D, 0.75)
        + path("M900 1080 C880 1400 830 1800 800 2090 M1100 1080 C1120 1400 1170 1800 1200 2090 M1000 1100 V2110", stroke=GOWN_D, width=16)
        + path(trim, stroke=INK, width=54) + path(trim, stroke=GOLD, width=32)
        + path("M715 985 C850 1045 1150 1045 1285 985", stroke=INK, width=72) + path("M715 985 C850 1045 1150 1045 1285 985", stroke=GOLD, width=48)
        + path("M1000 1035 C960 1150 950 1250 930 1340 M1010 1035 C1050 1150 1060 1230 1085 1310", stroke=INK, width=46)
        + path("M1000 1035 C960 1150 950 1250 930 1340 M1010 1035 C1050 1150 1060 1230 1085 1310", stroke=GOLD, width=26)
        + path("M860 455 C900 570 1100 570 1140 455", stroke=INK, width=50) + path("M860 455 C900 570 1100 570 1140 455", stroke=GOLD, width=28)
        + star(1000, 740, 95, GOLD, width=13) + star(820, 1500, 40, GOLD_L, width=8) + star(1190, 1650, 46, GOLD_L, width=8) + star(980, 1850, 36, GOLD_L, width=8)
    )
    arm = path(capsule(110, 104), GOWN, width=14) + shade("M108 240 C98 450 104 650 118 780 L155 800 C135 600 135 400 152 180 Z", GOWN_D, 0.75)
    cuff = "M42 770 C110 830 290 830 358 770"
    sleeve = (path("M98 220 A102 102 0 0 1 302 220 L358 770 C290 830 110 830 42 770 Z", GOWN, width=14)
              + shade("M112 240 C100 450 80 600 60 765 L120 790 C125 560 130 400 150 180 Z", GOWN_D, 0.75)
              + path(cuff, stroke=INK, width=46) + path(cuff, stroke=GOLD, width=26))
    return {
        "name": {"de": "Engel", "en": "Angels"},
        "order": 40,
        "pictures": {"head": ("head", head), "behind": ("head", behind), "wings": ("body", wings), "body": ("body", body),
                     "arm": ("limb", arm), "sleeve": ("limb", sleeve)},
        "sprites": [("behind", "head", "close"), ("wings", "body", "full"), ("body", "body", "full"), *arms("arm", "sleeve"), ("head", "head", "always")],
    }


FILTERS = {"nikolaus": nikolaus, "ruprecht": ruprecht, "krampus": krampus, "engel": angel}

# ---------------------------------------------------------------- output

FACE = (  # a neutral comic face for the buttons of the filter strip
    '<ellipse cx="600" cy="640" rx="196" ry="245" fill="#f2c39b" stroke="#24130f" stroke-width="12"/>'
    '<circle cx="530" cy="600" r="20" fill="#24130f"/><circle cx="670" cy="600" r="20" fill="#24130f"/>'
    '<path d="M585 640 Q575 690 612 688" fill="none" stroke="#24130f" stroke-width="10" stroke-linecap="round"/>'
    '<path d="M545 745 Q600 800 655 745" fill="#8d2a25" stroke="#24130f" stroke-width="10" stroke-linejoin="round"/>'
)


def templates() -> dict[str, str]:
    """Drawing templates: a pale person with the reference points. Draw on top, then hide it."""
    grey = {"fill": "#e9edf1", "stroke": "#9aa7b3", "width": 6}

    def point(x, y, label, dx=22, dy=-18):
        return (f'<circle cx="{x}" cy="{y}" r="11" fill="#e0007a"/><text x="{x + dx}" y="{y + dy}" font-family="sans-serif" '
                f'font-size="30" fill="#e0007a">{label} ({x}, {y})</text>')

    limb = path(capsule(80, 70, 120, 880), **grey)
    return {
        "head": ellipse(600, 620, 170, 235, **grey) + path("M410 600 C380 300 820 300 790 600", stroke=grey["stroke"], width=6)
        + point(530, 600, "eye", -250, -30) + point(670, 600, "eye") + point(600, 750, "mouth")
        + path("M860 440 V840 M840 440 H880 M840 840 H880", stroke="#e0007a", width=5)
        + '<text x="890" y="650" font-family="sans-serif" font-size="30" fill="#e0007a">face 400</text>',
        "body": ellipse(1000, 290, 105, 145, **grey) + path("M760 500 L1240 500 L1150 1120 L850 1120 Z", **grey)
        + path("M850 1120 L870 1650 L880 2180 M1150 1120 L1130 1650 L1120 2180", stroke=grey["stroke"], width=120, opacity=0.4)
        + point(760, 500, "shoulder", -420) + point(1240, 500, "shoulder") + point(850, 1120, "hip", -330) + point(1150, 1120, "hip")
        + point(870, 1650, "knee (about)", -480) + point(880, 2180, "ankle (about)", -490),
        "limb": limb + point(200, 200, "from", -190, -40) + point(200, 800, "to", -190, 60),
        "hand": path("M420 430 H580 V560 H420 Z", **grey) + point(500, 500, "joint"),
    }


def render(svg_files: list[tuple[Path, Path, int, int]]) -> None:
    """SVG → PNG with a transparent background, by Chromium (snap: only below the home folder)."""
    browser = next((b for b in ("chromium", "chromium-browser", "google-chrome") if shutil.which(b)), None)
    if not browser:
        sys.exit("Chromium not found")
    work = ROOT / "temp" / "art"
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        for svg, png, w, h in svg_files:
            page, shot = Path(tmp) / "page.html", Path(tmp) / "shot.png"
            page.write_text(f'<body style="margin:0;background:transparent">{svg.read_text()}</body>'.replace(
                "<svg ", f'<svg style="display:block;width:{w}px;height:{h}px" ', 1))
            subprocess.run([browser, "--headless=new", f"--user-data-dir={tmp}/profile", "--hide-scrollbars",
                            "--default-background-color=00000000", f"--window-size={w},{h + 200}", f"--screenshot={shot}",
                            page.as_uri()], check=True, capture_output=True)
            png.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(shot) as img:
                img = img.convert("RGBA").crop((0, 0, w, h))
                # 256 colors are plenty for comics and load much faster on the Pi
                img.quantize(256, method=Image.Quantize.FASTOCTREE).save(png, optimize=True)
            print(png.relative_to(ROOT), f"{png.stat().st_size // 1024} KB")


def main() -> None:
    import json

    for name, content in templates().items():
        w, h, _ = SIZES[name]
        svg = ROOT / "art/templates" / f"{name}.svg"
        svg.parent.mkdir(parents=True, exist_ok=True)
        svg.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">{content}</svg>\n')

    for fid in sys.argv[1:] or FILTERS:
        filt = FILTERS[fid]()
        out, src = ROOT / "frontend/filters" / fid, ROOT / "art/svg" / fid
        src.mkdir(parents=True, exist_ok=True)
        out.mkdir(parents=True, exist_ok=True)
        pictures = dict(filt["pictures"])
        # button picture: the head costume on the comic face
        behind = filt["pictures"].get("behind", ("", ""))[1]
        pictures["icon"] = ("icon", f'<svg viewBox="130 20 940 1180" width="400" height="400">{behind}{FACE}{filt["pictures"]["head"][1]}</svg>')
        jobs = []
        for name, (anchor, content) in pictures.items():
            w, h, scale = SIZES[anchor]
            svg = src / f"{name}.svg"
            svg.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}">{content}</svg>\n')
            jobs.append((svg, out / f"{name}.png", round(w * scale), round(h * scale)))
        sprites = []
        for name, anchor, when, *rest in filt["sprites"]:
            sprite = {"file": f"{name}.png", "anchor": anchor, "when": when}
            if rest:
                sprite["joints"] = [r for r in rest if isinstance(r, str)]
                if rest[-1] is True:
                    sprite["flip"] = True
            sprites.append(sprite)
        lines = ",\n".join("    " + json.dumps(s) for s in sprites)
        (out / "filter.json").write_text(
            f'{{\n  "name": {json.dumps(filt["name"], ensure_ascii=False)},\n  "order": {filt["order"]},\n'
            f'  "sprites": [\n{lines}\n  ]\n}}\n')
        render(jobs)


if __name__ == "__main__":
    main()
