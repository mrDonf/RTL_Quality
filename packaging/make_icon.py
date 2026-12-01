"""Draw the rtlq application icon (rtlq/gui/static/rtlq.ico + .png) without any image library.

A rounded square with a blue-to-violet gradient and a white "critical path": three nodes joined
by a polyline.  Each size is rendered with 4x4 supersampling and stored as a PNG inside the ICO.
"""

from __future__ import annotations

import math
import struct
import sys
import zlib
from pathlib import Path

SIZES = (16, 24, 32, 48, 64, 128, 256)
TOP, BOTTOM = (37, 99, 235), (124, 58, 237)          # gradient colours (logo of the GUI)
PATH = [(0.20, 0.70), (0.42, 0.42), (0.60, 0.58), (0.80, 0.28)]   # polyline, unit coordinates
NODES = [PATH[0], PATH[2], PATH[3]]


def _seg_dist(px, py, a, b):
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _pixel(u, v):
    """RGBA of the unit-square point (u, v)."""
    r = 0.2                                          # corner radius
    qx, qy = max(abs(u - 0.5) - (0.5 - r), 0.0), max(abs(v - 0.5) - (0.5 - r), 0.0)
    if math.hypot(qx, qy) > r:
        return (0, 0, 0, 0)
    col = tuple(int(TOP[i] + (BOTTOM[i] - TOP[i]) * (0.6 * v + 0.4 * u)) for i in range(3))
    line = min(_seg_dist(u, v, PATH[i], PATH[i + 1]) for i in range(len(PATH) - 1))
    node = min(math.hypot(u - x, v - y) for x, y in NODES)
    if line < 0.045 or node < 0.085:
        return (255, 255, 255, 255)
    return col + (255,)


def render(n: int, ss: int = 4) -> bytes:
    rows = []
    for y in range(n):
        row = bytearray([0])                          # PNG filter type 0
        for x in range(n):
            acc = [0, 0, 0, 0]
            for sy in range(ss):
                for sx in range(ss):
                    p = _pixel((x + (sx + 0.5) / ss) / n, (y + (sy + 0.5) / ss) / n)
                    a = p[3]
                    acc[0] += p[0] * a
                    acc[1] += p[1] * a
                    acc[2] += p[2] * a
                    acc[3] += a
            a = acc[3] / (ss * ss)
            row += bytes([int(acc[0] / acc[3]) if acc[3] else 0, int(acc[1] / acc[3]) if acc[3] else 0,
                          int(acc[2] / acc[3]) if acc[3] else 0, int(round(a))])
        rows.append(bytes(row))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) +
            chunk(b"IEND", b""))


def make_ico(path: Path) -> Path:
    pngs = [render(n) for n in SIZES]
    head = struct.pack("<HHH", 0, 1, len(pngs))
    off = 6 + 16 * len(pngs)
    entries, data = b"", b""
    for n, png in zip(SIZES, pngs):
        entries += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(png), off + len(data))
        data += png
    path.write_bytes(head + entries + data)
    (path.with_suffix(".png")).write_bytes(pngs[-1])
    return path


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "rtlq" / "gui" / "static" / "rtlq.ico"
    print("wrote", make_ico(out))
