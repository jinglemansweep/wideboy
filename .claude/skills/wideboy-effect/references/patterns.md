# Effect patterns

Snippets taken from the reference effects. Paths are relative to
`src/wideboy/backgrounds/procedural/`. Shared helpers already in `_utils.py`:
`palette_array`, `sample_palette`, `compile_sprite`, `blit_sprite`, `ramp_lut`,
`periodic_noise`, `draw_line`, `draw_filled_wrapped_polygon`.

Some helpers are still local to one effect: `_draw_rotated`/`_compile_rgba` (crackers),
`_glow_kernel`/`_add_kernel` (santa) and `_box_blur` (snowflakes). If a second effect
needs one, **move it into `_utils.py`** rather than copying it, as airwolf did with
`compile_sprite`/`ramp_lut`/`periodic_noise`.

## Contents

1. Lazy init + dt clamp
2. Palette-tinted cached background
3. Seamless wrapping terrain
4. Baked parallax layers
5. Particle pool
6. Char-grid sprites
7. Rotated sprites
8. Glow stamps
9. Sub-pixel splat + half-res glow
10. Per-slot state machines
11. Flash and screen shake

## 1. Lazy init + dt clamp (all four)

```python
def __init__(self) -> None:
    self._w = 0
    self._h = 0
    self._last_t: float | None = None
    self._bg_key: tuple | None = None


def __call__(self, t, w, h, palette):
    if w != self._w or h != self._h:
        self._init(w, h)
    if self._last_t is None or t < self._last_t:
        dt = 1 / 30  # first frame or effect restarted
    else:
        dt = min(0.1, t - self._last_t)  # never step more than 100 ms
    self._last_t = t
    if dt > 0:
        self._step(dt)
    self._build_bg(palette)
    frame = self._bg.copy()
    ...
    return np.clip(frame, 0, 255).astype(np.uint8)
```

## 2. Palette-tinted cached background (`airwolf._build_sky`, `santa._build_sky`, `crackers._build_bg`)

```python
def _build_bg(self, palette: Palette) -> None:
    key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
    if key == self._bg_key:
        return
    self._bg_key = key
    h, w = self._h, self._w

    def mix(base, col) -> np.ndarray:  # fixed scene colour, 20% palette tint
        return np.array(base, dtype=np.float32) * 0.8 + np.array(col, dtype=np.float32) * 0.2

    top = mix((3, 5, 18), palette.dim)
    bottom = mix((44, 50, 96), palette.secondary)
    f = (np.arange(h, dtype=np.float32) / (h - 1))[:, None, None]
    self._bg = np.repeat(top * (1 - f) + bottom * f, w, axis=1).astype(np.float32)
```

Also compute palette-derived sprite and particle colours here (e.g. snowflakes
`_layer_cols`), so `__call__` never converts palette tuples per frame.

## 3. Seamless wrapping terrain (`airwolf._init`)

```python
L = w * 4  # world loop length
xs = np.arange(L, dtype=np.float32)
ridge = h * 0.74 + periodic_noise(
    rng, L, [(5, 3.0), (13, 2.0), (37, 1.0)]
)  # integer cycles => wraps
# Flat-topped features via min() of wrapped distance profiles:
d = np.abs((xs - c + L / 2) % L - L / 2)  # wrapped distance to feature centre c
far = np.minimum(far, top + np.maximum(0, d - half_width) * slope)
```

## 4. Baked parallax layers (`airwolf._bake_layers` / `_draw_terrain`)

```python
def pad(a):  # append the first w columns so any window [s, s+w) is contiguous
    return np.ascontiguousarray(np.concatenate([a, a[:, :w]], axis=1))


ys = np.arange(h, dtype=np.float32)[:, None]
depth = ys - height[None, :]  # >= 0 means inside the ground
mask = depth >= 0
tex = base_col * (1.0 - 0.5 * np.clip(depth / 10.0, 0, 1))[..., None]
tex[mask & (depth < 1)] = rim_col  # 1px sunlit rim
self._layers = [
    (0.15, pad(far_tex), pad(far_m)),
    (0.42, ...),
    (1.0, ...),
]  # (parallax mult, tex, mask)


def _draw_terrain(self, frame):
    for mult, tex, mask in self._layers:
        s0 = int(self._scroll * mult) % self._L
        np.copyto(frame, tex[:, s0 : s0 + self._w], where=mask[:, s0 : s0 + self._w, None])
```

Per-frame animated details on baked scenery (window glow, Christmas lights, chimney
smoke) are drawn separately on top, as in `santa._draw_village_lights`.

## 5. Particle pool (`airwolf`)

```python
_FIRE, _SMOKE, _SPARK = 0, 1, 2
_ADDITIVE = np.array([True, False, True])
_GRAVITY = np.array([-14.0, -9.0, 40.0], dtype=np.float32)  # px/s^2, negative = rises
_DRAG = np.array([2.6, 1.2, 1.0], dtype=np.float32)
_FIRE_RAMP = np.array([[30, 6, 2], [235, 90, 20], [255, 230, 120], [255, 255, 230]], np.float32)

# _init: fixed-size arrays p_x, p_y, p_vx, p_vy, p_life, p_max, p_kind, (p_size), cursor


def _emit(self, x, y, vx, vy, life, kind, size=1):
    n = len(np.atleast_1d(life))
    idx = (self._p_cursor + np.arange(n)) % self._MAX_PARTICLES  # ring buffer: oldest overwritten
    self._p_cursor = int((self._p_cursor + n) % self._MAX_PARTICLES)
    self._p_x[idx] = x
    self._p_y[idx] = y
    self._p_vx[idx] = vx
    self._p_vy[idx] = vy
    self._p_life[idx] = life
    self._p_max[idx] = life
    self._p_kind[idx] = kind


def _burst(self, x, y, n, kind, speed, life, vy_bias=0.0):
    ang = rng.uniform(0, math.tau, n)
    sp = rng.uniform(speed * 0.2, speed, n)
    self._emit(
        x,
        y,
        np.cos(ang) * sp,
        np.sin(ang) * sp * 0.7 + vy_bias,
        rng.uniform(life * 0.5, life, n),
        kind,
    )


def _update_particles(self, dt):
    alive = self._p_life > 0
    k = self._p_kind[alive]
    drag = 1.0 - np.minimum(1.0, _DRAG[k] * dt)
    self._p_vx[alive] *= drag
    self._p_vy[alive] = self._p_vy[alive] * drag + _GRAVITY[k] * dt
    self._p_x[alive] += (
        self._p_vx[alive] - self._speed
    ) * dt  # subtract scroll speed for world-space
    self._p_y[alive] += self._p_vy[alive] * dt
    self._p_life[alive] -= dt


def _draw_particles(self, frame, additive):
    sel = (self._p_life > 0) & (_ADDITIVE[self._p_kind] == additive)
    idx = np.flatnonzero(sel)
    a = self._p_life[idx] / self._p_max[idx]  # 1 = fresh, 0 = dead
    x = self._p_x[idx].astype(np.int32)
    y = self._p_y[idx].astype(np.int32)
    m = (x >= 0) & (x < w) & (y >= 0) & (y < h)
    if additive:
        np.add.at(frame, (y[m], x[m]), ramp_lut(_FIRE_RAMP, a[m]))
    else:
        A = (0.55 * a[m])[:, None]
        frame[y[m], x[m]] = frame[y[m], x[m]] * (1 - A) + col * A
```

Draw order: alpha particles (smoke) behind the actors, additive ones (fire, sparks) last.

## 6. Char-grid sprites (`_utils.compile_sprite` / `blit_sprite`)

```python
_HELI_ART = ["..111..", ".12221.", ...]  # "." (any unmapped char) is transparent
_HELI_COLORS = {"1": (34, 36, 44), "2": (58, 62, 74)}
_HELI_NOSE = (47, 8)  # named anchor points for muzzles, lights

# _init: pre-compile once; shear gives cheap pitch frames
self._heli = {
    p: compile_sprite(_HELI_ART, _HELI_COLORS, shear)
    for p, shear in ((-1, -0.06), (0, 0.0), (1, 0.07))
}
# draw: clipped, optional tint (e.g. hit flash / depth fade)
blit_sprite(frame, self._heli[self._pitch], int(x), int(y), tint=None)
```

Generate variants procedurally (crackers `_build_cracker`, santa `_build_village`) from a
seeded rng so you get variety without extra art.

## 7. Rotated sprites (`crackers._compile_rgba` / `_draw_rotated`)

Inverse-maps each screen pixel in the bounding box back into sprite space, so there are
no holes:

```python
img, alpha = _compile_rgba(art, colors)  # (hs, ws, 3) float, (hs, ws) bool
_draw_rotated(frame, img, alpha, pivot=(px, py), pos=(sx, sy), theta=angle)
```

Use it for tumbling objects (torn cracker halves, toys, debris chunks).

## 8. Glow stamps (`santa._glow_kernel` / `_add_kernel`)

```python
self._moon_glow = _glow_kernel(radius=12, color=(200, 210, 255), falloff=4.0)  # _init
_add_kernel(frame, self._moon_glow, cx, cy, scale=0.6 + 0.4 * flicker)  # per frame, clipped
```

Good for lamps, a glowing nose, window light and muzzle flashes.

## 9. Sub-pixel splat + half-res glow (`snowflakes._splat` / `__call__`)

For thousands of anti-aliased points (generated shapes, fine lines), use one bilinear
`np.bincount` into a buffer with a 1px border, so off-screen points need no masking:

```python
x0 = np.clip(np.floor(x), -1, w).astype(np.int64) + 1
y0 = np.clip(np.floor(y), -1, h).astype(np.int64) + 1
fx = np.clip(x + 1 - x0, 0, 1)
fy = np.clip(y + 1 - y0, 0, 1)
x1 = np.minimum(x0 + 1, w + 1)
y1 = np.minimum(y0 + 1, h + 1)
idx = np.concatenate([y0 * (w + 2) + x0, y0 * (w + 2) + x1, y1 * (w + 2) + x0, y1 * (w + 2) + x1])
wts = np.concatenate(
    [wt * (1 - fx) * (1 - fy), wt * fx * (1 - fy), wt * (1 - fx) * fy, wt * fx * fy]
)
acc = np.bincount(idx, wts, minlength=(h + 2) * (w + 2)).reshape(h + 2, w + 2)[1:-1, 1:-1]
intensity = 1 - np.exp(-1.4 * acc)  # soft saturation
half = acc.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
glow = np.repeat(np.repeat(_box_blur(_box_blur(half, 1), 1), 2, 0), 2, 1)
```

Mix several layers in one pass with `np.tensordot(stack, colours, axes=(0, 0))`.

## 10. Per-slot state machines (`crackers._step_slot`)

```python
slot = {"state": "wait", "timer": rng.uniform(0, 2.0), ...}   # staggered start per slot
# states: wait -> enter -> hold -> tug -> fly -> wait
slot["timer"] += dt if slot["state"] != "wait" else -dt       # wait counts down
if state == "hold" and slot["timer"] >= slot["hold"]:
    slot["state"], slot["timer"] = "tug", 0.0
...
if off_screen or slot["timer"] > 4.0:                          # always have a timeout
    slot["state"], slot["timer"] = "wait", rng.uniform(0.3, 1.6)
```

The same idea at world level is airwolf's cruise/attack `_CYCLE` and spawn timers
(`_ground_timer`, `_air_timer`), which keep the activity constant and bounded.

## 11. Flash and screen shake (`airwolf.__call__`)

```python
# on a beat (in _step / _explode):
self._flash = min(1.0, self._flash + 0.55)
self._shake = min(3.0, self._shake + 2.0)
# decay in _step:  self._flash *= exp(-dt * k) ... ; self._shake = max(0, self._shake - dt * k)
# in __call__ after all draw passes:
if self._flash > 0.02:
    frame += np.array([255, 190, 120], np.float32) * (self._flash * 0.3)
if self._shake > 0.3:
    amp = int(round(self._shake))
    frame = np.roll(frame, int(self._rng.randint(-amp, amp + 1)), axis=1)
```

Shockwave rings: store `[x, y, age]`, draw a circle of radius `age * speed` with fading
additive colour, and cull after about 0.5 s.
