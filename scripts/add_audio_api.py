"""Narration + music for the API-focused ContextMesh walkthrough.

Run:  python -m scripts.add_audio_api
Needs: edge-tts, network; ffmpeg via imageio-ffmpeg.
"""
from __future__ import annotations

# Reuse the synthesis pipeline from add_audio; only timeline copy differs.
from pathlib import Path

from scripts import add_audio as base

ROOT = base.ROOT
VIDEO = ROOT / "brand" / "contextmesh_api_walkthrough.mp4"
WAV = ROOT / "brand" / "contextmesh_api_audio.wav"
CACHE = Path("/tmp/opencode/cm_audio_api")

SCENES = [
    ("intro", 0.0, 6.0),
    ("taxes", 6.0, 6.5),
    ("flow", 12.5, 6.0),
    ("pack", 18.5, 6.5),
    ("runtime", 25.0, 6.5),
    ("proof", 31.5, 6.5),
    ("outro", 38.0, 5.0),
]
TOTAL = sum(d for _, _, d in SCENES)

LINES = [
    ("intro", "Meet ContextMesh API — a self-hosted service that plans agent context from a HydraDB graph.", 0.9, 5.0),
    ("taxes", "Sixteen tool schemas per step, extra resolver calls, and memory lost on reboot — three taxes your fleet pays today.", 0.35, 5.85),
    ("flow", "Post a task, traverse skills and tools, resolve every mention, then write the session back.", 0.45, 5.2),
    ("pack", "One plan response returns the skill, only the schemas you need, MCP servers, and mapped entities.", 0.5, 5.8),
    ("runtime", "Plain HTTP and JSON — any agent runtime behind your gateway. Reads are concurrent; session writes are serialized.", 0.45, 5.8),
    ("proof", "Forty-six percent fewer tokens, four of five correct, zero errors at one twenty-eight concurrent sessions.", 0.55, 5.7),
    ("outro", "ContextMesh API. Plan context before the model runs.", 2.2, 2.6),
]


def synth_music() -> base.np.ndarray:
    """Same chord bed as the original walkthrough, API scene cuts."""
    n = int(base.SR * TOTAL)
    t = base.np.arange(n) / base.SR
    music = base.np.zeros(n, dtype=base.np.float64)
    seg = TOTAL / 8.0
    for k in range(8):
        chord = base.CHORDS[k % len(base.CHORDS)]
        start = k * seg
        end = start + seg
        a0 = max(0.0, start - 0.7)
        a1 = min(TOTAL, end + 0.7)
        i0, i1 = int(a0 * base.SR), int(a1 * base.SR)
        tt = base.np.arange(i1 - i0) / base.SR
        env = base.np.ones_like(tt)
        atk = int(1.0 * base.SR)
        rel = int(1.2 * base.SR)
        env[:atk] = base.np.linspace(0, 1, atk) ** 1.5
        env[-rel:] *= base.np.linspace(1, 0, rel) ** 1.5
        lfo = 0.85 + 0.15 * base.np.sin(2 * base.np.pi * 0.07 * (t[i0:i1] + start))
        pad = base.np.zeros_like(tt)
        for f in chord:
            pad += base.np.sin(2 * base.np.pi * f * tt)
            pad += 0.33 * base.np.sin(2 * base.np.pi * 2 * f * tt + 0.6)
            pad += 0.12 * base.np.sin(2 * base.np.pi * 3 * f * tt + 1.2)
            pad += 0.5 * base.np.sin(2 * base.np.pi * (f + 0.4) * tt)
        music[i0:i1] += pad * env * lfo * (0.16 / len(chord))
        root = chord[0] / 2
        music[i0:i1] += base.np.sin(2 * base.np.pi * root * tt) * env * 0.10

    eighth = 0.3125
    note_t = 0.0
    j = 0
    while note_t < TOTAL - 0.4:
        chord = base.CHORDS[int(note_t / seg) % len(base.CHORDS)]
        f = chord[j % len(chord)] * 2
        i0 = int(note_t * base.SR)
        dur = int(0.5 * base.SR)
        tt = base.np.arange(min(dur, n - i0)) / base.SR
        env = base.np.exp(-tt / 0.18) * 0.5
        tone = base.np.sin(2 * base.np.pi * f * tt) + 0.25 * base.np.sin(2 * base.np.pi * 2 * f * tt)
        music[i0:i0 + len(tt)] += tone * env * 0.05
        note_t += eighth
        j += 1

    rng = base.np.random.default_rng(11)
    for _, start, _ in SCENES[1:]:
        length = int(0.8 * base.SR)
        i0 = max(0, int(start * base.SR) - length)
        noise = rng.standard_normal(length)
        kernel = base.np.ones(24) / 24
        noise = base.np.convolve(noise, kernel, mode="same")
        tt = base.np.linspace(0, 1, length)
        music[i0:i0 + length] += noise * (tt ** 2) * 0.045

    for at in (2.8, 38.0 + 2.0):
        length = int(1.6 * base.SR)
        i0 = max(0, min(n - length, int(at * base.SR)))
        tt = base.np.arange(length) / base.SR
        sweep = 55.0 - 18.0 * base.np.clip(tt / 1.2, 0, 1)
        boom = base.np.sin(2 * base.np.pi * sweep * tt) * base.np.exp(-tt / 0.45)
        music[i0:i0 + length] += boom * 0.20

    fin, fout = int(1.0 * base.SR), int(1.4 * base.SR)
    music[:fin] *= base.np.linspace(0, 1, fin)
    music[-fout:] *= base.np.linspace(1, 0, fout)
    return music


def fit_line(index: int, line: str, window: float) -> base.np.ndarray:
    CACHE.mkdir(parents=True, exist_ok=True)
    chosen: tuple[int, base.np.ndarray] | None = None
    for rate in base.RATES:
        mp3 = CACHE / f"line{index}_{rate}.mp3"
        if not mp3.exists() or mp3.stat().st_size < 2000:
            try:
                base.tts(line, rate, mp3)
            except RuntimeError:
                continue
        try:
            audio = base.decode(mp3)
        except base.subprocess.CalledProcessError:
            mp3.unlink(missing_ok=True)
            try:
                base.tts(line, rate, mp3)
                audio = base.decode(mp3)
            except (RuntimeError, base.subprocess.CalledProcessError):
                continue
        chosen = (rate, audio)
        if len(audio) / base.SR <= window:
            break
        base.time.sleep(0.4)
    assert chosen is not None
    return chosen[1]


def main() -> int:
    import subprocess

    print(f"voice: {base.VOICE} · {TOTAL:.1f}s timeline (API walkthrough)")

    voice = base.np.zeros(int(base.SR * TOTAL), dtype=base.np.float32)
    starts = {name: s for name, s, _ in SCENES}
    for idx, (scene, line, offset, window) in enumerate(LINES):
        clip = fit_line(idx, line, window)
        at = int((starts[scene] + offset) * base.SR)
        clip = clip.copy()
        ramp = int(0.005 * base.SR)
        clip[:ramp] *= base.np.linspace(0, 1, ramp)
        clip[-ramp:] *= base.np.linspace(1, 0, ramp)
        end = min(len(voice), at + len(clip))
        voice[at:end] += clip[: end - at]
        print(f"  {scene:<8} {len(clip) / base.SR:5.2f}s at {starts[scene] + offset:5.1f}s")

    peak = float(base.np.max(base.np.abs(voice))) or 1.0
    voice *= 0.90 / peak

    music = synth_music().astype(base.np.float32)
    env = base.smooth(base.np.abs(voice), 4410)
    duck = 1.0 - 0.5 * base.np.clip(env / 0.05, 0, 1)
    music *= duck * 0.30
    mpeak = float(base.np.max(base.np.abs(music))) or 1.0
    music *= 0.12 / mpeak

    mix = voice + music
    m = float(base.np.max(base.np.abs(mix)))
    if m > 0.98:
        mix *= 0.98 / m

    stereo = base.np.stack([mix, mix], axis=1)
    CACHE.mkdir(parents=True, exist_ok=True)
    with base.wave.open(str(WAV), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(base.SR)
        w.writeframes((base.np.clip(stereo, -1, 1) * 32767).astype(base.np.int16).tobytes())
    print(f"audio -> {WAV}")

    tmp = VIDEO.with_suffix(".mux.mp4")
    subprocess.run(
        [base.ffmpeg(), "-y", "-loglevel", "error", "-i", str(VIDEO), "-i", str(WAV),
         "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest", str(tmp)],
        check=True,
    )
    tmp.replace(VIDEO)
    print(f"muxed -> {VIDEO}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())