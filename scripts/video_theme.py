"""Shared motion-graphics theme for ContextMesh product videos."""
from __future__ import annotations

import math

from PIL import Image, ImageDraw, ImageFont

W, H = 1280, 720
FPS = 12

INK = (219, 231, 244)
DIM = (138, 160, 184)
PANEL = (17, 24, 35)
LINE = (34, 48, 66)
ACCENT = (55, 210, 170)
BLUE = (90, 162, 255)
PURP = (199, 146, 234)
WARN = (255, 180, 84)
BAD = (255, 107, 122)
BG = (11, 15, 20)

FDIR = "/usr/share/fonts/truetype/dejavu/"
_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def F(weight: str, size: int) -> ImageFont.FreeTypeFont:
    key = (weight, size)
    if key not in _font_cache:
        name = {
            "b": "DejaVuSans-Bold.ttf",
            "m": "DejaVuSansMono.ttf",
            "mb": "DejaVuSansMono-Bold.ttf",
            "r": "DejaVuSans.ttf",
        }[weight]
        _font_cache[key] = ImageFont.truetype(FDIR + name, size)
    return _font_cache[key]


def ease(p: float) -> float:
    p = min(max(p, 0.0), 1.0)
    return 1 - (1 - p) ** 3


def pop(p: float) -> float:
    p = min(max(p, 0.0), 1.0)
    if p >= 1:
        return 1.0
    return 1 - math.cos(p * math.pi * 1.16) * (1 - p) ** 2


def base_frame() -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    for x in range(0, W, 64):
        d.line([(x, 0), (x, H)], fill=(14, 19, 26), width=1)
    for y in range(0, H, 64):
        d.line([(0, y), (W, y)], fill=(14, 19, 26), width=1)
    return img


def fade_in(img: Image.Image, p: float) -> Image.Image:
    if p >= 1:
        return img
    black = Image.new("RGB", img.size, BG)
    return Image.blend(black, img, ease(p))


def txt(d: ImageDraw.ImageDraw, xy, s, font, fill=INK, anchor="la"):
    d.text(xy, s, font=font, fill=fill, anchor=anchor)


def chip(d, box, label, font, border=LINE, fill=PANEL, tcolor=INK, width=2):
    d.rounded_rectangle(box, radius=10, fill=fill, outline=border, width=width)
    x0, y0, x1, y1 = box
    txt(d, ((x0 + x1) / 2, (y0 + y1) / 2 + 1), label, font, tcolor, anchor="mm")


MESH_OUT = [(0.19, 0.21), (0.81, 0.18), (0.50, 0.125), (0.156, 0.68), (0.84, 0.65)]
MESH_CENTER = (0.50, 0.50)


def draw_mesh(d, cx, cy, s, reveal: float, lit: bool = False):
    outer = [(cx + (mx - 0.5) * s, cy + (my - 0.5) * s * 0.86) for mx, my in MESH_OUT]
    c = (cx + (MESH_CENTER[0] - 0.5) * s, cy + (MESH_CENTER[1] - 0.5) * s * 0.86)
    for i, _ in enumerate(MESH_OUT):
        p = ease((reveal - i * 0.07) / 0.35)
        if p <= 0:
            continue
        r = 10 * s / 240 * pop(p)
        ox, oy = outer[i]
        d.ellipse([ox - r, oy - r, ox + r, oy + r], fill=(BLUE if i != 2 else LINE))
    for i, _ in enumerate(MESH_OUT):
        p = ease((reveal - 0.25 - i * 0.05) / 0.35)
        if p <= 0:
            continue
        ox, oy = outer[i]
        ex, ey = ox + (c[0] - ox) * p, oy + (c[1] - oy) * p
        d.line([ox, oy, ex, ey], fill=(58, 79, 107), width=max(2, int(s / 90)))
    if lit:
        d.line([outer[0], outer[1]], fill=LINE, width=2)
        d.line([outer[3], outer[4]], fill=LINE, width=2)
    p = ease((reveal - 0.55) / 0.4)
    if p > 0:
        rr = 26 * s / 240 * p
        glow = tuple(int(v * 0.35) for v in ACCENT)
        d.ellipse([c[0] - rr, c[1] - rr, c[0] + rr, c[1] + rr], fill=glow)
        r0 = 16 * s / 240 * pop(p)
        d.ellipse([c[0] - r0, c[1] - r0, c[0] + r0, c[1] + r0], fill=ACCENT)


def title_lockup(
    d: ImageDraw.ImageDraw,
    y_title: float,
    subtitle: str,
    *,
    api_badge: bool = False,
    title_size: int = 64,
) -> None:
    f_title = F("b", title_size)
    w_c = d.textlength("Context", font=f_title)
    w_m = d.textlength("Mesh", font=f_title)
    x0 = W / 2 - (w_c + w_m) / 2
    if api_badge:
        x0 -= 28
    d.text((x0, y_title), "Context", font=f_title, fill=INK, anchor="lm")
    d.text((x0 + w_c, y_title), "Mesh", font=f_title, fill=ACCENT, anchor="lm")
    if api_badge:
        bx0 = x0 + w_c + w_m + 14
        chip(d, [bx0, y_title - 22, bx0 + 52, y_title + 24], "API", F("b", 18),
             border=ACCENT, tcolor=ACCENT)
    d.text((W / 2, y_title + title_size * 0.55), subtitle, font=F("m", 20),
           fill=DIM, anchor="mm")