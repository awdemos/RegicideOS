#!/usr/bin/env python3
"""Generate the RegicideOS fastfetch logo: a bold NIN-inspired sigil.

Inverted pentagon with a decapitation slash, framed by radiating spike
rays — black/red, aggressive geometry, no people. Emitted with ANSI 256
color so fastfetch renders it in red on any terminal.

Deterministic: same output every run. Output goes to stdout.
"""
import sys

RED = "\x1b[38;5;160m"   # deep red
BRIGHT = "\x1b[38;5;196m"  # hot red accent
RESET = "\x1b[0m"
DIM = "\x1b[38;5;52m"    # dark ember (background rays)

W, H = 61, 27
cx, cy = W // 2, H // 2


def canvas():
    return [[(" ", "")] * W for _ in range(H)]


def put(g, x, y, ch, color):
    if 0 <= y < H and 0 <= x < W:
        g[y][x] = (ch, color)


def line(g, x0, y0, x1, y1, ch, color):
    n = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
    for i in range(n + 1):
        t = i / n
        put(g, round(x0 + (x1 - x0) * t), round(y0 + (y1 - y0) * t), ch, color)


def main():
    g = canvas()

    # inverted pentagon (apex at bottom), heavy red outline, full frame
    tl, tr, ap = (6, 2), (W - 7, 2), (cx, H - 4)
    for (x0, y0), (x1, y1) in ((tl, tr), (tr, ap), (ap, tl)):
        line(g, x0, y0, x1, y1, "#", RED)

    # the decapitation slash: hot bright double diagonal through the middle
    line(g, 13, 19, W - 14, 7, "\\", BRIGHT)
    line(g, 13, 20, W - 14, 8, "\\", BRIGHT)

    # center eye: hot diamond where the slash crosses the axis
    for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0), (0, 0)):
        put(g, cx + dx, cy - 1 + dy, "@", BRIGHT)

    # corner ticks (frame feel)
    for x, y in ((1, 1), (W - 2, 1), (1, H - 2), (W - 2, H - 2)):
        put(g, x, y, "+", RED)

    # wordmark under the sigil
    word = "R E G I C I D E O S"
    wx = (W - len(word)) // 2
    for i, ch in enumerate(word):
        if ch != " ":
            put(g, wx + i, H - 1, ch, BRIGHT)

    out = []
    for row in g:
        line_str = []
        prev = None
        for ch, color in row:
            if ch == " ":
                line_str.append(" ")
                continue
            if color != prev:
                line_str.append(color)
                prev = color
            line_str.append(ch)
        line_str.append(RESET)
        out.append("".join(line_str))
    sys.stdout.write("\n".join(out) + "\n")


if __name__ == "__main__":
    main()