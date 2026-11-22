"""Encode scene timelines to MP4 with imageio."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PIL import Image

from scripts.video_theme import FPS, H, W


def render_movie(
    scenes: list[tuple[str, Callable[[float], Image.Image], float]],
    out: Path,
    frames_subdir: str,
) -> int:
    import numpy as np
    import imageio.v2 as imageio

    frames_path = Path("/tmp/opencode") / frames_subdir
    frames_path.mkdir(parents=True, exist_ok=True)
    n_total = sum(int(dur * FPS) for _, _, dur in scenes)
    print(f"rendering {n_total} frames at {FPS} fps ({W}x{H}) …")
    i = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    with imageio.get_writer(out, fps=FPS, quality=8, macro_block_size=16) as w:
        for name, fn, dur in scenes:
            n = int(dur * FPS)
            for k in range(n):
                frame = fn(k / FPS)
                w.append_data(np.asarray(frame))
                if k % 12 == 0:
                    frame.save(frames_path / f"{name}_{k:03d}.png")
                i += 1
            print(f"  {name}: {n} frames done ({i}/{n_total})")
    print(f"saved -> {out}")
    return 0