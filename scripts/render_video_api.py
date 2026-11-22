"""API-focused ContextMesh walkthrough (same motion theme, new storyline).

Run:  python -m scripts.render_video_api
Out:  brand/contextmesh_api_walkthrough.mp4
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from scripts.video_render import render_movie
from scripts.video_theme import (
    ACCENT,
    BAD,
    BLUE,
    DIM,
    F,
    H,
    INK,
    LINE,
    PANEL,
    PURP,
    WARN,
    W,
    base_frame,
    chip,
    draw_mesh,
    ease,
    fade_in,
    pop,
    txt,
)

OUT = Path(__file__).resolve().parents[1] / "brand" / "contextmesh_api_walkthrough.mp4"


def sc_intro(t: float) -> Image.Image:
    img = base_frame()
    d = ImageDraw.Draw(img)
    p = t / 6.0
    draw_mesh(d, W / 2, H * 0.38, 280, p * 1.6, lit=True)
    a = ease((t - 2.8) / 0.9)
    if a > 0:
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        f_title = F("b", 60)
        w_c = od.textlength("Context", font=f_title)
        w_m = od.textlength("Mesh", font=f_title)
        x0 = W / 2 - (w_c + w_m) / 2 - 28
        al = int(255 * a)
        od.text((x0, H * 0.58), "Context", font=f_title, fill=INK + (al,), anchor="lm")
        od.text((x0 + w_c, H * 0.58), "Mesh", font=f_title, fill=ACCENT + (al,), anchor="lm")
        bx0 = x0 + w_c + w_m + 14
        chip(od, [bx0, H * 0.58 - 22, bx0 + 52, H * 0.58 + 24], "API",
             F("b", 18), border=ACCENT, tcolor=ACCENT)
        od.text((W / 2, H * 0.68), "Self-hosted web API · built on HydraDB",
                font=F("m", 20), fill=DIM + (al,), anchor="mm")
        img = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    return fade_in(img, min(1, t / 0.6))


def sc_taxes(t: float) -> Image.Image:
    img = base_frame()
    d = ImageDraw.Draw(img)
    txt(d, (70, 48), "Three taxes on every agent step", F("b", 38))
    txt(d, (70, 98), "ContextMesh replaces them with one plan call", F("r", 19), DIM)
    rows = [
        ("16 → 5", "Tool tax", "/v1/plan returns only matching schemas", BAD, ACCENT),
        ("N → 2", "Resolver tax", "mentions resolved in the same response", WARN, PURP),
        ("1 reboot", "Memory tax", "/v1/session write-back survives restarts", LINE, BLUE),
    ]
    for i, (metric, title, body, mcolor, accent) in enumerate(rows):
        p = ease((t - 0.35 - i * 0.55) / 0.55)
        if p <= 0:
            continue
        y = 155 + i * 155
        d.rounded_rectangle([70, y, 1210, y + 128], radius=14, fill=(13, 20, 32), outline=LINE)
        s = pop(p)
        txt(d, (110, y + 22), metric, F("b", 40 * s + 4), mcolor)
        txt(d, (290, y + 30), title, F("b", 26), INK)
        txt(d, (290, y + 68), body, F("r", 18), DIM)
        chip(d, [1020, y + 42, 1175, y + 86], "fixed", F("m", 15),
             border=accent, tcolor=accent)
    return fade_in(img, min(1, t / 0.5))


def sc_flow(t: float) -> Image.Image:
    img = base_frame()
    d = ImageDraw.Draw(img)
    txt(d, (70, 48), "Call the API before the model runs", F("b", 38))
    txt(d, (70, 98), "Four steps — two graph round-trips on the plan", F("r", 19), DIM)
    steps = [
        ("01", "POST /v1/plan", '{"task": "why is checkout failing in prod"}', ACCENT),
        ("02", "Traverse graph", "skills → tools → MCP servers", BLUE),
        ("03", "Resolve mentions", "checkout → checkout-api · prod → prod-us", PURP),
        ("04", "POST /v1/session", "usage counters + learned aliases", WARN),
    ]
    for i, (idx, head, detail, color) in enumerate(steps):
        p = ease((t - 0.3 - i * 0.55) / 0.5)
        if p <= 0:
            continue
        y = 145 + i * 118
        s = pop(p)
        d.rounded_rectangle([70, y, 900, y + 94], radius=12, fill=PANEL, outline=color, width=2)
        txt(d, (98, y + 18), idx, F("mb", 22), color)
        txt(d, (148, y + 14), head, F("mb", 22), INK)
        txt(d, (148, y + 48), detail, F("m", 16), DIM)
        if i < len(steps) - 1 and ease((t - 0.7 - i * 0.55) / 0.4) > 0:
            q = ease((t - 0.85 - i * 0.55) / 0.35)
            x = 98
            d.line([(x, y + 94), (x, y + 94 + 24 * q)], fill=(58, 79, 107), width=3)
    b = ease((t - 2.8) / 0.8)
    if b > 0:
        d.rounded_rectangle([940, 220, 1210, 560], radius=14, fill=(13, 20, 32), outline=ACCENT, width=2)
        txt(d, (975, 255), "HydraDB graph", F("mb", 20), ACCENT)
        txt(d, (975, 295), "6 skills", F("m", 17), DIM)
        txt(d, (975, 325), "15 tools", F("m", 17), DIM)
        txt(d, (975, 355), "5 MCP servers", F("m", 17), DIM)
        txt(d, (975, 385), "9 entities", F("m", 17), DIM)
        txt(d, (975, 440), "2 reads / plan", F("b", 28), ACCENT)
        txt(d, (975, 485), "~4–40 ms", F("r", 18), DIM)
    return fade_in(img, min(1, t / 0.5))


def sc_pack(t: float) -> Image.Image:
    img = base_frame()
    d = ImageDraw.Draw(img)
    txt(d, (70, 48), "JSON in, context pack out", F("b", 38))
    txt(d, (70, 98), "Bind only what the API returns", F("r", 19), DIM)
    d.rounded_rectangle([70, 130, 760, 620], radius=14, fill=(13, 20, 32), outline=LINE)
    req = '{"task": "why is checkout failing in prod"}'
    shown_req = req[: int(len(req) * min(1, t / 1.4))]
    txt(d, (100, 165), "POST /v1/plan", F("mb", 20), ACCENT)
    txt(d, (100, 200), shown_req, F("m", 17), INK)
    lines = [
        ('"skill": "incident-triage"', ACCENT),
        ('"tools": [5 of 16 schemas]', ACCENT),
        ('"mcp_servers": ["github","k8s","grafana",…]', WARN),
        ('"entities": {', PURP),
        ('  "checkout": "checkout-api",', PURP),
        ('  "prod": "prod-us"', PURP),
        ("}", PURP),
        ('"plan_ms": 4.2', DIM),
    ]
    for i, (line, color) in enumerate(lines):
        p = ease((t - 1.5 - i * 0.35) / 0.4)
        if p <= 0:
            continue
        y = 250 + i * 40
        txt(d, (120, y), line[: int(len(line) * pop(p))], F("m", 16), color)
    q = ease((t - 2.2) / 1.0)
    if q > 0:
        val = int(round(46 * q))
        d.text((1020, 270), f"−{val}%", font=F("b", 96), fill=ACCENT, anchor="mm")
        txt(d, (1020, 370), "prompt tokens", F("r", 22), DIM, anchor="mm")
        txt(d, (1020, 410), "vs loading every tool", F("r", 18), DIM, anchor="mm")
    return fade_in(img, min(1, t / 0.5))


def sc_runtime(t: float) -> Image.Image:
    img = base_frame()
    d = ImageDraw.Draw(img)
    txt(d, (70, 48), "Plain HTTP — any agent runtime", F("b", 38))
    txt(d, (70, 98), "Run beside HydraDB; reads concurrent, writes serialized", F("r", 19), DIM)
    endpoints = [
        ("POST", "/v1/plan", "task → context pack", ACCENT),
        ("POST", "/v1/session", "tool usage + aliases", BLUE),
        ("GET", "/health", "liveness", LINE),
        ("GET", "/docs", "interactive reference", WARN),
    ]
    for i, (method, path, note, color) in enumerate(endpoints):
        p = ease((t - 0.25 - i * 0.45) / 0.45)
        if p <= 0:
            continue
        y = 150 + i * 105
        d.rounded_rectangle([70, y, 720, y + 78], radius=12, fill=PANEL, outline=LINE)
        chip(d, [88, y + 18, 168, y + 60], method, F("mb", 14), border=color, tcolor=color)
        txt(d, (190, y + 22), path, F("mb", 22), INK)
        txt(d, (190, y + 52), note, F("r", 16), DIM)
    curl = (
        'curl -s localhost:8000/v1/plan \\\n'
        '  -H "Content-Type: application/json" \\\n'
        '  -d \'{"task":"checkout failing in prod"}\''
    )
    c = ease((t - 1.6) / 1.2)
    if c > 0:
        d.rounded_rectangle([760, 150, 1210, 520], radius=14, fill=(13, 20, 32), outline=ACCENT)
        txt(d, (790, 185), "example", F("mb", 18), ACCENT)
        shown = curl[: int(len(curl) * min(1, c * 1.1))]
        for j, line in enumerate(shown.split("\n")):
            txt(d, (790, 225 + j * 32), line, F("m", 14), INK)
    runtimes = ["LangGraph", "custom gateway", "CrewAI", "your HTTP client"]
    for j, name in enumerate(runtimes):
        r = ease((t - 2.2 - j * 0.2) / 0.4)
        if r <= 0:
            continue
        chip(d, [70 + (j % 2) * 220, 560 + (j // 2) * 52,
                 70 + (j % 2) * 220 + 200, 560 + (j // 2) * 52 + 40],
             name, F("m", 14), border=LINE, tcolor=DIM)
    return fade_in(img, min(1, t / 0.5))


def sc_proof(t: float) -> Image.Image:
    img = base_frame()
    d = ImageDraw.Draw(img)
    txt(d, (70, 48), "Measured on the same API", F("b", 38))
    txt(d, (70, 98), "5 ops tasks · one local 1.5B model", F("r", 19), DIM)
    cards = [
        ("46%", "fewer prompt tokens", ACCENT, 0.4),
        ("4 / 5", "tool + entity correct", ACCENT, 1.0),
        ("0", "errors @ 128 sessions", BLUE, 1.6),
        ("37 ms", "plan p50 @ 16× concurrency", WARN, 2.2),
    ]
    for idx, (label, sub, color, delay) in enumerate(cards):
        p = ease((t - delay) / 0.55)
        if p <= 0:
            continue
        col, row = idx % 2, idx // 2
        x = 70 + col * 560
        y = 145 + row * 210
        d.rounded_rectangle([x, y, x + 520, y + 170], radius=14, fill=(13, 20, 32), outline=color, width=2)
        txt(d, (x + 36, y + 28), label, F("b", 52 * pop(p)), color)
        txt(d, (x + 36, y + 105), sub, F("r", 20), DIM)
    r = ease((t - 3.2) / 0.8)
    if r > 0:
        txt(d, (70, 595), "baseline: 0/5 correct with every tool stuffed in the prompt", F("m", 18), BAD)
        txt(d, (70, 625), "durability: reboot → graph intact from object storage", F("m", 18), DIM)
    return fade_in(img, min(1, t / 0.5))


def sc_outro(t: float) -> Image.Image:
    img = base_frame()
    d = ImageDraw.Draw(img)
    draw_mesh(d, W / 2, H * 0.34, 250, min(1.6, t / 4.0 * 1.6), lit=True)
    a = ease((t - 2.0) / 0.8)
    if a > 0:
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        od.text((W / 2, H * 0.58), "One API call.", font=F("b", 52),
                fill=INK + (int(255 * a),), anchor="mm")
        od.text((W / 2, H * 0.66), "The right context for every agent task.", font=F("r", 24),
                fill=DIM + (int(255 * a),), anchor="mm")
        od.text((W / 2, H * 0.76), "contextmesh · /docs", font=F("m", 20),
                fill=ACCENT + (int(220 * a),), anchor="mm")
        img = Image.alpha_composite(img.convert("RGBA"), ov).convert("RGB")
    return fade_in(img, min(1, t / 0.6))


SCENES = [
    ("intro", sc_intro, 6.0),
    ("taxes", sc_taxes, 6.5),
    ("flow", sc_flow, 6.0),
    ("pack", sc_pack, 6.5),
    ("runtime", sc_runtime, 6.5),
    ("proof", sc_proof, 6.5),
    ("outro", sc_outro, 5.0),
]


def main() -> int:
    return render_movie(SCENES, OUT, "cm_api_frames")


if __name__ == "__main__":
    raise SystemExit(main())