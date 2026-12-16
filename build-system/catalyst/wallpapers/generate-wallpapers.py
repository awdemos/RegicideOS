#!/usr/bin/env python3
"""RegicideOS brand wallpapers — Nine Inch Nails-inspired, abstract geometry only.

Black/red, 3840x2160, deterministic (fixed seeds), 2x supersampled.
Designs:
  regicideos-spiral  — "The Downward Spiral": tapering red logarithmic spiral,
                       faint counter-spiral for depth.
  regicideos-grid    — "Broken Grid": industrial cell grid fracturing in a
                       golden-section zone, sparse red cells.
  regicideos-rings   — "Pressed Rings": concentric bands, one ring shattered
                       into offset arcs, thin bright accent arc.
Usage: python3 generate-wallpapers.py [outdir]
"""
import math
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

W, H = 3840, 2160
SS = 2  # supersample factor
BG_IN = (18, 16, 17)     # near-black, slightly warm
BG_OUT = (7, 6, 6)
RED = (193, 18, 31)      # #C1121F
RED_HI = (229, 56, 59)   # #E5383B
RED_DEEP = (120, 12, 20)
GRID = (30, 27, 28)


def canvas():
    """Vignette background at supersampled size."""
    w, h = W * SS, H * SS
    img = Image.new("RGB", (w, h), BG_OUT)
    d = ImageDraw.Draw(img)
    # radial vignette via concentric ellipses
    cx, cy = w / 2, h / 2
    rmax = math.hypot(cx, cy)
    steps = 160
    for i in range(steps, 0, -1):
        t = i / steps
        r = rmax * t
        c = tuple(int(BG_OUT[k] + (BG_IN[k] - BG_OUT[k]) * (1 - t) ** 1.6) for k in range(3))
        d.ellipse([cx - r * 1.35, cy - r, cx + r * 1.35, cy + r], fill=c)
    return img


def grain(img, amount=6):
    noise = Image.effect_noise(img.size, amount).convert("L")
    return Image.blend(img, Image.merge("RGB", (noise, noise, noise)), 0.035)


def finish(img, path):
    img = img.resize((W, H), Image.Resampling.LANCZOS)
    img = grain(img)
    img.save(path, optimize=True)
    print(f"wrote {path} ({path.stat().st_size // 1024} KiB)")


def spiral(outdir):
    img = canvas()
    d = ImageDraw.Draw(img)
    cx, cy = W * SS * 0.52, H * SS * 0.46
    # logarithmic spiral: r = a * e^(b*theta), ~5.5 turns, bold and frame-filling
    turns = 5.5
    b = math.log(14.0) / (turns * 2 * math.pi)  # r grows to ~14x over the sweep
    a = 200.0 * SS  # start radius; outer arm runs past the frame edges
    pts = []
    theta = 0.0
    while theta < turns * 2 * math.pi:
        r = a * math.exp(b * theta)
        if r > W * SS * 0.72:
            break
        pts.append((cx + r * math.cos(theta), cy + r * math.sin(theta)))
        theta += 0.01
    # draw in short segments with tapering width + fading color
    n = len(pts)
    for i in range(1, n):
        t = i / n
        width = max(2, int((26 - 16 * t) * SS))
        f = 1.0 - 0.55 * t
        col = (int(RED[0] * f + 20), int(RED[1] * f + 4), int(RED[2] * f + 6))
        d.line([pts[i - 1], pts[i]], fill=col, width=width)
    # faint counter-spiral (dark gray, thinner) for depth
    pts2 = []
    theta = 0.0
    while theta < turns * 2 * math.pi:
        r = a * 1.9 * math.exp(b * theta)
        if r > W * 0.66:
            break
        pts2.append((cx + r * math.cos(theta + math.pi), cy + r * math.sin(theta + math.pi)))
        theta += 0.012
    for i in range(1, len(pts2)):
        d.line([pts2[i - 1], pts2[i]], fill=GRID, width=max(1, 3 * SS))
    # bright head at the spiral's outer tip
    hx, hy = pts[-1]
    d.ellipse([hx - 9 * SS, hy - 9 * SS, hx + 9 * SS, hy + 9 * SS], fill=RED_HI)
    finish(img, outdir / "regicideos-spiral-3840x2160.png")


def grid(outdir):
    img = canvas()
    d = ImageDraw.Draw(img)
    rng = random.Random(1999)  # The Fragile / year motifs, fixed seed
    cw = ch = 96 * SS
    cols, rows = W * SS // cw + 1, H * SS // ch + 1
    # fracture zone: centered band so the composition balances left/right
    fx0, fy0 = int(cols * 0.28), int(rows * 0.20)
    fx1, fy1 = int(cols * 0.78), int(rows * 0.86)
    for r in range(rows):
        for c in range(cols):
            x0, y0 = c * cw, r * ch
            in_zone = fx0 <= c < fx1 and fy0 <= r < fy1
            dx = dy = 0
            if in_zone:
                dist = math.hypot((c - (fx0 + fx1) / 2) / (fx1 - fx0),
                                  (r - (fy0 + fy1) / 2) / (fy1 - fy0))
                if rng.random() < 0.55 * (1 - dist):
                    dx = rng.randint(-1, 1) * cw // 3
                    dy = rng.randint(-1, 1) * ch // 3
            x0 += dx
            y0 += dy
            if in_zone and rng.random() < 0.10:
                f = rng.uniform(0.45, 1.0)
                col = (int(RED[0] * f), int(RED[1] * f), int(RED[2] * f))
                d.rectangle([x0 + 3 * SS, y0 + 3 * SS, x0 + cw - 3 * SS, y0 + ch - 3 * SS],
                            fill=col, outline=None)
            else:
                d.rectangle([x0 + 2 * SS, y0 + 2 * SS, x0 + cw - 2 * SS, y0 + ch - 2 * SS],
                            outline=GRID, width=max(1, SS))
    # one bright cell as focal point
    d.rectangle([fx0 * cw + 6 * SS, fy0 * ch + 6 * SS, (fx0 + 1) * cw - 6 * SS, (fy0 + 1) * ch - 6 * SS],
                outline=RED_HI, width=3 * SS)
    finish(img, outdir / "regicideos-grid-3840x2160.png")


def rings(outdir):
    img = canvas()
    d = ImageDraw.Draw(img)
    cx, cy = W * SS * 0.44, H * SS * 0.52
    rng = random.Random(8917)  # Fixed Seeds... motif; deterministic
    r = 60 * SS
    rmax = int(math.hypot(W, H) * SS * 0.62)
    band = 46 * SS
    i = 0
    while r < rmax:
        f = max(0.12, 1.0 - (r / rmax) ** 1.3)
        if i % 2 == 0:
            col = (int(RED_DEEP[0] * f + 14), int(RED_DEEP[1] * f + 2), int(RED_DEEP[2] * f + 3))
            width = int(band * 0.42)
        else:
            col = GRID
            width = int(band * 0.16)
        if i == 6:
            # shattered ring: draw as offset arc segments with gaps
            ang = 0.0
            while ang < 2 * math.pi:
                span = rng.uniform(0.25, 0.9)
                off = rng.randint(-8, 8) * SS
                bbox = [cx - r + off, cy - r + off, cx + r + off, cy + r + off]
                d.arc(bbox, math.degrees(ang), math.degrees(ang + span), fill=RED, width=width)
                ang += span + rng.uniform(0.12, 0.5)
        else:
            d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=col, width=width)
        r += band
        i += 1
    # thin bright accent arc
    d.arc([cx - rmax * 0.55, cy - rmax * 0.55, cx + rmax * 0.55, cy + rmax * 0.55],
          300, 345, fill=RED_HI, width=4 * SS)
    finish(img, outdir / "regicideos-rings-3840x2160.png")


def main():
    outdir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent
    outdir.mkdir(parents=True, exist_ok=True)
    spiral(outdir)
    grid(outdir)
    rings(outdir)


if __name__ == "__main__":
    main()