#!/usr/bin/env python3
"""Render the 27 November 2026 world-news poster.

Reads the six verified stories from news.json and draws a one-page
newspaper-style poster to output/entry.png (683x1024, standard library
only: no third-party packages, no network, no secrets).

Text is drawn from the glyph masks in font.json. Each glyph is a
grayscale mask (one byte per pixel, w x cell_height) stored as base64
zlib data, with a left side bearing (x) and an advance width (adv).
Glyphs are rescaled to the size each text role needs with an
area-averaged downscale, then alpha-blended onto the page.
"""

import base64
import json
import os
import struct
import zlib
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))

# Page geometry.
W, H = 683, 1024
MX = 30                      # side margin
CW = W - 2 * MX              # content width

# Palette.
BG = (253, 248, 241)         # warm paper
INK = (30, 28, 25)           # near-black text
GRAY = (118, 112, 102)       # secondary text
RULE = (198, 190, 180)       # hairlines
RED = (176, 32, 32)          # masthead rule
WHITE = (255, 255, 255)

# Outlets named in the footer line.
FOOTER_OUTLETS = ["Reuters", "AP", "CNN", "WSJ", "Dawn", "CNA", "1News"]
SUBTITLE = "Six stories that defined the day"


class Font:
    """Glyph masks from font.json, with an area-averaged rescale cache."""

    def __init__(self, path):
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        self.cell = data["cell_height"]     # glyph bitmap height, source units
        self.ascent = data["ascent"]       # rows above the baseline
        self.faces = data
        self._raw = {}                     # (face, ch) -> (w, x, adv, bytes)
        self._scaled = {}                  # (face, ch, scale) -> (ow, oh, bytes)

    def glyph(self, face, ch):
        key = (face, ch)
        got = self._raw.get(key)
        if got is not None:
            return got
        g = self.faces[face].get(ch)
        if g is None:
            g = self.faces[face][" "]
        raw = zlib.decompress(base64.b64decode(g["data"])) if g["data"] else b""
        got = (g["w"], g["x"], g["adv"], raw)
        self._raw[key] = got
        return got

    def scaled(self, face, ch, scale):
        """Return (ow, oh, mask) for a glyph rescaled to `scale`.

        Each output pixel holds the average source value over the source
        rectangle it covers, so strokes keep their weight when scaled
        down instead of dropping out.
        """
        key = (face, ch, round(scale, 4))
        got = self._scaled.get(key)
        if got is not None:
            return got
        w, _x, _adv, raw = self.glyph(face, ch)
        ow = max(1, int(round(w * scale)))
        oh = max(1, int(round(self.cell * scale)))
        acc = [0.0] * (ow * oh)
        if raw:
            s = scale
            s2 = s * s
            inv = 1.0 / s
            for sy in range(self.cell):
                row = raw[sy * w:(sy + 1) * w]
                y0f = sy * s
                oy0 = int(y0f)
                oy1 = int(y0f + s)
                for sx in range(w):
                    v = row[sx]
                    if not v:
                        continue
                    x0f = sx * s
                    ox0 = int(x0f)
                    ox1 = int(x0f + s)
                    for oy in range(oy0, min(oy1, oh - 1) + 1):
                        yo0 = oy * inv
                        ovy = min(sy + 1, yo0 + inv) - max(sy, yo0)
                        if ovy <= 0:
                            continue
                        base = oy * ow
                        for ox in range(ox0, min(ox1, ow - 1) + 1):
                            xo0 = ox * inv
                            ovx = min(sx + 1, xo0 + inv) - max(sx, xo0)
                            if ovx <= 0:
                                continue
                            acc[base + ox] += v * ovx * ovy * s2
        out = bytes(255 if a >= 255 else int(a + 0.5) for a in acc)
        got = (ow, oh, out)
        self._scaled[key] = got
        return got

    def text_width(self, face, scale, text):
        total = 0.0
        for ch in text:
            total += self.glyph(face, ch)[2] * scale
        return total


def wrap(font, face, scale, text, max_w):
    """Greedy word wrap; returns a list of lines that fit max_w."""
    lines = []
    cur = ""
    for word in text.split(" "):
        trial = word if not cur else cur + " " + word
        if not cur or font.text_width(face, scale, trial) <= max_w:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


class Page:
    """An RGB canvas with rectangle, glyph-blit and text drawing."""

    def __init__(self):
        self.buf = bytearray(bytes(BG) * (W * H))

    def rect(self, x, y, w, h, color):
        x0 = max(0, int(x))
        y0 = max(0, int(y))
        x1 = min(W, int(x + w))
        y1 = min(H, int(y + h))
        if x1 <= x0 or y1 <= y0:
            return
        row = bytes(color) * (x1 - x0)
        for yy in range(y0, y1):
            off = (yy * W + x0) * 3
            self.buf[off:off + len(row)] = row

    def blit(self, x, y, ow, oh, mask, color):
        for my in range(oh):
            py = y + my
            if py < 0 or py >= H:
                continue
            row = my * ow
            for mx in range(ow):
                a = mask[row + mx]
                if not a:
                    continue
                px = x + mx
                if px < 0 or px >= W:
                    continue
                off = (py * W + px) * 3
                if a >= 255:
                    self.buf[off] = color[0]
                    self.buf[off + 1] = color[1]
                    self.buf[off + 2] = color[2]
                else:
                    inv = 255 - a
                    self.buf[off] = (color[0] * a + self.buf[off] * inv) // 255
                    self.buf[off + 1] = (color[1] * a + self.buf[off + 1] * inv) // 255
                    self.buf[off + 2] = (color[2] * a + self.buf[off + 2] * inv) // 255

    def text(self, font, face, scale, x, baseline, text, color):
        pen = float(x)
        top = int(round(baseline - font.ascent * scale))
        for ch in text:
            _w, xoff, adv, _raw = font.glyph(face, ch)
            ow, oh, mask = font.scaled(face, ch, scale)
            self.blit(int(round(pen + xoff * scale)), top, ow, oh, mask, color)
            pen += adv * scale


def plan(font, stories, date_line, footer_lines, f):
    """Lay out the whole page at fit factor f.

    Returns (ops, total_height). Ops are draw instructions the caller
    executes on a Page; keeping layout separate from drawing lets the
    fit loop measure before it commits to rendering.
    """
    ops = []
    y = 22.0
    ops.append(("rect", MX, y, CW, 3, RED))
    y += 3.0 + 13.0

    ms = 0.72 * f
    ops.append(("ctext", "bold", ms, W / 2.0, y + 75 * ms, "WORLD NEWS", INK))
    y += 94 * ms + 10.0

    ds = 0.26 * f
    ops.append(("ctext", "regular", ds, W / 2.0, y + 75 * ds, date_line, INK))
    y += 94 * ds + 8.0

    ss = 0.22 * f
    ops.append(("ctext", "regular", ss, W / 2.0, y + 75 * ss, SUBTITLE, GRAY))
    y += 94 * ss + 10.0

    ops.append(("rect", MX, y, CW, 1, RULE))
    y += 1.0 + 14.0

    for st in stories:
        tag = st["tag"]
        ts = 0.20 * f
        chip_w = font.text_width("bold", ts, tag) + 16.0
        ops.append(("rect", MX, y, chip_w, 21.0 * f, tuple(st["color"])))
        ops.append(("text", "bold", ts, MX + 8.0, y + 15.0 * f, tag, WHITE))
        y += 21.0 * f + 8.0

        hs = 0.235 * f
        for ln in wrap(font, "bold", hs, st["headline"], CW):
            ops.append(("text", "bold", hs, MX, y + 75 * hs, ln, INK))
            y += 27.0 * f
        y += 5.0

        bs = 0.185 * f
        for ln in wrap(font, "regular", bs, st["summary"], CW):
            ops.append(("text", "regular", bs, MX, y + 75 * bs, ln, INK))
            y += 21.0 * f
        y += 4.0

        rs = 0.18 * f
        for ln in wrap(font, "regular", rs, "Sources: " + st["sources"], CW):
            ops.append(("text", "regular", rs, MX, y + 75 * rs, ln, GRAY))
            y += 19.0 * f
        y += 10.0
        ops.append(("rect", MX, y, CW, 1, RULE))
        y += 1.0 + 10.0

    y += 4.0
    ops.append(("rect", MX, y, CW, 1, RULE))
    y += 1.0 + 6.0
    fs = 0.19 * f
    for ln in footer_lines:
        ops.append(("ctext", "regular", fs, W / 2.0, y + 75 * fs, ln, GRAY))
        y += 20.0 * f
    return ops, y


def png_bytes(w, h, buf):
    """Encode an RGB buffer as a deterministic PNG (filter 0, zlib 9)."""
    raw = bytearray()
    stride = w * 3
    for yy in range(h):
        raw.append(0)
        raw += buf[yy * stride:(yy + 1) * stride]

    def chunk(tag, data):
        out = struct.pack(">I", len(data)) + tag + data
        return out + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )


def main():
    with open(os.path.join(HERE, "news.json"), "r", encoding="utf-8") as fh:
        data = json.load(fh)
    day = date.fromisoformat(data["date"])
    date_line = day.strftime("%A, %d %B %Y")
    footer_date = day.strftime("%d %B %Y")
    # Two deliberate footer lines: the outlets on one line, the date on
    # its own line, so the date is never split across a wrap.
    footer_lines = [
        "All stories verified against reporting from "
        + ", ".join(FOOTER_OUTLETS[:-1])
        + " and "
        + FOOTER_OUTLETS[-1],
        footer_date,
    ]
    stories = data["stories"]

    font = Font(os.path.join(HERE, "font.json"))

    f = 1.0
    ops, total = plan(font, stories, date_line, footer_lines, f)
    while total > 1016.0 and f > 0.50:
        f = round(f - 0.02, 4)
        ops, total = plan(font, stories, date_line, footer_lines, f)

    page = Page()
    for op in ops:
        kind = op[0]
        if kind == "rect":
            _k, x, y, w, h, color = op
            page.rect(x, y, w, h, color)
        elif kind == "text":
            _k, face, scale, x, baseline, text, color = op
            page.text(font, face, scale, x, baseline, text, color)
        elif kind == "ctext":
            _k, face, scale, cx, baseline, text, color = op
            wdt = font.text_width(face, scale, text)
            page.text(font, face, scale, cx - wdt / 2.0, baseline, text, color)

    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or os.path.join(HERE, "output")
    os.makedirs(out_dir, exist_ok=True)
    png = png_bytes(W, H, page.buf)
    out_path = os.path.join(out_dir, "entry.png")
    with open(out_path, "wb") as fh:
        fh.write(png)
    print("wrote %s (%d bytes, fit factor %.2f)" % (out_path, len(png), f))


if __name__ == "__main__":
    main()
