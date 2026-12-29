# AGENTS.md

## Project

768x64 RGB LED matrix dashboard for Raspberry Pi. Python 3.11+, pygame-ce, numpy, pydantic.

## Commands

- **Run**: `python -m wideboy` (emulator by default, `--backend hardware` for Pi)
- **Test**: `pytest`
- **Lint**: `ruff check .`
- **Format**: `ruff format .`

## Architecture

```
src/wideboy/
  __main__.py              # Entry point, async main loop
  config.py                # Pydantic settings models, YAML config loader
  core/
    controller.py          # DisplayController: runtime controls (scene/effect/tag/palette/
                           #   speed/power/brightness), scene loading, DisplayState
    scene.py               # Scene YAML parsing (pydantic, unknown keys rejected)
    factory.py             # Wires backgrounds + widgets from scene config
    layer.py               # Base Layer (cached surface, z-order, visibility)
    anchor.py              # Anchor-relative positioning (resolve_position)
  backgrounds/
    base.py                # Background ABC (update + render)
    composite.py           # CompositeBackground for multi-background scenes
    image.py               # Static image background
    slideshow.py           # Image slideshow background
    gif.py                 # Animated GIF background
    procedural/            # numpy-based procedural effects
      _base.py             # Effect base class
      _registry.py         # EFFECTS dict, tag merging, ProceduralBackground
      _utils.py            # palette_array, sample_palette, draw helpers
      <effect>.py          # One file per effect (plasma.py, tetris.py, etc.)
  widgets/
    base.py                # Widget ABC (extends Layer)
    clock.py               # Flip clock (split cards, flip animation, date line)
    tile_grid.py           # Home Assistant entity tile grid (horizontal groups, wrapping rows)
    notification.py        # Scrolling notification overlay (MQTT notify)
  render/
    palette.py             # Palette model + PaletteClock for palette cycling
    text.py                # Bitmap font rendering
    icons.py               # Icon glyph rendering (Font Awesome solid)
    anim.py                # Easing helpers (tile grid animations)
    brightness.py          # Background/foreground brightness levels
    image.py               # Image loading and scaling
  services/
    homeassistant.py       # HA WebSocket entity subscription (background thread)
    mqtt_hass.py           # MQTT discovery, commands, retained-state restore
  display/
    emulator.py            # pygame window output (dev)
    hardware.py            # rpi-rgb-led-matrix driver (Pi)
    remap.py               # Panel output remapping + test pattern
```

Top-level files:

```
scenes/<name>.yml          # Scene definitions (backgrounds, widgets, HA entities)
settings.yml               # Committed defaults
settings.local.yml         # Local overrides (gitignored)
secrets.yml                # Credentials (gitignored)
palettes.yml               # Palette definitions
deploy.sh                  # rsync to Pi (excludes secrets, local settings, caches)
scripts/                   # Dev scripts (e.g. capture_effects.py for screenshots)
.claude/skills/            # Repo-scoped agent skills (wideboy-effect: add/modify effects)
```

## Config

Config deep-merges three YAML files in order:

```
settings.yml  →  settings.local.yml  →  secrets.yml
```

Only `settings.yml` is committed and it lists every key with its default (`tests/test_config.py` checks it matches the models). Pydantic models live in `config.py` — add new fields there. Unknown keys are rejected (`extra="forbid"`). Environment variables override all files via `WIDEBOY_<SECTION>__<KEY>` (double underscore delimiter). Paths are relative to the project root (cwd, or `--root`).

## Runtime controls

Everything HA controls over MQTT is a *control* (`CONTROL_NAMES` in `core/controller.py`): `scene`, `occasions`, `tag`, `effect`, `palette`, `speed`, `interval`, `shake`, `flash`, `power`, `brightness`, `fg_brightness`. Startup values come from the `defaults:` settings section (`ControlsConfig`); retained MQTT state overrides them on startup.

- Change state only via `DisplayController.apply()`; it validates and returns the set of controls that changed.
- MQTT callbacks run on paho's thread and only enqueue; `MqttHassService.drain_commands()` applies them on the main thread each frame.
- Backgrounds expose the control API on `Background` (`set_effect`, `set_tag`, `set_occasions`, `set_palette`, `set_speed`, `effect_names`, `effect_tags`, `current_effect`, `locked_effect`). Don't reach into private attributes.
- Adding a control: field on `ControlsConfig` + `settings.yml`, `_set_<name>` in the controller, entry in `CONTROL_NAMES`, an `EntitySpec` + encode/decode in `mqtt_hass.py`, and the MQTT table in `docs/config.md`.

The top-level `effect_tags` setting (`dict[str, list[str]]`) adds user-defined tags to effects. These merge with built-in tags at startup via `set_extra_tags()` in `_registry.py`. Merged tags flow through `get_effect_tags()`, `get_effects_by_tags()`, `get_effect_metadata()`, `get_all_tags()`, and `CompositeBackground` tag filtering. See `docs/config.md` for usage.

The top-level `occasion_tags` setting lists tags (default `[festive, newyear]`) that get one HA switch each (`occasion_<tag>`, specs built per service in `occasion_entities()`). The `occasions` control holds the ones switched on; an effect carrying any occasion tag rotates only while one of its occasion tags is on. `_set_occasions` takes a full list or a `{tag: on}` mapping (one switch); retained switch states are merged during restore.

## Adding a Procedural Effect

For the full workflow (house anatomy, palette/perf/robustness rules, benchmarking and docs-sync tooling) use the `wideboy-effect` skill in `.claude/skills/wideboy-effect/`. The basic steps:

1. Create `src/wideboy/backgrounds/procedural/<name>.py`
2. Subclass `Effect` from `._base`. Set `name`, `default_palette`, and `tags`.
3. Implement `__call__(self, t, w, h, palette) -> np.ndarray` returning shape `(h, w, 3)` uint8.
4. Use `palette_array()` and `sample_palette()` from `_utils` to map palette colors to pixel data.
5. Import and register in `_registry.py`: add the import and entry in the `EFFECTS` dict.
6. Run `python scripts/capture_effects.py <name>` to capture the new effect's screenshot into `docs/screenshots/`. Omit the name to regenerate all screenshots. It runs headless (sets `SDL_VIDEODRIVER=dummy`).
7. Update `README.md`:
   - Bump the effect count in three places: the `## Effects` intro line, the Features bullet (`**N procedural effects**`), and the project-layout comment (`procedural (N effects)`).
   - Add a new `### Display Name` section (kept in alphabetical order) following the existing format:

     ```markdown
     ### Display Name

     ![name](docs/screenshots/name.png)

     One-line description. Tags: `tag1`, `tag2`. Palette: `palette`.
     ```

## Adding a Widget

1. Create `src/wideboy/widgets/<name>.py`
2. Subclass `Widget` from `widgets.base` (extends `Layer`).
3. Implement `update(dt)` and `_render(surface)`. The `Layer` base handles dirty-checking and blitting.
4. Wire in `core/factory.py`: add a type case in `build_widgets()`, add the type to `WidgetDef.type` in `core/scene.py`, then configure in `scenes/default.yml`.

## Documentation

Before committing changes, verify that docs are in sync with the codebase:

- **New/changed effect**: update `README.md` (effect section + count in three places), `docs/config.md` (effects table, tags list, count in heading), and run `scripts/capture_effects.py` for screenshots.
- **New/changed setting**: update `settings.yml` (add key with default), `docs/config.md` (key settings table + usage section if non-trivial).
- **New/changed MQTT entity**: update `docs/config.md` (MQTT entities table).
- **Architecture change**: update the tree in `AGENTS.md` and `README.md` project layout.
- **Effect counts**: `README.md` (intro line, Features bullet, layout comment) and `docs/config.md` (table heading) must all match `len(EFFECTS)` — run `pytest` to catch mismatches.
- **Effect tags/palettes**: the table in `docs/config.md` must match actual effect metadata. Verify with `.venv/bin/python -c "from wideboy.backgrounds.procedural import get_effect_metadata; [print(m) for m in get_effect_metadata()]"`.
- Always run `pytest` and `ruff check .` before committing.

## Constraints

- Canvas is **768x64**. All rendering targets this resolution.
- Effects return numpy arrays converted via `pygame.surfarray.make_surface(arr.transpose(1, 0, 2))`.
- Expensive full-screen per-pixel effects (mandelbrot) render at half resolution and scale up — see `_SCALE_EFFECTS` in `_registry.py`.
- Widgets use cached surfaces via `Layer` — call `mark_dirty()` when content changes to force re-render.
- `deploy.sh <host>` rsyncs to Pi. It copies `settings.yml` but excludes `secrets.yml` and `settings.local.yml`.
