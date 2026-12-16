#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11,<3.13"
# dependencies = ["fonttools==4.60.1", "uharfbuzz==0.51.4"]
# ///
"""Render cards/header-{dark,light}.svg, the banner that is the whole README.

A copy of the hero on rileyoest.com (Hero.astro, TextReveal.astro and
Noise.astro in roest1/portfolio): same fonts, tracking, colors, typing and TV
static. Run it by hand after changing anything here:

    uv run scripts/render_header.py

An SVG loaded through <img> cannot fetch a web font or run a script, so letters
are drawn as outlines and the static loops a few embedded noise tiles instead
of drawing a new field every frame.

The SVG has no viewBox on purpose: the README shows it at width="100%", and
without one the banner narrows on a phone instead of shrinking its text.

The edges fade to transparent, so the banner melts into whatever background
GitHub's theme puts behind it. Black fading into a white page looks like a
smudge, so light themes get their own file, and <picture> in the README picks.
"""

import base64
import io
import random
import struct
import urllib.request
import zlib

import uharfbuzz as hb
from fontTools.misc.transform import Transform
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

MONO_URL = (
    "https://raw.githubusercontent.com/JetBrains/JetBrainsMono/v2.304/"
    "fonts/ttf/JetBrainsMono-Regular.ttf"
)
DISPLAY_URL = (
    "https://raw.githubusercontent.com/google/fonts/"
    "463ce0ab22efecdd01ac957ae91e5dcac810fef2/"
    "ofl/averiaseriflibre/AveriaSerifLibre-Bold.ttf"
)

NAME = "Riley Oest"
MARK = "//"
TEXT = "SOFTWARE ENGINEER"
THEMES = {  # background, name
    "dark": ("#010203", "#ffffff"),  # the site's --color-bg, oklch(0.08 0.005 240)
    "light": ("#ffffff", "#1f2328"),  # GitHub's page and text colors
}
MARK_COLOR = "#ad56ff"  # --accent,      oklch(0.64 0.24 304)
TEXT_COLOR = "#9e51e8"  # --accent-soft, oklch(0.60 0.22 304)

# px
HEIGHT = 210
LEFT = 60
TEXT_BASELINE, TEXT_SIZE = 62, 14
NAME_BASELINE, NAME_SIZE = 142, 72
FADE_X, FADE_Y = 56, 44  # how far in from each edge the fade reaches
# On a phone, (max banner width, text scale, text left edge, FADE_X scale).
NARROW = [(500, 0.68, 26, 0.45), (300, 0.58, 24, 0.4)]

NAME_ADJUST = 1.162  # the site's font-size-adjust: ex-height 0.55
NAME_TRACKING = -0.025  # em, tracking-tight
TRACKING = 0.3  # em
MARK_GAP = 8 / 12  # em, the site's 8px margin at its 12px font size
CARET_W, CARET_H, CARET_DROP, CARET_GAP = 0.5, 0.95, 0.1, 0.12  # em

DELAY_MS = 260
CHAR_MS = 42
BLINK_MS = 500  # half of the caret's 1s blink

STATIC_MOVES = True  # False keeps one still frame of grain
STATIC_ALPHA = 15 / 255
STATIC_MS = 33  # the site redraws every other frame at 60Hz
STATIC_FRAMES = 8
TILE = 128  # px


class Font:
    def __init__(self, url):
        with urllib.request.urlopen(url) as resp:
            data = resp.read()
        self.tt = TTFont(io.BytesIO(data))
        self.hb = hb.Font(hb.Face(data))
        self.upem = self.tt["head"].unitsPerEm

    def outline(self, text, size, x, y, tracking=0.0):
        """Path data for kerned text with its baseline starting at (x, y)."""
        glyphs, order = self.tt.getGlyphSet(), self.tt.getGlyphOrder()
        scale = size / self.upem
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(self.hb, buf, {"kern": True, "liga": False, "calt": False})
        path = ""
        for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
            pen = SVGPathPen(glyphs, ntos=lambda n: f"{n:.2f}".rstrip("0").rstrip("."))
            glyphs[order[info.codepoint]].draw(
                TransformPen(pen, Transform(scale, 0, 0, -scale, x, y))
            )
            path += pen.getCommands()
            x += pos.x_advance * scale + tracking
        return path


def render_tagline(font):
    chars = MARK + TEXT
    n = len(chars)
    step = font.tt["hmtx"]["A"][0] / font.upem * TEXT_SIZE + TRACKING * TEXT_SIZE
    paths = []
    for i, char in enumerate(chars):
        if char == " ":
            continue
        in_mark = i < len(MARK)
        x = LEFT + i * step + (0 if in_mark else MARK_GAP * TEXT_SIZE)
        paths.append(
            f'<path class="letter" fill="{MARK_COLOR if in_mark else TEXT_COLOR}" '
            f'style="animation-delay:{DELAY_MS + (i + 1) * CHAR_MS}ms" '
            f'd="{font.outline(char, TEXT_SIZE, x, TEXT_BASELINE)}"/>'
        )
    caret_x = LEFT + (MARK_GAP + CARET_GAP) * TEXT_SIZE
    caret_y = TEXT_BASELINE + (CARET_DROP - CARET_H) * TEXT_SIZE
    paths.append(
        f'<rect class="caret" fill="{TEXT_COLOR}" x="{caret_x:.2f}" y="{caret_y:.2f}" '
        f'width="{CARET_W * TEXT_SIZE:g}" height="{CARET_H * TEXT_SIZE:g}"/>'
    )

    typing = n * CHAR_MS
    total = DELAY_MS + typing
    css = f"""
  .letter {{ animation: type 1ms step-end backwards; }}
  .caret {{ opacity: 0; animation: move {typing}ms steps({n}) {DELAY_MS}ms both, blink {total}ms step-end; }}
  @keyframes type  {{ from {{ opacity: 0; }} to {{ opacity: 1; }} }}
  @keyframes move  {{ to {{ transform: translateX({n * step:.2f}px); }} }}
  @keyframes blink {{ 0% {{ opacity: 1; }} {BLINK_MS / total:.2%} {{ opacity: 0; }} {2 * BLINK_MS / total:.2%} {{ opacity: 1; }} 100% {{ opacity: 0; }} }}"""
    return "\n".join(paths), css


def noise_png(rng):
    """One TILE x TILE square of 16-level gray noise."""

    def chunk(kind, data):
        crc = zlib.crc32(kind + data)
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    rows = b"".join(b"\0" + rng.randbytes(TILE // 2) for _ in range(TILE))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", TILE, TILE, 4, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )


def render_static():
    rng = random.Random(7)  # seeded, so a rerun gives the same file
    frames = STATIC_FRAMES if STATIC_MOVES else 1
    patterns, fields = [], []
    for k in range(frames):
        data = base64.b64encode(noise_png(rng)).decode()
        patterns.append(
            f'<pattern id="n{k}" width="{TILE}" height="{TILE}" patternUnits="userSpaceOnUse">'
            f'<image width="{TILE}" height="{TILE}" style="image-rendering:pixelated" '
            f'href="data:image/png;base64,{data}"/></pattern>'
        )
        fields.append(
            f'<rect class="noise" width="100%" height="100%" fill="url(#n{k})" '
            f'style="animation-delay:{(k - frames) * STATIC_MS}ms"/>'
        )
    body = (
        f"<defs>\n{chr(10).join(patterns)}\n</defs>\n"
        f'<g opacity="{STATIC_ALPHA:.4f}">\n{chr(10).join(fields)}\n</g>'
    )
    if not STATIC_MOVES:
        return body, ""
    return body, f"""
  .noise {{ opacity: 0; animation: flicker {frames * STATIC_MS}ms step-end infinite; }}
  .noise:first-child {{ opacity: 1; }}
  @keyframes flicker {{ 0% {{ opacity: 1; }} {100 / frames:g}% {{ opacity: 0; }} 100% {{ opacity: 0; }} }}"""


def render_fade():
    """A mask that is white inside and eases to black at all four edges."""
    # Smoothstep, because a straight ramp shows a visible line where it ends.
    steps = [i / 8 for i in range(9)]
    stops = "".join(
        f'<stop offset="{t:g}" stop-opacity="{1 - t * t * (3 - 2 * t):.3f}"/>' for t in steps
    )
    edge = f'<rect class="side" width="{FADE_X}" height="100%" fill="url(#fx)"/>'
    return f"""<defs>
<linearGradient id="fx">{stops}</linearGradient>
<linearGradient id="fy" x2="0" y2="1">{stops}</linearGradient>
<mask id="fade" maskUnits="userSpaceOnUse" x="0" y="0" width="100%" height="100%">
<rect width="100%" height="100%" fill="#fff"/>
{edge}
<svg x="100%" overflow="visible"><g transform="scale(-1 1)">{edge}</g></svg>
<rect width="100%" height="{FADE_Y}" fill="url(#fy)"/>
<g transform="translate(0 {HEIGHT}) scale(1 -1)"><rect width="100%" height="{FADE_Y}" fill="url(#fy)"/></g>
</mask>
</defs>"""


def narrow_css():
    rules = []
    for width, scale, left, fade in NARROW:
        dx, dy = left - LEFT * scale, HEIGHT / 2 * (1 - scale)
        rules.append(
            f"  @media (max-width: {width}px) {{ "
            f".text {{ transform: translate({dx:.1f}px, {dy:.1f}px) scale({scale}); }} "
            f".side {{ transform: scaleX({fade}); }} }}"
        )
    return chr(10).join(rules)


def main():
    static, static_css = render_static()
    tagline, tagline_css = render_tagline(Font(MONO_URL))
    # The R has a little built-in space on its left; 2px lines it up with the //.
    name = Font(DISPLAY_URL).outline(
        NAME, NAME_SIZE * NAME_ADJUST, LEFT - 2, NAME_BASELINE, NAME_TRACKING * NAME_SIZE
    )
    for theme, (background, name_color) in THEMES.items():
        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="{HEIGHT}" role="img" aria-label="Riley Oest, Software Engineer">
<style>
  /* Generated by scripts/render_header.py. Letters are visible and the caret
     hidden by default, so a viewer that ignores CSS animation shows the
     finished line. */{static_css}{tagline_css}
{narrow_css()}
  @media (prefers-reduced-motion: reduce) {{ .noise, .letter, .caret {{ animation: none; }} }}
</style>
{render_fade()}
<g mask="url(#fade)">
<rect width="100%" height="100%" fill="{background}"/>
{static}
</g>
<g class="text">
{tagline}
<path fill="{name_color}" d="{name}"/>
</g>
</svg>
"""
        with open(f"cards/header-{theme}.svg", "w") as f:
            f.write(svg)
        print(f"wrote cards/header-{theme}.svg ({len(svg)} bytes)")


if __name__ == "__main__":
    main()
