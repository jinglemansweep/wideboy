#!/usr/bin/env python
"""Stress-run and time a procedural effect at panel resolution.

Checks every frame is (h, w, 3) uint8, drives the effect with jittered dt and
a mid-run time reset (as happens when the effect is switched back in), and
reports ms/frame. Optionally saves PNG frames for visual review.

Timings depend on the machine (the Pi is several times slower than a desktop),
so the budget is relative: each effect is compared against airwolf, the
heaviest reference effect, measured in the same process. More than
BUDGET_RATIO x airwolf is flagged.

Usage (from the repo root):
    .venv/bin/python .claude/skills/wideboy-effect/scripts/bench_effect.py airwolf
    .venv/bin/python .claude/skills/wideboy-effect/scripts/bench_effect.py santa \
        --all-palettes --frames-out /tmp/frames
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np

from wideboy.backgrounds.procedural import EFFECTS, ProceduralBackground
from wideboy.render.palette import load_palettes

W, H = 768, 64
FPS = 30
BASELINE = "airwolf"
BUDGET_RATIO = 1.25
ROOT = Path.cwd()


def _save(arr: np.ndarray, path: Path) -> None:
    from PIL import Image

    Image.fromarray(arr).save(path)


def run(
    name: str,
    palette_name: str,
    palette,
    seconds: float,
    frames_out: Path | None,
    baseline: float | None = None,
    quiet: bool = False,
) -> float | None:
    """Run one effect/palette; return mean ms/frame, or None on failure."""
    effect = EFFECTS[name]
    # Force a fresh start for stateful effects so each run is independent.
    if hasattr(effect, "_w"):
        effect._w = 0
    if hasattr(effect, "_last_t"):
        effect._last_t = None
    # Effects in _SCALE_EFFECTS are rendered at half resolution, then upscaled.
    w, h = (W // 2, H // 2) if name in ProceduralBackground._SCALE_EFFECTS else (W, H)
    rng = np.random.RandomState(0)
    n = int(seconds * FPS)
    reset_at = n // 2
    snap_every = max(1, n // 6)
    t = 0.0
    times: list[float] = []
    for i in range(n):
        if i == reset_at:
            t = 0.0  # effect switched away and back: time restarts
        else:
            t += (1.0 / FPS) * float(rng.uniform(0.5, 1.8))
            if i % 400 == 399:
                t += 0.5  # occasional stall
        start = time.perf_counter()
        try:
            out = effect(t, w, h, palette)
        except Exception as exc:  # noqa: BLE001 - report and keep going to other palettes
            print(f"  FAIL frame {i} t={t:.2f}: {type(exc).__name__}: {exc}")
            return None
        times.append((time.perf_counter() - start) * 1000)
        if not isinstance(out, np.ndarray) or out.shape != (h, w, 3) or out.dtype != np.uint8:
            shape = getattr(out, "shape", None)
            dtype = getattr(out, "dtype", None)
            print(f"  FAIL frame {i}: got {type(out).__name__} {shape} {dtype}")
            return None
        if frames_out is not None and i > 0 and i % snap_every == 0:
            _save(out, frames_out / f"{name}_{palette_name}_{i // FPS:03d}s.png")

    ms = np.array(times[FPS:])  # skip warm-up (init / baking)
    mean, p95, mx = ms.mean(), np.percentile(ms, 95), ms.max()
    rel = ""
    if baseline:
        ratio = mean / baseline
        rel = f"  {ratio:4.2f}x {BASELINE}" + ("  OVER BUDGET" if ratio > BUDGET_RATIO else "")
    if not quiet:
        print(
            f"  {palette_name:<8} mean {mean:5.2f} ms  p95 {p95:5.2f}  max {mx:6.2f}  "
            f"init {times[0]:6.1f} ms{rel}"
        )
    return float(mean)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("effect", nargs="+", help="effect name(s), or 'all'")
    p.add_argument("--seconds", type=float, default=60.0, help="simulated seconds per run")
    p.add_argument("--all-palettes", action="store_true", help="run under every palette")
    p.add_argument("--palette", help="palette name (default: effect's default_palette)")
    p.add_argument("--frames-out", type=Path, help="directory to save sample PNG frames")
    p.add_argument("--no-baseline", action="store_true", help=f"skip the {BASELINE} comparison")
    args = p.parse_args()

    names = sorted(EFFECTS) if args.effect == ["all"] else args.effect
    unknown = [n for n in names if n not in EFFECTS]
    if unknown:
        sys.exit(f"unknown effect(s) {unknown} (available: {', '.join(sorted(EFFECTS))})")
    palettes = load_palettes(ROOT / "palettes.yml")
    if args.frames_out:
        args.frames_out.mkdir(parents=True, exist_ok=True)

    baseline = None
    if not args.no_baseline:
        ref = EFFECTS[BASELINE]
        baseline = run(
            BASELINE, ref.default_palette, palettes[ref.default_palette], 20.0, None, quiet=True
        )
        print(f"baseline: {BASELINE} {baseline:.2f} ms/frame on this machine")

    all_ok = True
    for name in names:
        effect = EFFECTS[name]
        if args.all_palettes:
            chosen = list(palettes)
        else:
            chosen = [args.palette or effect.default_palette]
        print(f"{name} (default palette {effect.default_palette}, tags {', '.join(effect.tags)})")
        for pal in chosen:
            if pal not in palettes:
                sys.exit(f"unknown palette {pal!r} (available: {', '.join(palettes)})")
            mean = run(name, pal, palettes[pal], args.seconds, args.frames_out, baseline)
            all_ok &= mean is not None
    if args.frames_out:
        print(f"frames saved to {args.frames_out.resolve()}")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
