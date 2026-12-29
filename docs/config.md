# Configuration

## Settings files

Settings are merged in this order, with later sources overriding earlier ones:

1. `settings.yml`: committed defaults, listing every key
2. `settings.local.yml`: local overrides (gitignored)
3. `secrets.yml`: credentials (gitignored)
4. `WIDEBOY_*` env vars, nested via `__`, for example `WIDEBOY_GENERAL__FPS=20` or `WIDEBOY_DEFAULTS__TAG=festive`

YAML files are deep-merged, so an override file only needs the keys it changes. A section
heading with nothing under it (for example a leftover `defaults:`) is ignored.
Unknown keys are an error: a typo or an outdated key stops startup with a
validation message naming it.

All paths (scenes, palettes, fonts and images in scene files) are relative to
the project root. That is the working directory, or `--root <dir>`.

## Key settings

| Key | Default | Description |
|---|---|---|
| `general.log_level` | `info` | `debug`, `info`, `warning`, `error` |
| `general.fps` | `30` | Target frame rate |
| `defaults.*` | | Startup values for the controls; see [Startup defaults and MQTT restore](#startup-defaults-and-mqtt-restore) |
| `display.backend` | `emulator` | `emulator` or `hardware`; `--backend` overrides it |
| `display.canvas.width` | `768` | Logical display width |
| `display.canvas.height` | `64` | Logical display height |
| `display.matrix.driver.brightness` | `50` | Hardware panel brightness, 0-100 |
| `display.matrix.driver.chain` | `2` | Panels per chain |
| `display.matrix.driver.parallel` | `3` | Number of parallel chains |
| `display.matrix.driver.no_drop_privs` | `true` | Keep root after the matrix driver starts |
| `display.matrix.remap.output_order` | `[0, 1, 2]` | Remap output order |
| `layout.clock_side` | `right` | `right` or `left`; `left` mirrors side-anchored widgets (see [Clock](#clock)) |
| `paths.scenes` | `scenes` | Directory of scene files |
| `paths.palettes` | `palettes.yml` | Palette definitions file |
| `homeassistant.host` | `""` | HA hostname or IP |
| `homeassistant.port` | `8123` | HA port |
| `homeassistant.token` | `""` | Long-lived access token (put in `secrets.yml`) |
| `homeassistant.ssl` | `false` | Use `wss://` |
| `mqtt.enabled` | `false` | Enable MQTT control |
| `mqtt.host` | `""` | MQTT broker hostname |
| `mqtt.port` | `1883` | MQTT broker port |
| `mqtt.username` | `""` | MQTT username |
| `mqtt.password` | `""` | MQTT password (put in `secrets.yml`) |
| `mqtt.discovery_prefix` | `homeassistant` | HA discovery prefix |
| `mqtt.device_id` | `wideboy` | MQTT device identifier and topic root |
| `mqtt.device_name` | `Wideboy LED Display` | HA device name |
| `notification.duration` | `30` | Seconds a notification stays on screen |
| `effect_tags` | `{}` | Extra tags per effect (see [Custom effect tags](#custom-effect-tags)) |
| `occasion_tags` | `[festive, newyear]` | Tags that get an on/off switch in HA (see [Occasion tags](#occasion-tags)) |

## Startup defaults and MQTT restore

The `defaults:` section holds one key per control that Home Assistant can
change over MQTT:

```yaml
defaults:
  power: true
  brightness: 80       # background brightness, %
  fg_brightness: 80    # widget brightness, %
  scene: default       # file name under paths.scenes, without .yml
  effect: auto         # auto = rotate; or an effect name to pin
  tag: all             # all, or an effect tag to rotate within
  occasions: []        # occasion_tags switched on (the rest are hidden)
  palette: auto        # auto = each effect's default palette
  speed: 1.0           # animation speed multiplier, 0.1-5.0
  interval: 60         # seconds between effect rotations, 5-3600
  shake: false         # screen shake on impacts in effects that have it
  flash: false         # full-screen flashes in effects that have them
```

When MQTT is enabled, wideboy reads its own retained state topics back from the
broker on startup and applies them before it publishes anything. Whatever Home
Assistant last set survives a restart, and `defaults:` only applies to controls
with no retained state. To go back to the defaults, set the entities from HA,
or clear the retained topics, for example
`mosquitto_pub -r -n -t wideboy/tag/state`.

Precedence, highest first:

1. Retained MQTT state, or a command from HA
2. `defaults:` in settings
3. Per-background `settings` in the scene (`palette`, `speed`)
4. The effect's own default palette

`speed` multiplies a background's scene `speed`. A `palette` other than `auto`
replaces every effect's palette, and the replacement stays across rotation.

A value that doesn't fit the active scene logs a warning and falls back to
`all`/`auto`. For example, a tag none of the scene's effects have, or an effect
the scene doesn't include.

## Scene format

Scenes are defined in YAML files under `scenes/`.

Scene files are checked as strictly as the settings files. An unknown key (in
the scene, a background, the palette block, a widget's `settings`, a tile group
or a tile), an unknown effect or palette name, a bad `HH:MM` time, an invalid
`visible_when` or a missing `threshold` all fail the scene load with a message
naming the key. At startup that stops wideboy; when the scene is switched over
MQTT, the switch is refused and the current scene stays.

### Metadata

```yaml
metadata:
  name: default
  description: Default dashboard scene
```

### Palette

Scenes can define a default palette and fade duration for transitions between palettes:

```yaml
palette:
  default: neon
  fade_seconds: 3.0
```

Palettes are defined in `palettes.yml`:

```yaml
palettes:
  neon:
    primary: [0, 220, 255]
    secondary: [255, 0, 200]
    accent: [255, 220, 0]
    highlight: [255, 255, 255]
    dim: [10, 10, 40]
```

Each palette has five colour channels used by effects.

### Backgrounds

Multiple backgrounds can be listed. They rotate every `interval` seconds (default 60, on the
minute) with a 1-second crossfade.
If `backgrounds` is omitted, the scene rotates through every procedural effect.

A background can be limited to a time window with `after` and/or `before`
(`"HH:MM"`, can wrap past midnight):

```yaml
backgrounds:
  - type: procedural
    tags: [calm]
    after: "21:00"
    before: "07:00"
```

#### Procedural effects (tag-based)

```yaml
backgrounds:
  - type: procedural
    tags: []          # empty = all effects
```

With tag filtering (OR logic -- any matching tag includes the effect):

```yaml
backgrounds:
  - type: procedural
    tags: [retro, game]
```

A tag-based background takes only `speed` and `palette` under `settings`. They
apply to every matching effect.

#### Procedural effects (explicit)

```yaml
backgrounds:
  - type: procedural
    settings:
      effect: plasma
      speed: 1.0
      palette: sunset
```

#### Available tags

`abstract`, `calm`, `dark`, `energetic`, `festive`, `game`, `geometric`,
`linear`, `liquid`, `nature`, `newyear`, `nostalgic`, `particle`, `retro`

Custom tags can be added via the [`effect_tags`](#custom-effect-tags) setting.

#### Available effects (46)

| Effect | Tags | Default palette |
|--------|------|-----------------|
| airwolf | energetic, game, nostalgic | sunset |
| asteroids | energetic, game, retro | neon |
| aurora | calm, dark, nature | neon |
| boids | calm, nature, particle | sunset |
| breakout | energetic, game, retro | neon |
| bubbles | calm, nature, particle | ocean |
| candles | calm, festive | sunset |
| cityscape | dark, energetic, nostalgic | neon |
| contraption | energetic, nostalgic | sunset |
| conveyor | linear, retro | neon |
| countdown | calm, newyear | neon |
| crackers | energetic, festive | sunset |
| encounters | calm, nostalgic, retro | neon |
| equalizer | energetic, retro | neon |
| fairylights | calm, festive | neon |
| fireplace | calm, festive, nostalgic | sunset |
| fireworks | energetic, newyear | neon |
| flappy | game, retro | neon |
| gradient | abstract, calm | ocean |
| lavalamp | abstract, calm, liquid | sunset |
| life | abstract, calm, geometric, retro | neon |
| lightning | dark, energetic, nature | neon |
| mandelbrot | abstract, geometric | sunset |
| matrix | dark, retro | forest |
| outrun | energetic, game, nostalgic, retro | sunset |
| plasma | abstract, calm | neon |
| polyhedrons | dark, geometric, particle | neon |
| presents | calm, festive | ocean |
| primes | calm, dark, geometric | neon |
| reaction | abstract, calm, nature | ocean |
| reeltoreel | calm, nostalgic, retro | sunset |
| rings | calm, liquid, nature | sunset |
| santa | calm, festive, nostalgic | ocean |
| scanlines | dark, retro | neon |
| slosh | calm, liquid | ocean |
| snow | calm, nature, particle | mono |
| snowballs | energetic, festive | ocean |
| snowflakes | calm, festive, nature | ocean |
| solar | calm, dark, nature | mono |
| starfield | calm, dark, particle | mono |
| strobe | geometric, linear, retro | mono |
| tetris | game, retro | neon |
| traffic | dark, energetic, linear | neon |
| trench | energetic, game, nostalgic, retro | mono |
| tunnel | abstract, energetic, retro | neon |
| waves | calm, nature | ocean |

#### Other background types

```yaml
# Static image
backgrounds:
  - type: image
    settings:
      path: assets/backgrounds/hero.png

# Slideshow (random images from a directory, scaled to the canvas)
backgrounds:
  - type: slideshow
    settings:
      path: assets/backgrounds
      interval: 60
      transition: fade       # fade | wipe | none
      transition_seconds: 1.5

# Animated GIF
backgrounds:
  - type: gif
    settings:
      path: assets/backgrounds/anim.gif
```

### Custom effect tags

The `effect_tags` setting lets you add your own tags to any effect. These
merge with the effect's built-in tags and are available everywhere tags
are used -- the HASS tag dropdown, tag-filtered rotation, and
`get_effects_by_tags` / `get_all_tags` APIs.

```yaml
effect_tags:
  plasma: [evening]
  rings: [evening]
  starfield: [evening]
  flappy: [fun, loud]
```

Selecting the `evening` tag from HASS then rotates only those three effects.

Tags specified in later settings files replace the per-effect list (they
are not concatenated):

```yaml
# settings.yml
effect_tags:
  plasma: [evening]

# settings.local.yml
effect_tags:
  plasma: [morning]    # result: [morning], not [evening, morning]
```

### Occasion tags

Some effects only suit certain times of year. List those tags in
`occasion_tags`, and each one gets an on/off switch in Home Assistant
(for example `switch.wideboy_occasion_festive`). The defaults are `festive`
(the Christmas effects) and `newyear` (fireworks and the New Year countdown):

```yaml
occasion_tags: [festive, newyear, halloween, winter]
```

The rule:

- An effect with **no** occasion tags always rotates.
- An effect **with** occasion tags rotates only while at least one of them is
  on. So with `snowflakes: [winter]` added via `effect_tags`, snowflakes
  (built-in `festive`) keeps showing in January if Winter is on, even with
  Festive off.

Occasions are applied before the `tag` select, so `tag: calm` with Festive off
rotates the calm effects without the Christmas ones. Other details:

- Selecting a tag whose effects are all switched off is rejected. Switching
  off the occasion the selected tag depends on resets the tag to `all`.
- A pinned **effect** still shows when its occasion is switched off; the
  switches only shape the automatic rotation.
- A change that would leave nothing to show is rejected. A scene whose only
  effects are switched off ignores the switches.
- Occasions start as `defaults.occasions` (default: all off), then retained
  MQTT state takes over. Drive the switches from an HA automation by date.

Tags listed in `occasion_tags` that no effect carries still get a switch;
removing a tag from the list leaves its old discovery entry in HA until you
delete the entity or clear
`homeassistant/switch/<device_id>/occasion_<tag>/config`.

### Widgets

Each widget has a `position: [x, y]` offset and an `anchor` the offset is measured from: `top-left` (default), `top-center`, `top-right`, `bottom-left`, `bottom-center` or `bottom-right`. With a `center` anchor the widget is centered horizontally and `x` shifts it from the center.

#### Clock

A flip clock: white Bebas Neue digits on dark split cards. When a digit changes, the old card's top half folds down over the new one, as on a mechanical flip clock. The colon breathes with the seconds, and the date (Montserrat ExtraBold, uppercase) sits underneath. Card width is worked out from `width`, so any `time_format` fits. Letters and digits get cards, `:` draws the colon and other characters leave a gap. All settings are optional:

```yaml
widgets:
  - type: clock
    position: [2, 0]
    anchor: top-right
    settings:
      time_format: "%H:%M"           # e.g. "%-I:%M" for 12-hour
      date_format: "%a %d %b"        # shown uppercase
      show_date: true
      font_time: fonts/bebas-neue.ttf
      font_date: fonts/montserrat-extrabold.ttf
      size_time: 58
      size_date: 15
      color_time: [240, 240, 240, 255]
      color_card: [0, 0, 0, 255]
      color_card_top: [10, 10, 10, 255]
      color_split: [0, 0, 0, 255]
      color_date: [255, 255, 255, 255]
      color_outline: [0, 0, 0, 255]  # date outline
      card_height: 46                # e.g. 60 with show_date: false
      margin: 2                      # above the cards and below the date
      card_gap: 2
      separator_width: 10
      radius: 3
      animation_seconds: 0.6         # flip and date fade
      width: 128
      height: 64
```

The clock's side of the display is set by `layout.clock_side` in settings (`right` by default). When it differs from the side the scene anchors the clock to, every widget's horizontal anchor is mirrored (`top-right` <-> `top-left`, keeping offsets). Center-anchored widgets, such as the default tile grid, stay centered:

```yaml
# settings.local.yml
layout:
  clock_side: left
```

#### Tile grid

```yaml
widgets:
  - type: tile_grid
    position: [0, 0]
    anchor: top-center
    settings:
      max_width: 512
      groups:
        - color: [255, 160, 0, 255]   # marker block in front of the group
          tiles:
            - entity_id: sensor.temperature
              icon: 0xF015          # FontAwesome codepoint
              visible_when: defined
              label_template: "{value}°"
        - color: [255, 0, 0, 255]
          tiles:
            - entity_id: binary_sensor.door
              icon: 0xF52A
              label: "Front"
              visible_when: "on"
              color_bg: [64, 0, 0, 255]
              color_icon_bg: [255, 0, 0, 255]
```

Each group lays its visible tiles out side by side, led by a small block in the group's colour. Groups fill a row left to right, up to `max_width`. A group that doesn't fit in what's left of a row moves whole to the next row, so a group is never split across rows unless it's wider than `max_width` on its own (it then wraps, repeating its marker on each row). Rows are aligned to the widget's anchor: centred for `-center` anchors, otherwise flush to the anchored side. A group with no visible tiles collapses, and the rest close up. Tiles fade and slide in and out, the other tiles glide into place, a tile flashes briefly when its displayed value changes, and a tile in its alert state pulses.

Group fields:

| Field | Description |
|-------|-------------|
| `tiles` | The group's tiles (see tile fields below) |
| `color` | Colour of the marker block in front of the group (default `[100, 100, 100, 255]`) |

Grid settings (alongside `groups`):

| Setting | Default | Description |
|---------|---------|-------------|
| `max_rows` | `3` | Most rows shown at once. Extra rows page through on a vertical carousel |
| `max_width` | `512` | Width in pixels at which rows wrap. 512 keeps a centred grid clear of the 128px clock |
| `marker_width` | `3` | Width of the coloured block in front of each group |
| `page_seconds` | `6.0` | Seconds between carousel pages of rows |
| `gap` | `1` | Pixels between tiles and between groups |
| `radius` | `3` | Corner radius of each tile |
| `animation_seconds` | `0.4` | Duration of the enter/exit and reflow animations |

Tile fields:

| Field | Description |
|-------|-------------|
| `entity_id` | Home Assistant entity (required) |
| `icon` | FontAwesome codepoint (hex) |
| `label` | Static label text |
| `label_template` | Format string: `{value}`, `{value:.1f}`, etc. Numeric labels draw their unit suffix in a smaller font on the same baseline. `days_until` tiles default to `3d` / `Today` / `2d ago`; a custom template gets `{value}` (signed days, negative when overdue) and `{days}` (absolute) |
| `label_attribute` | Take the label's `{value}` from this state key or entity attribute instead of the visibility value, e.g. `message` for a calendar event's title. On `days_until` tiles the template also gets `{days}` (days remaining) and `{until}` (signed). Missing attribute shows `N/A` |
| `visible_when` | Condition for showing the tile (see below) |
| `visible_attribute` | State key or entity attribute to check, e.g. `timestamp` for `days_until` (default `state`). Epoch numbers and ISO dates both work |
| `threshold` | Numeric threshold for `below`/`above`, or days of warning for `days_until` |
| `alert_below` | Alert (alert colours + pulse) when the numeric value is below this |
| `alert_above` | Alert (alert colours + pulse) when the numeric value is above this |
| `color_bg` | Background colour (default `[0, 0, 0, 150]`, translucent) |
| `color_icon_bg` | Icon background colour when condition is met |
| `color_bg_alert` | Background colour while in alert (`alert_below`/`alert_above` crossed, or an overdue `days_until` tile when alert colours are set). Alert tiles pulse |
| `color_icon_bg_alert` | Icon background colour while in alert |

Calendar entities expose their current or next event as attributes, so a `days_until` tile can show an upcoming event by name:

```yaml
- entity_id: calendar.birthdays
  icon: 0xF1FD
  visible_when: days_until
  visible_attribute: start_time   # when the event starts
  label_attribute: message        # event title
  label_template: "{value} ({days}d)"   # e.g. "Alice (5d)"
  threshold: 28
```

HA only exposes one event per calendar entity (the current or next one), so the tile shows the nearest event.

Visibility conditions:

| Condition | Shows when |
|-----------|-----------|
| `always` | Always visible |
| `defined` | State is not `unavailable`/`unknown` |
| `on` | State is `on`/`true`/`open` |
| `off` | State is `off`/`false`/`closed` |
| `below` | Numeric value < `threshold` |
| `above` | Numeric value > `threshold` |
| `days_until` | Date is within `threshold` days, or has passed. An overdue tile stays visible until the entity's date changes in HA |

### Home Assistant entities

List entities to subscribe to via WebSocket (auto-collected from tiles if omitted):

```yaml
homeassistant:
  entities:
    - sensor.temperature
    - binary_sensor.door
```

### Widget positioning

| Anchor | Position offset from |
|--------|---------------------|
| `top-left` (default) | Top-left corner |
| `top-center` | Top edge, centered (`x` shifts from center) |
| `top-right` | Top-right corner |
| `bottom-left` | Bottom-left corner |
| `bottom-center` | Bottom edge, centered (`x` shifts from center) |
| `bottom-right` | Bottom-right corner |

## MQTT / Home Assistant control

When MQTT is enabled, wideboy publishes Home Assistant discovery entities:

| Entity | Type | Control | Description |
|--------|------|---------|-------------|
| `light` | Light | `power`, `brightness` | Master on/off + background brightness (0-100%) |
| `fg_brightness` | Number | `fg_brightness` | Widget brightness (0-100%) |
| `speed` | Number | `speed` | Animation speed multiplier (0.1-5.0) |
| `interval` | Number | `interval` | Seconds between effect rotations (5-3600, default 60) |
| `shake` | Switch | `shake` | Screen shake on impacts (airwolf, breakout, contraption, conveyor, encounters, flappy, snowballs); off by default |
| `flash` | Switch | `flash` | Full-screen flashes (airwolf, breakout, contraption, encounters, equalizer, fairylights, lightning, presents, starfield); off by default, which keeps only local light |
| `scene` | Select | `scene` | Switch scene file |
| `effect` | Select | `effect` | Pin an effect from the scene, or `auto` to rotate |
| `tag` | Select | `tag` | Rotate only effects with this tag, or `all` |
| `occasion_<tag>` | Switch | `occasions` | One per [occasion tag](#occasion-tags): `ON` lets its effects rotate |
| `palette` | Select | `palette` | Palette for every effect, or `auto` for each effect's default |
| `active_effect` | Sensor | | The effect on screen right now (read-only) |
| `notify` | Notify | | Show a scrolling text banner for `notification.duration` seconds |

Topics are `{device_id}/{entity}/set` for commands and
`{device_id}/{entity}/state` for state (retained). Availability is
`{device_id}/status`. Discovery goes to
`{discovery_prefix}/{component}/{device_id}/{entity}/config`.

MQTT messages are queued and applied on the render thread between frames.
If the broker is unreachable, wideboy keeps running and retries in the background.

### Behaviour

- Selecting an **effect** pins rotation to that effect until `auto` is selected.
- Selecting a **tag** filters the rotation pool and resets **effect** to `auto`.
- **Occasion** switches hide effects whose occasion tags are all off; see
  [Occasion tags](#occasion-tags).
- **Palette** and **speed** apply to every effect in the scene and persist across rotation.
- Changing the **scene** rebuilds backgrounds and widgets, then re-applies occasions, tag,
  effect, palette and speed. Values the new scene can't use fall back to `all`/`auto`. The effect
  and tag option lists are republished for the new scene.
- Invalid values (unknown scene, effect, tag or palette) are rejected, logged, and the
  current state is republished so HA stays in sync.
- All state is restored from the broker on restart; see
  [Startup defaults and MQTT restore](#startup-defaults-and-mqtt-restore).

### Usage from Home Assistant

```yaml
# In an automation or script
action: notify.send_message
data:
  message: "Doorbell rang!"
target:
  entity_id: notify.wideboy_notify
```

Switch the festive effects on for the Christmas period:

```yaml
# Automation: runs daily, Festive on from 1 Dec to 6 Jan
triggers:
  - trigger: time
    at: "00:01:00"
  - trigger: homeassistant
    event: start
actions:
  - action: >-
      {% set d = now().month * 100 + now().day %}
      switch.turn_{{ 'on' if d >= 1201 or d <= 106 else 'off' }}
    target:
      entity_id: switch.wideboy_occasion_festive
```

The same for New Year, from 31 Dec to 1 Jan:

```yaml
# Automation: runs daily, New Year on from 31 Dec to 1 Jan
triggers:
  - trigger: time
    at: "00:01:00"
  - trigger: homeassistant
    event: start
actions:
  - action: >-
      {% set d = now().month * 100 + now().day %}
      switch.turn_{{ 'on' if d >= 1231 or d <= 101 else 'off' }}
    target:
      entity_id: switch.wideboy_occasion_newyear
```

The `countdown` effect reads the Pi's local clock, so set the Pi's timezone.
Rotation may not be on it at midnight, so pin it for the last few minutes of
the year and hand back to rotation once the celebration is over:

```yaml
# Automation: show the countdown from 23:55 on 31 Dec to 00:30 on 1 Jan
triggers:
  - trigger: time
    at: "23:55:00"
    id: start
  - trigger: time
    at: "00:30:00"
    id: stop
conditions:
  - condition: template
    value_template: >-
      {{ (now().month, now().day) in [(12, 31), (1, 1)] }}
actions:
  - action: select.select_option
    target:
      entity_id: select.wideboy_effect
    data:
      option: "{{ 'countdown' if trigger.id == 'start' else 'auto' }}"
```

Widgets draw on top of the background, so for an uncluttered view at midnight
switch to a scene without the tile grid.
