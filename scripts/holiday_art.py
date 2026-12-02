"""Draws the holidays' own artwork (original vector art, no photos or third-party pictures) and writes it as WebP:
web/public/holidays/<key>.webp, the banner behind a holiday row's title (2400x240: wide and low as the row's head,
drawn at its right end), and <key>-og.webp, the
holiday page's sharing picture (1200x630, with its name). Run from the project root after a change (all, or only the
holidays named):

    python scripts/holiday_art.py web [key ...]

Objects, plants, lights and patterns only: no people, faces or religious figures, and no art for a day of mourning
or memorial (mourning.days).
"""

from __future__ import annotations

import io
import math
import random
import sys
from collections.abc import Callable
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright  # pyrefly: ignore[missing-import]  (a local tool, not a project dependency)

web = Path(sys.argv[1]).resolve()
out = web / "public/holidays"
fonts = web / "node_modules/@fontsource"


def stars(rnd: random.Random, w: int, h: int, n: int, colour: str = "#fff") -> str:
    return "".join(
        f'<circle cx="{rnd.uniform(0, w):.0f}" cy="{rnd.uniform(0, h):.0f}" r="{rnd.uniform(0.6, 2.2):.1f}" '
        f'fill="{colour}" opacity="{rnd.uniform(0.25, 0.9):.2f}"/>'
        for _ in range(n)
    )


def snow(rnd: random.Random, w: int, h: int, n: int) -> str:
    flakes = []
    for _ in range(n):
        x, y, r = rnd.uniform(0, w), rnd.uniform(0, h), rnd.uniform(5, 13)
        arms = "".join(
            f'<line x1="{x:.0f}" y1="{y:.0f}" x2="{x + r * math.cos(a):.1f}" y2="{y + r * math.sin(a):.1f}"/>'
            for a in (k * math.pi / 3 for k in range(6))
        )
        flakes.append(
            f'<g stroke="#e8f4ff" stroke-width="1.6" stroke-linecap="round" opacity="{rnd.uniform(0.35, 0.8):.2f}">{arms}</g>'
        )
    return "".join(flakes)


def bulbs(w: int, sag: float, top: float, colours: list[str]) -> str:
    """A string of glowing lights across the top."""
    path = f'<path d="M0 {top} Q {w / 2} {top + sag * 2} {w} {top}" fill="none" stroke="#2a2f3a" stroke-width="3"/>'
    lights = []
    n = 22
    for i in range(1, n):
        t = i / n
        x = w * t
        y = (1 - t) ** 2 * top + 2 * (1 - t) * t * (top + sag * 2) + t**2 * top
        c = colours[i % len(colours)]
        lights.append(f'<circle cx="{x:.0f}" cy="{y + 14:.0f}" r="22" fill="{c}" opacity=".28" filter="url(#blur)"/>'
                      f'<ellipse cx="{x:.0f}" cy="{y + 14:.0f}" rx="7" ry="10" fill="{c}"/>'
                      f'<rect x="{x - 4:.0f}" y="{y:.0f}" width="8" height="6" rx="1" fill="#7a7f8c"/>')  # fmt: skip
    return path + "".join(lights)


def tree(x: float, base: float, size: float) -> str:
    tiers = []
    for i, (width, rise) in enumerate([(1.0, 0.0), (0.78, 0.26), (0.56, 0.5)]):
        y = base - size * rise
        half = size * 0.42 * width
        tiers.append(f'<path d="M{x - half:.0f} {y:.0f} L{x:.0f} {y - size * 0.42:.0f} L{x + half:.0f} {y:.0f} Z" '
                     f'fill="url(#pine)" opacity="{0.95 - i * 0.05:.2f}"/>')  # fmt: skip
    top = base - size * 0.92
    star = " ".join(
        f"{x + (18 if k % 2 == 0 else 7) * math.sin(k * math.pi / 5):.1f},{top + -(18 if k % 2 == 0 else 7) * math.cos(k * math.pi / 5):.1f}"
        for k in range(10)
    )
    garland = "".join(
        f'<circle cx="{x + size * 0.32 * math.sin(k * 1.7):.0f}" cy="{base - size * (0.1 + 0.07 * k):.0f}" r="5" fill="{c}"/>'
        for k, c in enumerate(
            [
                "#ff3b6b",
                "#ffd166",
                "#5ce1ff",
                "#ff3b6b",
                "#b6ff3b",
                "#ffd166",
                "#5ce1ff",
                "#ff9f1c",
                "#ff3b6b",
                "#ffd166",
            ]
        )
    )
    return (
        f'<rect x="{x - 12:.0f}" y="{base:.0f}" width="24" height="{size * 0.12:.0f}" fill="#5b3a1e"/>'
        + "".join(tiers)
        + garland
        + f'<circle cx="{x:.0f}" cy="{top:.0f}" r="34" fill="#ffd166" opacity=".35" filter="url(#blur)"/>'
        + f'<polygon points="{star}" fill="#ffd166"/>'
    )


def menorah(cx: float, base: float, scale: float) -> str:
    parts = [f'<rect x="{cx - 70 * scale:.0f}" y="{base:.0f}" width="{140 * scale:.0f}" height="{12 * scale:.0f}" rx="5" fill="#e8b94a"/>',
             f'<rect x="{cx - 6 * scale:.0f}" y="{base - 150 * scale:.0f}" width="{12 * scale:.0f}" height="{150 * scale:.0f}" fill="#e8b94a"/>']  # fmt: skip
    for k in range(1, 5):
        r = 34 * k * scale
        parts.append(f'<path d="M{cx - r:.0f} {base - 150 * scale:.0f} A {r:.0f} {r:.0f} 0 0 0 {cx + r:.0f} {base - 150 * scale:.0f}" '
                     f'fill="none" stroke="#e8b94a" stroke-width="{9 * scale:.0f}"/>')  # fmt: skip
    for k in range(-4, 5):
        x = cx + k * 34 * scale
        top = base - (150 + (26 if k == 0 else 0)) * scale
        parts.append(f'<rect x="{x - 6 * scale:.0f}" y="{top - 34 * scale:.0f}" width="{12 * scale:.0f}" height="{34 * scale:.0f}" rx="2" fill="#f4f1ea"/>'
                     f'<circle cx="{x:.0f}" cy="{top - 52 * scale:.0f}" r="{26 * scale:.0f}" fill="#ffb347" opacity=".35" filter="url(#blur)"/>'
                     f'<path d="M{x:.0f} {top - 70 * scale:.0f} C {x + 11 * scale:.0f} {top - 52 * scale:.0f} {x + 8 * scale:.0f} {top - 38 * scale:.0f} {x:.0f} {top - 38 * scale:.0f} '
                     f'C {x - 8 * scale:.0f} {top - 38 * scale:.0f} {x - 11 * scale:.0f} {top - 52 * scale:.0f} {x:.0f} {top - 70 * scale:.0f} Z" fill="#ffd166"/>')  # fmt: skip
    return "".join(parts)


def fireworks(rnd: random.Random, w: int, h: int, n: int) -> str:
    out = []
    for _ in range(n):
        x, y, r = rnd.uniform(60, w - 60), rnd.uniform(40, h * 0.8), rnd.uniform(40, 110)
        c = rnd.choice(["#ff2e93", "#19e3ff", "#ffd166", "#b6ff3b", "#c77dff"])
        rays = "".join(
            f'<line x1="{x + r * 0.25 * math.cos(a):.0f}" y1="{y + r * 0.25 * math.sin(a):.0f}" x2="{x + r * math.cos(a):.0f}" '
            f'y2="{y + r * math.sin(a):.0f}"/><circle cx="{x + r * 1.08 * math.cos(a):.0f}" cy="{y + r * 1.08 * math.sin(a):.0f}" r="3" fill="{c}"/>'
            for a in (k * 2 * math.pi / 16 for k in range(16))
        )
        out.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r:.0f}" fill="{c}" opacity=".12" filter="url(#blur)"/>'
                   f'<g stroke="{c}" stroke-width="2.4" stroke-linecap="round">{rays}</g>')  # fmt: skip
    return "".join(out)


def confetti(rnd: random.Random, w: int, h: int, n: int) -> str:
    return "".join(
        f'<rect x="{rnd.uniform(0, w):.0f}" y="{rnd.uniform(0, h):.0f}" width="{rnd.uniform(6, 14):.0f}" height="{rnd.uniform(3, 7):.0f}" '
        f'fill="{rnd.choice(["#ff2e93", "#19e3ff", "#ffd166", "#b6ff3b", "#c77dff"])}" transform="rotate({rnd.uniform(0, 180):.0f} '
        f'{rnd.uniform(0, w):.0f} {rnd.uniform(0, h):.0f})" opacity=".8"/>'
        for _ in range(n)
    )


def mask(x: float, y: float, s: float, colour: str, tilt: float) -> str:
    return (f'<g transform="rotate({tilt} {x} {y})"><path d="M{x - 70 * s} {y} C {x - 70 * s} {y - 40 * s} {x - 20 * s} {y - 36 * s} {x} {y - 14 * s} '
            f'C {x + 20 * s} {y - 36 * s} {x + 70 * s} {y - 40 * s} {x + 70 * s} {y} C {x + 70 * s} {y + 34 * s} {x + 24 * s} {y + 40 * s} {x} {y + 18 * s} '
            f'C {x - 24 * s} {y + 40 * s} {x - 70 * s} {y + 34 * s} {x - 70 * s} {y} Z" fill="{colour}"/>'
            f'<ellipse cx="{x - 32 * s}" cy="{y}" rx="{17 * s}" ry="{11 * s}" fill="#120a1f"/>'
            f'<ellipse cx="{x + 32 * s}" cy="{y}" rx="{17 * s}" ry="{11 * s}" fill="#120a1f"/>'
            f'<path d="M{x + 70 * s} {y} q {40 * s} {-10 * s} {60 * s} {30 * s}" stroke="#ffd166" stroke-width="{4 * s}" fill="none"/></g>')  # fmt: skip


def lantern(x: float, top: float, s: float) -> str:
    return (f'<line x1="{x}" y1="0" x2="{x}" y2="{top}" stroke="#c9a54a" stroke-width="2"/>'
            f'<circle cx="{x}" cy="{top + 50 * s}" r="{46 * s}" fill="#ffb347" opacity=".3" filter="url(#blur)"/>'
            f'<path d="M{x - 22 * s} {top + 14 * s} L{x + 22 * s} {top + 14 * s} L{x + 30 * s} {top + 50 * s} L{x + 22 * s} {top + 86 * s} '
            f'L{x - 22 * s} {top + 86 * s} L{x - 30 * s} {top + 50 * s} Z" fill="#ffcf70" stroke="#c9a54a" stroke-width="{3 * s}"/>'
            f'<path d="M{x - 14 * s} {top} L{x + 14 * s} {top} L{x + 22 * s} {top + 14 * s} L{x - 22 * s} {top + 14 * s} Z" fill="#c9a54a"/>'
            f'<path d="M{x - 22 * s} {top + 86 * s} L{x + 22 * s} {top + 86 * s} L{x} {top + 104 * s} Z" fill="#c9a54a"/>')  # fmt: skip


# ---- The other holidays' motifs (2.12.2026): objects, plants, lights and patterns only; no people, faces or
# religious figures, and nothing for a day of mourning or memorial.
def f(v: float) -> str:
    return f"{v:.1f}"


def heart(x: float, y: float, s: float, c: str, op: float = 1) -> str:
    return (f'<path d="M{f(x)} {f(y + 30 * s)} C {f(x - 62 * s)} {f(y - 8 * s)} {f(x - 30 * s)} {f(y - 56 * s)} {f(x)} {f(y - 24 * s)} '
            f'C {f(x + 30 * s)} {f(y - 56 * s)} {f(x + 62 * s)} {f(y - 8 * s)} {f(x)} {f(y + 30 * s)} Z" fill="{c}" opacity="{op}"/>')  # fmt: skip


def hearts(rnd: random.Random, w: int, h: int, n: int, colours: list[str]) -> str:
    return "".join(heart(rnd.uniform(0, w), rnd.uniform(0, h), rnd.uniform(0.15, 0.35), rnd.choice(colours), 0.5) for _ in range(n))


def crescent(x: float, y: float, r: float, c: str = "#ffe08a") -> str:
    return (f'<circle cx="{f(x)}" cy="{f(y)}" r="{f(r * 1.5)}" fill="{c}" opacity=".18" filter="url(#blur)"/>'
            f'<circle cx="{f(x)}" cy="{f(y)}" r="{f(r)}" fill="{c}"/>'
            f'<circle cx="{f(x + r * 0.38)}" cy="{f(y - r * 0.22)}" r="{f(r * 0.92)}" fill="url(#bg)"/>')  # fmt: skip


def star_points(x: float, y: float, r: float, n: int, inner: float) -> str:
    return " ".join(
        f"{f(x + (r if k % 2 == 0 else r * inner) * math.sin(k * math.pi / n))},"
        f"{f(y - (r if k % 2 == 0 else r * inner) * math.cos(k * math.pi / n))}"
        for k in range(2 * n)
    )


def star8(x: float, y: float, r: float, c: str, op: float = 1) -> str:
    return f'<polygon points="{star_points(x, y, r, 8, 0.62)}" fill="{c}" opacity="{op}"/>'


def flame(x: float, base: float, s: float) -> str:
    return (f'<ellipse cx="{f(x)}" cy="{f(base - 60 * s)}" rx="{f(70 * s)}" ry="{f(80 * s)}" fill="#ff7a1a" opacity=".35" filter="url(#blur)"/>'
            f'<path d="M{f(x)} {f(base - 130 * s)} C {f(x + 55 * s)} {f(base - 70 * s)} {f(x + 45 * s)} {f(base)} {f(x)} {f(base)} '
            f'C {f(x - 45 * s)} {f(base)} {f(x - 55 * s)} {f(base - 70 * s)} {f(x - 10 * s)} {f(base - 105 * s)} '
            f'C {f(x - 8 * s)} {f(base - 80 * s)} {f(x + 5 * s)} {f(base - 85 * s)} {f(x)} {f(base - 130 * s)} Z" fill="#ff7a1a"/>'
            f'<path d="M{f(x)} {f(base - 80 * s)} C {f(x + 28 * s)} {f(base - 45 * s)} {f(x + 22 * s)} {f(base)} {f(x)} {f(base)} '
            f'C {f(x - 22 * s)} {f(base)} {f(x - 28 * s)} {f(base - 45 * s)} {f(x)} {f(base - 80 * s)} Z" fill="#ffd166"/>')  # fmt: skip


def logs(x: float, base: float, s: float) -> str:
    return "".join(
        f'<rect x="{f(x - 75 * s)}" y="{f(base - 10 * s)}" width="{f(150 * s)}" height="{f(20 * s)}" rx="{f(10 * s)}" '
        f'fill="#6b3f1f" transform="rotate({a} {f(x)} {f(base)})"/>'
        for a in (-14, 14)
    )


def sparks(rnd: random.Random, x: float, base: float, spread: float, n: int) -> str:
    return "".join(
        f'<circle cx="{f(x + rnd.uniform(-spread, spread))}" cy="{f(base - rnd.uniform(0, spread * 2.2))}" r="{rnd.uniform(1.5, 3.5):.1f}" '
        f'fill="{rnd.choice(["#ffd166", "#ff9f1c", "#fff3c4"])}" opacity="{rnd.uniform(0.4, 0.95):.2f}"/>'
        for _ in range(n)
    )


def balloon(x: float, y: float, s: float, c: str) -> str:
    return (f'<path d="M{f(x)} {f(y + 46 * s)} q {f(10 * s)} {f(40 * s)} {f(-6 * s)} {f(90 * s)}" stroke="#ffffff" stroke-width="{f(2 * s)}" fill="none"/>'
            f'<ellipse cx="{f(x)}" cy="{f(y)}" rx="{f(36 * s)}" ry="{f(44 * s)}" fill="{c}"/>'
            f'<ellipse cx="{f(x - 12 * s)}" cy="{f(y - 16 * s)}" rx="{f(8 * s)}" ry="{f(13 * s)}" fill="#fff" opacity=".35"/>'
            f'<path d="M{f(x - 6 * s)} {f(y + 50 * s)} L{f(x + 6 * s)} {f(y + 50 * s)} L{f(x)} {f(y + 42 * s)} Z" fill="{c}"/>')  # fmt: skip


def flower(x: float, y: float, s: float, c: str, centre: str = "#ffd166") -> str:
    petals = "".join(
        f'<circle cx="{f(x + 14 * s * math.cos(a))}" cy="{f(y + 14 * s * math.sin(a))}" r="{f(10 * s)}" fill="{c}"/>'
        for a in (k * 2 * math.pi / 5 for k in range(5))
    )
    return petals + f'<circle cx="{f(x)}" cy="{f(y)}" r="{f(7 * s)}" fill="{centre}"/>'


def meadow(rnd: random.Random, w: int, h: int, n: int, colours: list[str], top: float) -> str:
    """Small flowers; on a sharing picture only on its right half (the title is on the left)."""
    left = 0 if w / h > 4 else w * 0.55
    return "".join(
        flower(rnd.uniform(left, w), rnd.uniform(top, h), rnd.uniform(0.4, 0.9) * z(w, h) / 240, rnd.choice(colours)) for _ in range(n)
    )


def wheat(x: float, base: float, s: float, tilt: float) -> str:
    grains = "".join(
        f'<ellipse cx="{f(x + side * 9 * s)}" cy="{f(base - (120 + 14 * k) * s)}" rx="{f(5 * s)}" ry="{f(11 * s)}" fill="#f2c14e" '
        f'transform="rotate({side * 28} {f(x + side * 9 * s)} {f(base - (120 + 14 * k) * s)})"/>'
        for k in range(6)
        for side in (-1, 1)
    )
    return (f'<g transform="rotate({tilt} {f(x)} {f(base)})"><line x1="{f(x)}" y1="{f(base)}" x2="{f(x)}" y2="{f(base - 205 * s)}" '
            f'stroke="#d9a93b" stroke-width="{f(3 * s)}"/>{grains}<ellipse cx="{f(x)}" cy="{f(base - 210 * s)}" rx="{f(5 * s)}" ry="{f(12 * s)}" fill="#f2c14e"/></g>')  # fmt: skip


def bunting(w: float, y: float, sag: float, colours: list[str], n: int, size: float) -> str:
    out = [f'<path d="M0 {f(y)} Q {f(w / 2)} {f(y + sag * 2)} {f(w)} {f(y)}" fill="none" stroke="#d8dde8" stroke-width="2"/>']
    for i in range(1, n):
        t = i / n
        x = w * t
        yy = (1 - t) ** 2 * y + 2 * (1 - t) * t * (y + sag * 2) + t**2 * y
        out.append(f'<path d="M{f(x - size * 0.6)} {f(yy)} L{f(x + size * 0.6)} {f(yy)} L{f(x)} {f(yy + size * 1.2)} Z" fill="{colours[i % len(colours)]}"/>')
    return "".join(out)


def apple(x: float, y: float, s: float) -> str:
    return (f'<path d="M{f(x)} {f(y - 40 * s)} C {f(x - 30 * s)} {f(y - 60 * s)} {f(x - 70 * s)} {f(y - 30 * s)} {f(x - 60 * s)} {f(y + 10 * s)} '
            f'C {f(x - 50 * s)} {f(y + 55 * s)} {f(x - 15 * s)} {f(y + 60 * s)} {f(x)} {f(y + 50 * s)} '
            f'C {f(x + 15 * s)} {f(y + 60 * s)} {f(x + 50 * s)} {f(y + 55 * s)} {f(x + 60 * s)} {f(y + 10 * s)} '
            f'C {f(x + 70 * s)} {f(y - 30 * s)} {f(x + 30 * s)} {f(y - 60 * s)} {f(x)} {f(y - 40 * s)} Z" fill="#e63946"/>'
            f'<line x1="{f(x)}" y1="{f(y - 40 * s)}" x2="{f(x + 4 * s)}" y2="{f(y - 66 * s)}" stroke="#6b3f1f" stroke-width="{f(5 * s)}" stroke-linecap="round"/>'
            f'<path d="M{f(x + 6 * s)} {f(y - 58 * s)} q {f(26 * s)} {f(-22 * s)} {f(44 * s)} {f(-4 * s)} q {f(-22 * s)} {f(18 * s)} {f(-44 * s)} {f(4 * s)} Z" fill="#52b788"/>'
            f'<ellipse cx="{f(x - 30 * s)}" cy="{f(y - 10 * s)}" rx="{f(8 * s)}" ry="{f(16 * s)}" fill="#fff" opacity=".3"/>')  # fmt: skip


def honey(x: float, base: float, s: float) -> str:
    return (f'<rect x="{f(x - 40 * s)}" y="{f(base - 90 * s)}" width="{f(80 * s)}" height="{f(90 * s)}" rx="{f(14 * s)}" fill="#f4a72a"/>'
            f'<rect x="{f(x - 46 * s)}" y="{f(base - 108 * s)}" width="{f(92 * s)}" height="{f(22 * s)}" rx="{f(6 * s)}" fill="#b5651d"/>'
            f'<rect x="{f(x - 28 * s)}" y="{f(base - 66 * s)}" width="{f(56 * s)}" height="{f(34 * s)}" rx="{f(4 * s)}" fill="#fff3c4" opacity=".85"/>')  # fmt: skip


def pomegranate(x: float, y: float, s: float) -> str:
    return (f'<circle cx="{f(x)}" cy="{f(y)}" r="{f(42 * s)}" fill="#b5172f"/>'
            f'<path d="M{f(x - 14 * s)} {f(y - 38 * s)} L{f(x - 18 * s)} {f(y - 58 * s)} L{f(x - 6 * s)} {f(y - 48 * s)} L{f(x)} {f(y - 62 * s)} '
            f'L{f(x + 6 * s)} {f(y - 48 * s)} L{f(x + 18 * s)} {f(y - 58 * s)} L{f(x + 14 * s)} {f(y - 38 * s)} Z" fill="#8c1023"/>'
            f'<ellipse cx="{f(x - 16 * s)}" cy="{f(y - 10 * s)}" rx="{f(7 * s)}" ry="{f(13 * s)}" fill="#fff" opacity=".25"/>')  # fmt: skip


def matzah(x: float, y: float, s: float, tilt: float) -> str:
    dots = "".join(
        f'<circle cx="{f(x - 60 * s + 20 * s * i)}" cy="{f(y - 44 * s + 22 * s * j)}" r="{f(2.2 * s)}" fill="#a8743a"/>'
        for i in range(7)
        for j in range(5)
    )
    return (f'<g transform="rotate({tilt} {f(x)} {f(y)})"><rect x="{f(x - 75 * s)}" y="{f(y - 60 * s)}" width="{f(150 * s)}" height="{f(120 * s)}" '
            f'rx="{f(8 * s)}" fill="#e9c98f" stroke="#c99a5b" stroke-width="{f(4 * s)}"/>{dots}</g>')  # fmt: skip


def goblet(x: float, base: float, s: float) -> str:
    return (f'<path d="M{f(x - 45 * s)} {f(base - 170 * s)} L{f(x + 45 * s)} {f(base - 170 * s)} C {f(x + 45 * s)} {f(base - 105 * s)} '
            f'{f(x + 20 * s)} {f(base - 95 * s)} {f(x + 8 * s)} {f(base - 90 * s)} L{f(x + 8 * s)} {f(base - 22 * s)} L{f(x + 40 * s)} {f(base - 8 * s)} '
            f'L{f(x + 40 * s)} {f(base)} L{f(x - 40 * s)} {f(base)} L{f(x - 40 * s)} {f(base - 8 * s)} L{f(x - 8 * s)} {f(base - 22 * s)} '
            f'L{f(x - 8 * s)} {f(base - 90 * s)} C {f(x - 20 * s)} {f(base - 95 * s)} {f(x - 45 * s)} {f(base - 105 * s)} {f(x - 45 * s)} {f(base - 170 * s)} Z" fill="#d9b44a"/>'
            f'<path d="M{f(x - 40 * s)} {f(base - 150 * s)} L{f(x + 40 * s)} {f(base - 150 * s)} C {f(x + 38 * s)} {f(base - 112 * s)} '
            f'{f(x + 18 * s)} {f(base - 102 * s)} {f(x)} {f(base - 100 * s)} C {f(x - 18 * s)} {f(base - 102 * s)} {f(x - 38 * s)} {f(base - 112 * s)} '
            f'{f(x - 40 * s)} {f(base - 150 * s)} Z" fill="#8e1b3a"/>')  # fmt: skip


def sukkah(x: float, base: float, s: float) -> str:
    wd, ht = 260 * s, 190 * s
    left, top = x - wd / 2, base - ht
    slats = "".join(
        f'<rect x="{f(left - 14 * s + k * 22 * s)}" y="{f(top - 16 * s)}" width="{f(14 * s)}" height="{f(22 * s)}" rx="{f(4 * s)}" fill="#3f8f4f" '
        f'transform="rotate({(k % 3 - 1) * 12} {f(left - 7 * s + k * 22 * s)} {f(top - 5 * s)})"/>'
        for k in range(14)
    )
    fruit = "".join(
        f'<line x1="{f(left + k * wd / 6)}" y1="{f(top)}" x2="{f(left + k * wd / 6)}" y2="{f(top + (30 + 18 * (k % 2)) * s)}" stroke="#c9a54a" stroke-width="{f(1.5 * s)}"/>'
        f'<circle cx="{f(left + k * wd / 6)}" cy="{f(top + (40 + 18 * (k % 2)) * s)}" r="{f(10 * s)}" fill="{c}"/>'
        for k, c in zip(range(1, 6), ["#ff3b6b", "#ffd166", "#5ce1ff", "#ff9f1c", "#b6ff3b"], strict=True)
    )
    posts = "".join(f'<rect x="{f(px - 6 * s)}" y="{f(top)}" width="{f(12 * s)}" height="{f(ht)}" fill="#8a5a2b"/>' for px in (left, left + wd / 2, left + wd))
    return (f'<rect x="{f(left)}" y="{f(top)}" width="{f(wd)}" height="{f(ht)}" fill="#f4e3c1" opacity=".16"/>' + posts
            + f'<rect x="{f(left - 6 * s)}" y="{f(top - 4 * s)}" width="{f(wd + 12 * s)}" height="{f(10 * s)}" fill="#8a5a2b"/>' + slats + fruit)  # fmt: skip


def pennant(x: float, base: float, s: float, c: str, tilt: float) -> str:
    return (f'<g transform="rotate({tilt} {f(x)} {f(base)})"><line x1="{f(x)}" y1="{f(base)}" x2="{f(x)}" y2="{f(base - 190 * s)}" stroke="#d8c08a" '
            f'stroke-width="{f(5 * s)}" stroke-linecap="round"/><path d="M{f(x)} {f(base - 186 * s)} L{f(x + 110 * s)} {f(base - 150 * s)} '
            f'L{f(x)} {f(base - 114 * s)} Z" fill="{c}"/><circle cx="{f(x)}" cy="{f(base - 192 * s)}" r="{f(7 * s)}" fill="#ffd166"/></g>')  # fmt: skip


def scroll(x: float, y: float, s: float) -> str:
    lines = "".join(f'<line x1="{f(x - 52 * s)}" y1="{f(y + (k * 16 - 34) * s)}" x2="{f(x + 52 * s)}" y2="{f(y + (k * 16 - 34) * s)}" '
                    f'stroke="#c9a46a" stroke-width="{f(3 * s)}"/>' for k in range(5))  # fmt: skip
    rollers = "".join(f'<rect x="{f(px - 12 * s)}" y="{f(y - 80 * s)}" width="{f(24 * s)}" height="{f(160 * s)}" rx="{f(12 * s)}" fill="#7a3e1d"/>'
                      for px in (x - 78 * s, x + 78 * s))  # fmt: skip
    return f'<rect x="{f(x - 70 * s)}" y="{f(y - 55 * s)}" width="{f(140 * s)}" height="{f(110 * s)}" fill="#f4e3c1"/>' + lines + rollers


def blossom_tree(x: float, base: float, s: float, rnd: random.Random) -> str:
    trunk = (f'<path d="M{f(x - 10 * s)} {f(base)} L{f(x - 6 * s)} {f(base - 110 * s)} L{f(x - 50 * s)} {f(base - 160 * s)} '
             f'L{f(x - 40 * s)} {f(base - 166 * s)} L{f(x)} {f(base - 124 * s)} L{f(x + 46 * s)} {f(base - 176 * s)} L{f(x + 56 * s)} {f(base - 168 * s)} '
             f'L{f(x + 10 * s)} {f(base - 108 * s)} L{f(x + 10 * s)} {f(base)} Z" fill="#5b3a1e"/>')  # fmt: skip
    crown = "".join(
        flower(x + rnd.uniform(-95, 95) * s, base - rnd.uniform(130, 230) * s, rnd.uniform(0.6, 1.0) * s,
               rnd.choice(["#ffc8dd", "#ffafcc", "#ffffff"]), "#ff8fab")
        for _ in range(42)
    )  # fmt: skip
    return trunk + crown


def pumpkin(x: float, base: float, s: float) -> str:
    lobes = "".join(
        f'<ellipse cx="{f(x + dx * s)}" cy="{f(base - 50 * s)}" rx="{f(rx * s)}" ry="{f(50 * s)}" fill="{c}"/>'
        for dx, rx, c in ((-34, 34, "#e8590c"), (34, 34, "#e8590c"), (-14, 32, "#fd7e14"), (14, 32, "#fd7e14"))
    )
    return lobes + f'<rect x="{f(x - 6 * s)}" y="{f(base - 112 * s)}" width="{f(12 * s)}" height="{f(18 * s)}" rx="{f(3 * s)}" fill="#40692b"/>'


def bat(x: float, y: float, s: float) -> str:
    return (f'<path d="M{f(x)} {f(y)} q {f(-20 * s)} {f(-18 * s)} {f(-46 * s)} {f(-8 * s)} q {f(12 * s)} {f(6 * s)} {f(6 * s)} {f(16 * s)} '
            f'q {f(14 * s)} {f(-6 * s)} {f(22 * s)} {f(6 * s)} q {f(8 * s)} {f(-10 * s)} {f(18 * s)} {f(-6 * s)} '
            f'q {f(10 * s)} {f(-4 * s)} {f(18 * s)} {f(6 * s)} q {f(8 * s)} {f(-12 * s)} {f(22 * s)} {f(-6 * s)} '
            f'q {f(-6 * s)} {f(-10 * s)} {f(6 * s)} {f(-16 * s)} q {f(-26 * s)} {f(-10 * s)} {f(-46 * s)} {f(8 * s)} Z" fill="#0b0614"/>')  # fmt: skip


def city_wall(x0: float, x1: float, base: float, s: float) -> str:
    """Old-city stone walls at sunset: crenellations, a gate and a tower (no particular building)."""
    top = base - 110 * s
    teeth = "".join(f'<rect x="{f(x)}" y="{f(top - 18 * s)}" width="{f(16 * s)}" height="{f(18 * s)}" fill="#e0b872"/>'
                    for x in (x0 + k * 30 * s for k in range(int((x1 - x0) / (30 * s)) + 1)))  # fmt: skip
    tx = x0 + (x1 - x0) * 0.68
    tower = (f'<rect x="{f(tx - 40 * s)}" y="{f(top - 90 * s)}" width="{f(80 * s)}" height="{f(200 * s)}" fill="#d9a85c"/>'
             + "".join(f'<rect x="{f(tx - 40 * s + k * 22 * s)}" y="{f(top - 106 * s)}" width="{f(14 * s)}" height="{f(18 * s)}" fill="#d9a85c"/>' for k in range(4))
             + f'<rect x="{f(tx - 7 * s)}" y="{f(top - 60 * s)}" width="{f(14 * s)}" height="{f(30 * s)}" rx="{f(7 * s)}" fill="#5a3a22"/>')  # fmt: skip
    gx = x0 + (x1 - x0) * 0.32
    gate = (f'<path d="M{f(gx - 30 * s)} {f(base)} L{f(gx - 30 * s)} {f(base - 50 * s)} A {f(30 * s)} {f(30 * s)} 0 0 1 {f(gx + 30 * s)} '
            f'{f(base - 50 * s)} L{f(gx + 30 * s)} {f(base)} Z" fill="#5a3a22"/>')  # fmt: skip
    stones = "".join(f'<line x1="{f(x0)}" y1="{f(top + k * 22 * s)}" x2="{f(x1)}" y2="{f(top + k * 22 * s)}" stroke="#c99a52" stroke-width="{f(1.5 * s)}"/>'
                     for k in range(1, 5))  # fmt: skip
    return f'<rect x="{f(x0)}" y="{f(top)}" width="{f(x1 - x0)}" height="{f(110 * s)}" fill="#e0b872"/>' + teeth + stones + tower + gate


def umbrella(x: float, y: float, s: float, c: str) -> str:
    return (f'<path d="M{f(x - 60 * s)} {f(y + 4 * s)} A {f(60 * s)} {f(46 * s)} 0 0 1 {f(x + 60 * s)} {f(y + 4 * s)} Z" fill="{c}"/>'
            f'<path d="M{f(x)} {f(y - 40 * s)} L{f(x)} {f(y + 70 * s)} q 0 {f(12 * s)} {f(-12 * s)} {f(12 * s)}" stroke="#4a4a4a" stroke-width="{f(3 * s)}" fill="none"/>')  # fmt: skip


def hills(w: float, h: float, base: float, colour: str, rnd: random.Random, bumps: int) -> str:
    step = w / bumps
    curve = " ".join(f"Q {f(step * (k + 0.5))} {f(base - rnd.uniform(0.15, 0.4) * h)} {f(step * (k + 1))} {f(base)}" for k in range(bumps))
    return f'<path d="M0 {f(h)} L0 {f(base)} {curve} L{f(w)} {f(h)} Z" fill="{colour}"/>'


def pancakes(x: float, base: float, s: float) -> str:
    stack = "".join(
        f'<ellipse cx="{f(x)}" cy="{f(base - k * 15 * s)}" rx="{f(88 * s)}" ry="{f(20 * s)}" fill="{"#e9b872" if k % 2 else "#f3cf8e"}" '
        f'stroke="#c48a3c" stroke-width="{f(2 * s)}"/>'
        for k in range(7)
    )
    drip = (f'<path d="M{f(x - 50 * s)} {f(base - 96 * s)} q {f(50 * s)} {f(-14 * s)} {f(100 * s)} 0 l 0 {f(24 * s)} q {f(-7 * s)} {f(12 * s)} {f(-14 * s)} 0 '
            f'l {f(-20 * s)} 0 q {f(-8 * s)} {f(22 * s)} {f(-16 * s)} 0 l {f(-34 * s)} 0 q {f(-8 * s)} {f(16 * s)} {f(-16 * s)} 0 Z" fill="#f4a72a" opacity=".9"/>')  # fmt: skip
    return f'<ellipse cx="{f(x)}" cy="{f(base + 12 * s)}" rx="{f(120 * s)}" ry="{f(18 * s)}" fill="#fff" opacity=".85"/>' + stack + drip


def egg(x: float, y: float, s: float, c: str, band: str, tilt: float) -> str:
    zig = " ".join(f"{f(x - 26 * s + k * 6.5 * s)},{f(y + (4 if k % 2 else -4) * s)}" for k in range(9))
    dots = "".join(f'<circle cx="{f(x + dx * s)}" cy="{f(y + dy * s)}" r="{f(4 * s)}" fill="{band}"/>' for dx, dy in ((-10, -16), (10, -16), (0, 18)))
    return (f'<g transform="rotate({tilt} {f(x)} {f(y)})"><ellipse cx="{f(x)}" cy="{f(y)}" rx="{f(28 * s)}" ry="{f(36 * s)}" fill="{c}"/>'
            f'<polyline points="{zig}" fill="none" stroke="{band}" stroke-width="{f(4 * s)}"/>{dots}</g>')  # fmt: skip


def candle(x: float, base: float, s: float) -> str:
    return (f'<rect x="{f(x - 9 * s)}" y="{f(base - 120 * s)}" width="{f(18 * s)}" height="{f(120 * s)}" rx="{f(3 * s)}" fill="#f4f1ea"/>'
            f'<circle cx="{f(x)}" cy="{f(base - 142 * s)}" r="{f(26 * s)}" fill="#ffb347" opacity=".4" filter="url(#blur)"/>'
            f'<path d="M{f(x)} {f(base - 160 * s)} C {f(x + 11 * s)} {f(base - 142 * s)} {f(x + 8 * s)} {f(base - 126 * s)} {f(x)} {f(base - 126 * s)} '
            f'C {f(x - 8 * s)} {f(base - 126 * s)} {f(x - 11 * s)} {f(base - 142 * s)} {f(x)} {f(base - 160 * s)} Z" fill="#ffd166"/>')  # fmt: skip


def sweets(x: float, base: float, s: float) -> str:
    """A plate of round festive biscuits (ma'amoul / ka'ak)."""
    cookies = "".join(
        f'<circle cx="{f(x + dx * s)}" cy="{f(base - dy * s)}" r="{f(22 * s)}" fill="#e9c27a" stroke="#b9853a" stroke-width="{f(2 * s)}"/>'
        f'<polygon points="{star_points(x + dx * s, base - dy * s, 12 * s, 8, 0.5)}" fill="none" stroke="#b9853a" stroke-width="{f(1.5 * s)}"/>'
        for dx, dy in ((-46, 14), (0, 14), (46, 14), (-23, 46), (23, 46))
    )
    return f'<ellipse cx="{f(x)}" cy="{f(base + 6 * s)}" rx="{f(100 * s)}" ry="{f(16 * s)}" fill="#dfe7f2"/>' + cookies


def druze_star(x: float, y: float, r: float) -> str:
    """The five-coloured star of the Druze community, each point in its colour."""
    colours = ["#2e9e4f", "#e63946", "#f4d35e", "#3a86ff", "#ffffff"]
    out = [f'<circle cx="{f(x)}" cy="{f(y)}" r="{f(r * 1.3)}" fill="#fff3c4" opacity=".18" filter="url(#blur)"/>']
    for k in range(5):
        a, b, c = k * 2 * math.pi / 5, (k - 0.5) * 2 * math.pi / 5, (k + 0.5) * 2 * math.pi / 5
        pts = [(x, y), (x + r * 0.4 * math.sin(b), y - r * 0.4 * math.cos(b)), (x + r * math.sin(a), y - r * math.cos(a)),
               (x + r * 0.4 * math.sin(c), y - r * 0.4 * math.cos(c))]  # fmt: skip
        out.append(f'<polygon points="{" ".join(f"{f(px)},{f(py)}" for px, py in pts)}" fill="{colours[k]}"/>')
    return "".join(out)


def mimosa(x: float, y: float, s: float, rnd: random.Random) -> str:
    leaves = "".join(
        f'<ellipse cx="{f(x + dx * s)}" cy="{f(y + dy * s)}" rx="{f(36 * s)}" ry="{f(8 * s)}" fill="#4f8f3a" transform="rotate({a} {f(x + dx * s)} {f(y + dy * s)})"/>'
        for dx, dy, a in ((-30, 40, -30), (34, 46, 24), (0, 70, 80))
    )
    pom = "".join(
        f'<circle cx="{f(x + rnd.uniform(-60, 60) * s)}" cy="{f(y + rnd.uniform(-50, 40) * s)}" r="{f(rnd.uniform(5, 9) * s)}" '
        f'fill="{rnd.choice(["#ffd60a", "#ffc300", "#ffe066"])}"/>'
        for _ in range(60)
    )
    return leaves + pom


def z(w: int, h: int) -> float:
    """The motifs' unit: the banner's height, or less on a sharing picture (its upper right, clear of the title)."""
    return h if w / h > 4 else h * 0.6


def g(w: int, h: int, frac: float) -> float:
    """A motif's foot: near the banner's bottom; higher on a sharing picture, above its title."""
    return h * frac if w / h > 4 else h * (frac - 0.26)


At = Callable[[float, float], float]
Scene = tuple[tuple[str, str], str]


def _passover(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    return ("#14213d", "#3a1c4a"), (stars(rnd, w, h, 60) + matzah(at(0.6, 1.9), h * 0.62, z(w, h) / 330, -8)
                                    + matzah(at(0.7, 1.3), h * 0.68, z(w, h) / 300, 6) + goblet(at(0.86, 0.5), g(w, h, 0.95), z(w, h) / 220))  # fmt: skip


def _shavuot(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    sheaf = "".join(wheat(at(0.74, 1.0) + (k - 3) * z(w, h) * 0.07, g(w, h, 1.02), z(w, h) / 250, (k - 3) * 7) for k in range(7))
    return ("#1b4332", "#a3742b"), meadow(rnd, w, h, 40, ["#ffffff", "#ffd166", "#ff8fab"], h * 0.75) + sheaf


def _rosh_hashanah(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    return ("#3d0c11", "#7a1f2b"), (stars(rnd, w, h, 50, "#ffd8a8") + honey(at(0.86, 0.5), g(w, h, 0.92), z(w, h) / 150)
                                    + apple(at(0.7, 1.3), h * 0.55, z(w, h) / 150) + pomegranate(at(0.56, 2.0), h * 0.6, z(w, h) / 140))  # fmt: skip


def _sukkot(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    return ("#0b1d3a", "#1d4d4f"), stars(rnd, w, h, 80) + sukkah(at(0.76, 0.9), g(w, h, 0.98), z(w, h) / 260)


def _simchat_torah(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    flags = "".join(pennant(at(0.56, 2.3) + k * z(w, h) * 0.34, g(w, h, 1.0), z(w, h) / 260, c, (k - 1) * 10) for k, c in enumerate(["#ffffff", "#ffd166", "#5ce1ff"]))
    return ("#0a1a4f", "#1f5fbf"), confetti(rnd, w, h, 70) + flags + scroll(at(0.84, 0.5), h * 0.55, z(w, h) / 230)


def _tu_bishvat(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    trees = blossom_tree(at(0.8, 0.6), g(w, h, 1.02), z(w, h) / 250, rnd) + blossom_tree(at(0.62, 1.7), g(w, h, 1.02), z(w, h) / 330, rnd)
    return ("#2d6a4f", "#95d5b2"), stars(rnd, w, h, 20, "#ffffff") + trees


def _lag_baomer(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    x = at(0.8, 0.7)
    return ("#0b0a1f", "#3a1608"), (stars(rnd, w, h, 90) + logs(x, g(w, h, 0.94), z(w, h) / 220) + flame(x, g(w, h, 0.9), z(w, h) / 160)
                                    + sparks(rnd, x, h * 0.55, h * 0.3, 40))  # fmt: skip


def _tu_bav(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    moon = f'<circle cx="{f(at(0.86, 0.4))}" cy="{f(h * 0.3)}" r="{f(h * 0.14)}" fill="#fff3c4"/>'
    return ("#2b0f3a", "#8a2b5e"), (stars(rnd, w, h, 60) + moon + hearts(rnd, w, h, 26, ["#ff8fab", "#ffffff", "#ffc8dd"])
                                    + heart(at(0.68, 1.4), h * 0.62, z(w, h) / 140, "#ff4d8d"))  # fmt: skip


def _independence_day(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    sky = fireworks(rnd, w, h, 6)
    for c in ("#ff2e93", "#b6ff3b", "#c77dff", "#ffd166"):
        sky = sky.replace(c, "#ffffff")
    return ("#06153d", "#0f3d91"), sky + bunting(w, 6, h * 0.1, ["#ffffff", "#2f6fdf"], 44, h * 0.09)


def _jerusalem_day(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    sun = f'<circle cx="{f(at(0.8, 0.8))}" cy="{f(h * 0.42)}" r="{f(h * 0.2)}" fill="#fff3c4" opacity=".85"/>'
    return ("#f9c46b", "#c8553d"), sun + city_wall(at(0.42, 3.4), w + 10, h, z(w, h) / 250)


def _sigd(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    umbrellas = "".join(umbrella(at(0.5, 2.6) + k * z(w, h) * (0.5 if w / h > 4 else 0.34), h * (0.36 + 0.1 * (k % 2)), z(w, h) / 320, c)
                        for k, c in enumerate(["#e63946", "#f4d35e", "#2e9e4f", "#3a86ff", "#ff8fab"]))  # fmt: skip
    return ("#7fb7e8", "#f6d6a8"), hills(w, h, h * 0.86, "#8fae6a", rnd, 6) + hills(w, h, h * 0.96, "#5e7f45", rnd, 9) + umbrellas


def _mimouna(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    return ("#1d3557", "#2a9d8f"), (meadow(rnd, w, h, 30, ["#ff8fab", "#ffd166", "#ffffff"], 0)
                                    + pancakes(at(0.8, 0.7), g(w, h, 0.82), z(w, h) / 220) + flower(at(0.6, 1.9), h * 0.5, z(w, h) / 70, "#ff8fab"))  # fmt: skip


def _family_day(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    balloons = "".join(balloon(at(0.5, 2.6) + k * z(w, h) * (0.42 if w / h > 4 else 0.34), h * (0.36 + 0.12 * (k % 2)), z(w, h) / 280, c)
                       for k, c in enumerate(["#ff4d6d", "#ffd166", "#06d6a0", "#118ab2", "#c77dff"]))  # fmt: skip
    return ("#48cae4", "#ffafcc"), hearts(rnd, w, h, 14, ["#ff4d6d", "#ffffff"]) + balloons


def _womens_day(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    return ("#3c096c", "#9d4edd"), mimosa(at(0.8, 0.7), h * 0.45, z(w, h) / 230, rnd) + mimosa(at(0.62, 1.7), h * 0.55, z(w, h) / 320, rnd)


def _valentines(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    return ("#590d22", "#c9184a"), (hearts(rnd, w, h, 40, ["#ff8fab", "#ffffff", "#ffb3c1"]) + heart(at(0.82, 0.7), h * 0.52, z(w, h) / 130, "#ff4d6d")
                                    + heart(at(0.66, 1.5), h * 0.6, z(w, h) / 200, "#ffccd5"))  # fmt: skip


def _halloween(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    moon = f'<circle cx="{f(at(0.88, 0.3))}" cy="{f(h * 0.3)}" r="{f(h * 0.16)}" fill="#ffe8a3"/>'
    return ("#120a1f", "#3c1e5c"), (stars(rnd, w, h, 60) + moon + pumpkin(at(0.74, 1.0), g(w, h, 0.98), z(w, h) / 200)
                                    + pumpkin(at(0.6, 1.8), g(w, h, 0.98), z(w, h) / 290) + bat(at(0.66, 1.9), h * 0.25, z(w, h) / 200)
                                    + bat(at(0.8, 0.9), h * 0.15, z(w, h) / 260))  # fmt: skip


def _easter(rnd: random.Random, w: int, h: int, at: At, orthodox: bool = False) -> Scene:
    colours = ["#c1121f", "#e63946", "#9d0208"] if orthodox else ["#ffafcc", "#a2d2ff", "#ffd166", "#b9fbc0", "#cdb4db"]
    art = stars(rnd, w, h, 70) if orthodox else meadow(rnd, w, h, 34, ["#ffffff", "#ffd166", "#ffafcc"], h * 0.72)
    art += "".join(egg(at(0.5, 2.4) + k * z(w, h) * 0.32, h * (0.62 + 0.08 * (k % 2)), z(w, h) / 230, colours[k % len(colours)],
                       "#ffd166" if orthodox else "#ffffff", (k - 2) * 8) for k in range(4 if orthodox else 5))  # fmt: skip
    if orthodox:  # the Holy Fire's candles
        art += candle(at(0.88, 0.35), g(w, h, 0.98), z(w, h) / 190) + candle(at(0.93, 0.05), g(w, h, 0.98), z(w, h) / 250)
    return (("#1f2a5a", "#6b2d5c") if orthodox else ("#8ecae6", "#ffd6e0")), art


def _orthodox_easter(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    return _easter(rnd, w, h, at, orthodox=True)


def _crescent_sky(rnd: random.Random, w: int, h: int, at: At) -> str:
    pattern = "".join(star8(rnd.uniform(0, w), rnd.uniform(0, h), rnd.uniform(6, 14) * z(w, h) / 240, "#ffe08a", 0.22) for _ in range(28))
    return stars(rnd, w, h, 60, "#fff3c4") + pattern + crescent(at(0.84, 0.45), h * 0.38, z(w, h) * 0.22)


def _eid_al_fitr(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    return ("#0b3d2e", "#1b6b52"), _crescent_sky(rnd, w, h, at) + sweets(at(0.64, 1.5), g(w, h, 0.9), z(w, h) / 200)


def _eid_al_adha(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    x, y, r = at(0.64, 1.5), h * 0.5, z(w, h) * 0.3
    rosette = star8(x, y, r, "#ffd166") + star8(x, y, r * 0.6, "#3d2c6b") + star8(x, y, r * 0.3, "#ffd166")
    return ("#1b1f4a", "#3d2c6b"), _crescent_sky(rnd, w, h, at) + rosette


def _mawlid(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    lanterns = "".join(lantern(at(0.72, 1.3) - k * z(w, h) * 0.42, h * (0.08 + 0.14 * (k % 2)), h / (380 + 60 * k)) for k in range(3))
    return ("#0b2e2a", "#14594f"), _crescent_sky(rnd, w, h, at) + lanterns


def _nabi_shuayb(rnd: random.Random, w: int, h: int, at: At) -> Scene:
    return ("#0b2545", "#3e7cb1"), (hills(w, h, h * 0.94, "#3c6e47", rnd, 7) + druze_star(at(0.82, 0.6), h * 0.47, h * 0.3)
                                    + bunting(w, 6, h * 0.1, ["#2e9e4f", "#e63946", "#f4d35e", "#3a86ff", "#ffffff"], 36, h * 0.08))  # fmt: skip


OTHER_SCENES: dict[str, Callable[[random.Random, int, int, At], Scene]] = {
    "passover": _passover, "shavuot": _shavuot, "rosh_hashanah": _rosh_hashanah, "sukkot": _sukkot,
    "simchat_torah": _simchat_torah, "tu_bishvat": _tu_bishvat, "lag_baomer": _lag_baomer, "tu_bav": _tu_bav,
    "independence_day": _independence_day, "jerusalem_day": _jerusalem_day, "sigd": _sigd, "mimouna": _mimouna,
    "family_day": _family_day, "womens_day": _womens_day, "valentines": _valentines, "halloween": _halloween,
    "easter": _easter, "orthodox_easter": _orthodox_easter, "eid_al_fitr": _eid_al_fitr, "eid_al_adha": _eid_al_adha,
    "mawlid": _mawlid, "nabi_shuayb": _nabi_shuayb,
}  # fmt: skip


def scene(key: str, w: int, h: int) -> str:
    rnd = random.Random(key)
    # The drawing's place: its share of the width on a sharing picture, near the right end on a wide row banner
    # (a phone shows only that end, mirrored in Hebrew to the side away from the title).
    wide = w / h > 4

    def at(share: float, from_end: float) -> float:
        return w - h * (from_end + 1.1) if wide else w * share  # 1.1: clear of the row's arrows

    if key == "christmas":
        bg = ("#0b1638", "#26124a")
        art = (
            stars(rnd, w, h, 70)
            + snow(rnd, w, h, 26)
            + bulbs(w, 26, 6, ["#ff3b6b", "#ffd166", "#5ce1ff", "#b6ff3b", "#ff9f1c"])
        )
        art += tree(at(0.86, 0.55), h * 0.96, h * 0.82) + tree(at(0.7, 1.25), h * 1.0, h * 0.5)
    elif key == "hanukkah":
        bg = ("#08163f", "#143a8c")
        art = stars(rnd, w, h, 90, "#cfe3ff") + menorah(
            at(0.82, 0.8) if wide else min(w * 0.82, w - 175 * h / 330), h * 0.9, h / 330
        )
    elif key == "new_year":
        bg = ("#070512", "#1d0b3a")
        art = stars(rnd, w, h, 60) + fireworks(rnd, w, h, 7) + confetti(rnd, w, h, 40)
    elif key == "purim":
        bg = ("#2a0b46", "#7a1450")
        art = (
            confetti(rnd, w, h, 90)
            + mask(at(0.8, 0.8), h * 0.5, h / 300, "#ffd166", -12)
            + mask(at(0.62, 1.7), h * 0.62, h / 420, "#19e3ff", 14)
        )
    elif key == "ramadan":
        bg = ("#06142b", "#0f3a4a")
        mx = at(0.84, 0.6)
        moon = (f'<circle cx="{mx}" cy="{h * 0.4}" r="{h * 0.26}" fill="#ffe08a"/>'
                f'<circle cx="{mx + h * 0.1}" cy="{h * 0.34}" r="{h * 0.24}" fill="url(#bg)"/>')  # fmt: skip
        art = (
            stars(rnd, w, h, 90, "#fff3c4")
            + moon
            + lantern(at(0.66, 1.2), h * 0.12, h / 360)
            + lantern(at(0.56, 1.7), h * 0.3, h / 480)
        )
    elif key in OTHER_SCENES:
        bg, art = OTHER_SCENES[key](rnd, w, h, at)
    else:
        raise SystemExit(f"no art for {key}")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
            f'<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{bg[0]}"/><stop offset="1" stop-color="{bg[1]}"/></linearGradient>'
            f'<linearGradient id="pine" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2fbf71"/><stop offset="1" stop-color="#0f6b3e"/></linearGradient>'
            f'<filter id="blur"><feGaussianBlur stdDeviation="9"/></filter></defs>'
            f'<rect width="{w}" height="{h}" fill="url(#bg)"/>{art}</svg>')  # fmt: skip


TITLES = {"christmas": "חג המולד · Christmas", "hanukkah": "חנוכה · Hanukkah", "new_year": "סילבסטר · New Year's Eve",
          "purim": "פורים · Purim", "ramadan": "רמדאן · Ramadan",
          "passover": "פסח · Passover", "shavuot": "שבועות · Shavuot", "rosh_hashanah": "ראש השנה · Rosh Hashanah",
          "sukkot": "סוכות · Sukkot", "simchat_torah": "שמחת תורה · Simchat Torah", "tu_bishvat": "ט״ו בשבט · Tu BiShvat",
          "lag_baomer": "ל״ג בעומר · Lag BaOmer", "tu_bav": "ט״ו באב · Tu BeAv",
          "independence_day": "יום העצמאות · Independence Day", "jerusalem_day": "יום ירושלים · Jerusalem Day",
          "sigd": "סיגד · Sigd", "mimouna": "מימונה · Mimouna", "family_day": "יום המשפחה · Family Day",
          "womens_day": "יום האישה · Women's Day", "valentines": "ולנטיין · Valentine's Day", "halloween": "הלואין · Halloween",
          "easter": "חג הפסחא · Easter", "orthodox_easter": "פסחא אורתודוקסי · Orthodox Easter",
          "eid_al_fitr": "עיד אל-פיטר · Eid al-Fitr", "eid_al_adha": "עיד אל-אדחא · Eid al-Adha",
          "mawlid": "מולד הנביא · Mawlid", "nabi_shuayb": "נבי שועייב · Nabi Shu'ayb"}  # fmt: skip


def og(key: str) -> str:
    font = (fonts / "rubik/files/rubik-hebrew-900-normal.woff2").as_uri()
    latin = (fonts / "rubik/files/rubik-latin-900-normal.woff2").as_uri()
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
@font-face{{font-family:R;src:url({font});font-weight:900}} @font-face{{font-family:R;src:url({latin});font-weight:900}}
*{{margin:0}} body{{width:1200px;height:630px;overflow:hidden;position:relative;font-family:R,sans-serif}}
.t{{position:absolute;left:64px;bottom:70px;color:#fff;font-size:{72 if len(TITLES[key]) <= 26 else 54}px;font-weight:900;direction:rtl;white-space:nowrap;
text-shadow:0 4px 30px rgb(0 0 0/.6)}} .b{{position:absolute;left:66px;bottom:36px;color:#ff2e93;font:900 30px R}}
</style></head><body>{scene(key, 1200, 630)}<div class=t>{TITLES[key]}</div><div class=b>SPOTX</div></body></html>"""


def webp(png: bytes, path: Path, quality: int) -> None:
    Image.open(io.BytesIO(png)).convert("RGB").save(path, "WEBP", quality=quality, method=6)
    print(path.relative_to(web), path.stat().st_size // 1024, "KB")


out.mkdir(parents=True, exist_ok=True)
with sync_playwright() as p:
    browser = p.chromium.launch()
    for key in sys.argv[2:] or TITLES:  # only the holidays named (python scripts/holiday_art.py web sigd), else all
        page = browser.new_page(viewport={"width": 2400, "height": 240})
        page.set_content(f"<body style='margin:0'>{scene(key, 2400, 240)}</body>")
        webp(page.screenshot(), out / f"{key}.webp", 78)
        page.close()
        page = browser.new_page(viewport={"width": 1200, "height": 630})
        tmp = web / f"node_modules/.holiday-og-{key}.html"
        tmp.write_text(og(key), encoding="utf-8")
        page.goto(tmp.as_uri(), wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        webp(page.screenshot(), out / f"{key}-og.webp", 82)
        tmp.unlink()
        page.close()
    browser.close()
