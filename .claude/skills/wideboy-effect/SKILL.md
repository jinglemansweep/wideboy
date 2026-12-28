---
name: wideboy-effect
description: Add, rework, tune, fix or speed up a wideboy procedural background effect (src/wideboy/backgrounds/procedural/). Use whenever the task is a new effect, changing an existing effect's look/behaviour/tags/palette, or debugging an effect crash or slow frame. Covers the house anatomy, palette/perf/robustness rules, bench + docs-check tooling, and the done checklist.
---

# Wideboy procedural effects

Reference implementations: `airwolf.py` (scrolling world, baked parallax, sprites,
particle pool, combat), `santa.py` (baked village, glow kernels, ballistic gifts),
`snowflakes.py` (generative shapes, bincount splat, half-res glow), `crackers.py`
(per-slot state machines, rotated sprites, confetti). Read the one closest to the idea
before writing code. Copy-ready snippets are in `references/patterns.md`.

Tooling (run from the repo root with the venv Python, `.venv/bin/python`):

- `.claude/skills/wideboy-effect/scripts/bench_effect.py <name> [--all-palettes] [--frames-out DIR]`
  stress-runs the effect. It checks shape and dtype, uses jittered dt and a time reset,
  reports ms/frame relative to airwolf (the heaviest reference, measured on the same
  machine), and can save PNGs for you to look at. Use `all` to bench every effect.
- `.claude/skills/wideboy-effect/scripts/check_docs.py` checks that README, `docs/config.md`,
  tests and screenshots are in sync with `EFFECTS`.
- `.claude/skills/wideboy-effect/assets/effect_template.py` is the skeleton for a new effect.

## Workflow: new effect

1. **Brief.** Write down the scene, the constant motion, the periodic "beats" (explosion,
   pop, delivery, flash), the tags (reuse existing ones; see `docs/config.md` "Available
   tags") and the default palette (`neon muted ocean sunset forest mono`).
2. **Skeleton.** Copy `assets/effect_template.py` to
   `src/wideboy/backgrounds/procedural/<name>.py`. Rename the class and singleton and set
   `name`/`default_palette`/`tags`.
3. **Register.** Add an import and an `EFFECTS` entry in `_registry.py`. Imports are
   alphabetical; the dict is in append order.
4. **Build iteratively.** After each chunk, run the bench with `--frames-out` and **Read
   the PNGs** to judge the look. The panel is 768x64, so check that it reads at that size.
5. **Bench.** Run `bench_effect.py <name> --all-palettes`. It must pass with no
   `OVER BUDGET` flag (≤ 1.25x airwolf).
6. **Docs, tests and screenshot.** Follow the done checklist below.

## Workflow: modifying an effect

1. Read the whole effect file and `git log --oneline -- <file>` first.
2. Bench **before** the change and note the mean ms/frame and the ratio to airwolf.
3. Make the change, then bench again on the same machine. Quote before and after in the
   commit (e.g. "~16 ms -> ~5.6 ms").
4. Recapture the screenshot: `.venv/bin/python scripts/capture_effects.py <name>`.
5. If tags or the default palette changed, update the README section, the
   `docs/config.md` row and the tags list, then run `check_docs.py`.
6. For a crash fix, reproduce it with `bench_effect.py` (long `--seconds`) before fixing.
   Add guarded index handling, not try/except.

## Anatomy (follow it)

```
module constants   sprite char-art + colour dicts, particle kind ints,
                   _GRAVITY/_DRAG/_ADDITIVE per-kind arrays, colour ramps (LUTs)
class _XEffect(Effect):
    name / default_palette / tags          tags: tuple, non-empty
    _UPPER_CASE tuning constants           speeds, counts, pool sizes
    __init__     lazy only: _w=_h=0, _last_t=None, cache keys = None
    _init(w,h)   np.random.RandomState(<fixed seed>) -> world, baked layers,
                 compiled sprites, state, particle pool
    _build_bg(palette)   cached on a tuple of palette colours; rebuild only on change
    _step(dt)    ALL simulation (spawns, physics, timers, state machines)
    _draw_*(frame)       draw only, never mutate simulation state
    __call__(t,w,h,palette):
        re-init on size change
        dt = 1/30 if first call or t went backwards else min(0.1, t - last_t)
        _step(dt) if dt > 0
        _build_bg(palette); frame = bg.copy()   # float32
        draw passes back-to-front (alpha particles before additive light)
        return np.clip(frame, 0, 255).astype(np.uint8)
x = _XEffect()     module singleton, imported by _registry.py
```

- Effects are **stateful singletons**. `t` is effect time and resets to 0 when the effect
  is switched back in, so the dt rule must treat `t < last_t` as a restart.
- Use fixed seeds (`RandomState(1984)` for the world, a separate one for runtime events)
  so screenshots are reproducible.
- Keep the frame `float32` until the final clip. Additive light can overshoot 255 freely.

## Palette rules

- The `Palette` roles are `dim`, `primary`, `secondary`, `accent` and `highlight`
  (RGB float tuples). Use them all.
- **Themed scenes** (desert, night village, Christmas foil) keep fixed base colours and are
  *tinted* by the palette so they always read correctly: `mix(base, col) = base*0.8 + col*0.2`
  (`airwolf._build_sky`, `santa._build_sky`, `crackers._build_bg`). Hard-coded sprite
  colours are fine.
- **Abstract effects** map scalar fields through `palette_array()` + `sample_palette()`
  (`_utils.py`).
- The palette can fade over time (`PaletteClock`), so key the cache on the colour tuple,
  not on a name.
- Check every palette (`--all-palettes`). `mono` and `muted` are the ones most likely to
  look bad.

## Performance rules (Pi 4, 30 fps, other layers on top)

- Absolute timings depend on the machine (the Pi is several times slower than a desktop).
  The budget is **no heavier than airwolf**; the bench flags anything over 1.25x. For
  comparison, the festive effects come in at 0.65–0.95x airwolf.
- **Bake** static or scrolling scenery once into wrap-padded `(h, L+w, 3)` textures plus
  masks, then blit a window per frame with `np.copyto(frame, tex[:, s:s+w], where=mask[...,None])`.
  This took airwolf from 16 to 5.6 ms.
- **Particles** go in a fixed-size ring-buffer pool of numpy arrays (`_emit`/`_burst`/
  `_update_particles`/`_draw_particles`), not lists of dicts. Use `np.add.at` for
  additive passes.
- Python loops are fine over a few dozen objects (enemies, flakes, slots), but **never
  per pixel**.
- Do blur and glow at half resolution, then upsample (snowflakes). Splat many sub-pixel
  points with one `np.bincount` call.
- Pre-render glow stamps (`_glow_kernel`) and sprites (`compile_sprite`) once in `_init`.
- `_SCALE_EFFECTS` (half-res render, nearest-neighbour upscale) is only for full-screen
  per-pixel maths such as mandelbrot, not for scenes with stars, sprites or fine detail.

## Robustness rules (a crash kills the display)

- **Wrap and clamp integer indices, not floats.** For tiny negative `x`, float32 `x % w`
  rounds to exactly `w` and indexes one past the edge (the snowflakes Pi crash, `2e45505`).
  Use `x.astype(np.int32) % w`.
- Mask every scatter write: `m = (X>=0)&(X<w)&(Y>=0)&(Y<h)`. Clamp slice bounds for
  stamps (`santa._add_kernel`).
- Keep everything **bounded**. Pools have a cap, spawns are throttled by timers or
  probability times dt, and off-screen objects are culled. State must not grow over
  hours.
- Clamp dt to 0.1 so a stall doesn't tunnel objects through the scenery.
- Tolerate any `w, h` (tests or half-res). Never hard-code 768 or 64; derive from `w`/`h`.

## Visual rules for a 768x64 LED panel

- The panel is extremely wide and short, so use the whole width: parallax layers,
  multiple independent slots on staggered cycles (crackers), and spread-out spawns.
- Sprites should be about 6–20 px tall with strong silhouettes and high contrast. Single
  pixels read well, so add 1px rims and highlights.
- Dark backgrounds look best on LEDs. Bright full-screen fills look washed out and use a
  lot of power.
- Keep constant ambient motion (twinkling stars, snow, dust, lights) with **beats** every
  few seconds: a flash (`frame += col * flash * 0.3`), a small shake, shockwave rings,
  confetti.
- Use an **additive** pass for light (fire, sparks, glints, glow) and **alpha** for smoke,
  dust and debris. Fire looks good through a colour ramp LUT (`ramp_lut`).
- The clock and tile grid widgets sit on top, so keep the key action readable around them.

## Done checklist

- [ ] `_registry.py`: import and `EFFECTS` entry
- [ ] `README.md`: count in **3** places (the `## Effects` intro, the Features bullet
      `**N procedural effects**`, the layout comment `procedural (N effects)`), plus a
      `### Display Name` section in alphabetical order with screenshot, one-paragraph
      description, `Tags: \`a\`, \`b\`. Palette: \`p\`.`
- [ ] `docs/config.md`: `#### Available effects (N)`, a table row (tags **sorted**
      alphabetically), and the "Available tags" list if a tag is new
- [ ] `tests/test_effects.py`: hard-coded counts (4 asserts)
- [ ] `.venv/bin/python scripts/capture_effects.py <name>` writes `docs/screenshots/<name>.png`
      (Read it to check). It shoots at t=30 s; if that misses the effect's beat, set
      `capture_at = <seconds>` on the effect class (lightning does)
- [ ] `bench_effect.py <name> --all-palettes` passes with no OVER BUDGET flag
- [ ] `check_docs.py` passes
- [ ] `.venv/bin/pytest`, `.venv/bin/ruff check .`, `.venv/bin/ruff format .`

## Commit message style

```
<name>: <imperative summary>

<One paragraph describing the scene, motion and beats.>

Tags: a, b. Default palette p. ~X.X ms/frame. Effect count N -> N+1
across README, docs and tests.
```

Commit one effect at a time. Shared helpers moved to `_utils.py` go in the same commit
as the effect that first reuses them.
