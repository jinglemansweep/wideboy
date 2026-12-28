from __future__ import annotations

import math

import numpy as np

from ...render.palette import Palette
from ._base import Effect
from ._utils import box_blur

# name, AU, period (years), radius px at h=64, base colour, start angle, spin
_PLANETS = (
    ("mercury", 0.39, 0.241, 1.6, (165, 160, 155), 0.3, 0.4),
    ("venus", 0.72, 0.615, 2.6, (225, 200, 140), 1.7, -0.2),
    ("earth", 1.00, 1.000, 2.9, (60, 110, 200), 4.1, 1.5),
    ("mars", 1.52, 1.881, 2.1, (200, 95, 55), 2.5, 1.4),
    ("jupiter", 5.20, 11.86, 6.2, (205, 170, 125), 5.3, 3.0),
    ("saturn", 9.58, 29.46, 5.2, (220, 196, 140), 0.9, 2.6),
    ("uranus", 19.2, 84.01, 3.6, (150, 215, 220), 3.7, -1.8),
    ("neptune", 30.05, 164.8, 3.4, (70, 110, 215), 2.1, 1.9),
)
_MAX_AU = 33.0
_MERCURY_S = 9.0  # seconds per Mercury year
_PERIOD_EXP = 0.55  # compress periods so the outer planets visibly move
_TILT = 0.26  # orbit squash (sin of the viewing angle)


def _period(years: float) -> float:
    return _MERCURY_S * (years / 0.241) ** _PERIOD_EXP


class _SolarEffect(Effect):
    """An orrery: the Sun and its planets in perspective.

    Each planet is a shaded sphere lit from the Sun's side, so they wax and
    wane as they swing round, and one crossing in front of the Sun shows as a
    dark disc in transit. Jupiter's bands and red spot turn, Saturn wears its
    rings, Earth shows continents, ice and drifting cloud, and moons circle
    Earth and Jupiter. The Sun's surface boils under a slowly turning corona,
    flaring now and then. An asteroid belt drifts between Mars and Jupiter
    against the Milky Way, and every so often a comet swings round the Sun
    with its tails streaming away from it.
    """

    name = "solar"
    default_palette = "mono"
    tags = ("nature", "calm", "dark")

    _COMET_MIN = 22.0
    _COMET_MAX = 34.0
    _FLARE_MIN = 8.0
    _FLARE_MAX = 15.0
    _N_BELT = 420

    def __init__(self) -> None:
        self._w = 0
        self._h = 0
        self._last_t: float | None = None
        self._bg_key: tuple | None = None

    # ------------------------------------------------------------------ init

    def _init(self, w: int, h: int) -> None:
        self._w, self._h = w, h
        self._s = s = h / 64.0
        rng = np.random.RandomState(1984)
        self._rng = np.random.RandomState(7)
        self._cx, self._cy = w / 2.0, h / 2.0
        self._dscale = (w * 0.46) / math.sqrt(_MAX_AU)
        self._ry_max = h * 0.42
        self._sun_r = max(1.5, 6.0 * s)
        # Surface maps (lon x lat) for textures
        self._noise = self._smooth_noise(rng, 64, 32, 2)
        self._noise2 = self._smooth_noise(rng, 64, 32, 1)
        self._land = self._smooth_noise(rng, 64, 32, 3)
        self._belt_au = rng.uniform(2.2, 3.3, self._N_BELT).astype(np.float32)
        self._belt_th = rng.uniform(0, math.tau, self._N_BELT).astype(np.float32)
        self._belt_b = rng.uniform(0.25, 1.0, self._N_BELT).astype(np.float32)
        n = max(10, int(w * h * 0.004))
        self._star_y = rng.randint(0, h, n)
        self._star_x = rng.randint(0, w, n)
        self._star_b = rng.random_sample(n).astype(np.float32) ** 2
        self._star_ph = rng.uniform(0, math.tau, n).astype(np.float32)
        self._time = 0.0
        self._comet = None  # time since perihelion approach began
        self._next_comet = 10.0
        self._comet_w = 0.0
        self._flare = None  # [angle, t]
        self._next_flare = 4.0
        self._last_t = None
        self._bg_key = None

    @staticmethod
    def _smooth_noise(rng: np.random.RandomState, nw: int, nh: int, r: int) -> np.ndarray:
        a = rng.random_sample((nh, nw)).astype(np.float32)
        a = np.concatenate([a[:, -r * 2 :], a, a[:, : r * 2]], axis=1)  # wrap in longitude
        a = box_blur(box_blur(a, r), r)[:, r * 2 : r * 2 + nw]
        return (a - a.min()) / max(1e-6, float(np.ptp(a)))

    # ------------------------------------------------------------ geometry

    def _project(self, au: float | np.ndarray, th: float | np.ndarray) -> tuple:
        """Orbit radius (AU) and angle to screen x, y and depth (1 = nearest)."""
        rx = self._dscale * np.sqrt(au)
        ry = np.minimum(rx * _TILT, self._ry_max)
        return self._cx + rx * np.cos(th), self._cy + ry * np.sin(th), np.sin(th)

    # ------------------------------------------------------------ simulation

    def _step(self, dt: float) -> None:
        self._time += dt
        rng = self._rng
        self._next_flare -= dt
        if self._flare is None and self._next_flare <= 0:
            self._flare = [rng.uniform(0, math.tau), 0.0]
        if self._flare is not None:
            self._flare[1] += dt
            if self._flare[1] > 3.0:
                self._flare = None
                self._next_flare = rng.uniform(self._FLARE_MIN, self._FLARE_MAX)
        self._next_comet -= dt
        if self._comet is None and self._next_comet <= 0:
            self._comet = 0.0
            self._comet_w = rng.uniform(0, math.tau)
        if self._comet is not None:
            self._comet += dt
            if self._comet > 16.0:
                self._comet = None
                self._next_comet = rng.uniform(self._COMET_MIN, self._COMET_MAX)

    # --------------------------------------------------------------- palette

    def _build_bg(self, palette: Palette) -> None:
        key = (palette.dim, palette.primary, palette.secondary, palette.accent, palette.highlight)
        if key == self._bg_key:
            return
        self._bg_key = key
        h, w = self._h, self._w
        rng = np.random.RandomState(99)
        dim = np.array(palette.dim, dtype=np.float32)
        pri = np.array(palette.primary, dtype=np.float32)
        sec = np.array(palette.secondary, dtype=np.float32)
        acc = np.array(palette.accent, dtype=np.float32)
        hi = np.array(palette.highlight, dtype=np.float32)

        def mix(base, col, f=0.2) -> np.ndarray:
            return np.array(base, dtype=np.float32) * (1 - f) + col * f

        self._mix = mix
        X = np.arange(w, dtype=np.float32)[None, :]
        Y = np.arange(h, dtype=np.float32)[:, None]
        space = mix((3, 3, 8), dim, 0.4)
        bg = np.broadcast_to(space, (h, w, 3)).copy()
        # Milky Way: a faint dusty band across the sky
        band = np.exp(-((((Y - h * 0.5) - (X - w * 0.5) * 0.06) / (h * 0.28)) ** 2))
        dust = rng.random_sample((h // 2 + 1, w // 2 + 1)).astype(np.float32)
        dust = box_blur(box_blur(dust, 2), 2)
        dust = np.repeat(np.repeat(dust, 2, 0), 2, 1)[:h, :w]
        mw = band * (0.45 + 0.5 * (dust - dust.mean()) * 4) * 0.7
        bg += np.clip(mw, 0, None)[..., None] * mix((26, 22, 34), sec * 0.5 + pri * 0.5, 0.3)
        # Orbits as faint dotted ellipses
        orbit = mix((22, 24, 34), hi, 0.12)
        for _, au, *_ in _PLANETS:
            n = int(self._dscale * math.sqrt(au) * 2.2) + 8
            th = np.linspace(0, math.tau, n, endpoint=False)
            x, y, d = self._project(au, th)
            xi, yi = x.astype(np.int32), y.astype(np.int32)
            m = (xi >= 0) & (xi < w) & (yi >= 0) & (yi < h)
            f = (0.5 + 0.5 * d[m])[:, None]
            bg[yi[m], xi[m]] = np.maximum(bg[yi[m], xi[m]], orbit * (0.45 + 0.55 * f))
        self._bg = bg.astype(np.float32)
        self._star_col = mix((220, 225, 255), hi, 0.25)
        self._sun_hot = mix((255, 236, 170), acc * 0.4 + hi * 0.6, 0.2)
        self._sun_cool = mix((230, 110, 30), acc, 0.2)
        self._corona = mix((255, 170, 70), acc, 0.25)
        self._belt_col = mix((120, 110, 100), dim * 0.5 + hi * 0.5, 0.2)
        self._pcol = [mix(p[4], hi, 0.12) for p in _PLANETS]
        self._comet_col = mix((170, 220, 255), sec * 0.5 + hi * 0.5, 0.3)
        self._dust_col = mix((255, 230, 180), hi, 0.2)

    # ------------------------------------------------------------------ draw

    def __call__(self, t: float, w: int, h: int, palette: Palette) -> np.ndarray:
        if w != self._w or h != self._h:
            self._init(w, h)
        if self._last_t is None or t < self._last_t:
            dt = 1 / 30
        else:
            dt = min(0.1, t - self._last_t)
        self._last_t = t
        if dt > 0:
            self._step(dt)
        self._build_bg(palette)

        frame = self._bg.copy()
        tm = self._time
        # Twinkling stars
        tw = self._star_b * (0.6 + 0.4 * np.sin(tm * 1.7 + self._star_ph))
        frame[self._star_y, self._star_x] += tw[:, None] * self._star_col * 0.8

        self._draw_belt(frame)
        bodies = []
        for i, p in enumerate(_PLANETS):
            th = p[5] + tm * math.tau / _period(p[2])
            th = th % math.tau
            x, y, d = self._project(p[1], th)
            bodies.append((float(d), i, float(x), float(y), th))
        bodies.sort()
        self._draw_comet(frame, front=False)
        for d, i, x, y, th in bodies:
            if d < 0:
                self._draw_planet(frame, i, x, y, d, th)
        self._draw_sun(frame)
        for d, i, x, y, th in bodies:
            if d >= 0:
                self._draw_planet(frame, i, x, y, d, th)
        self._draw_comet(frame, front=True)
        np.clip(frame, 0, 255, out=frame)
        return frame.astype(np.uint8)

    # ------------------------------------------------------------------ bits

    def _draw_belt(self, frame: np.ndarray) -> None:
        h, w = self._h, self._w
        th = self._belt_th + self._time * math.tau / _period(4.6) * (2.8 / self._belt_au) ** 0.4
        x, y, d = self._project(self._belt_au, th)
        xi, yi = x.astype(np.int32), y.astype(np.int32)
        m = (xi >= 0) & (xi < w) & (yi >= 0) & (yi < h)
        wgt = (self._belt_b * (0.45 + 0.4 * d))[m].astype(np.float32)
        np.add.at(frame, (yi[m], xi[m]), wgt[:, None] * self._belt_col)

    def _sphere(self, r: float) -> tuple:
        R = int(math.ceil(r)) + 1
        o = np.arange(-R, R + 1, dtype=np.float32)
        dx, dy = o[None, :], o[:, None]
        dist = np.sqrt(dx * dx + dy * dy)
        a = np.clip(r - dist + 0.5, 0.0, 1.0)
        nx = np.clip(dx / r, -1, 1)
        ny = np.clip(dy / r, -1, 1)
        nz = np.sqrt(np.clip(1.0 - nx * nx - ny * ny, 0.0, 1.0))
        return R, a, nx, ny, nz

    def _composite(
        self, frame: np.ndarray, x: float, y: float, R: int, a: np.ndarray, col: np.ndarray
    ) -> None:
        h, w = self._h, self._w
        x0, y0 = int(round(x)) - R, int(round(y)) - R
        fx0, fy0 = max(0, x0), max(0, y0)
        fx1, fy1 = min(w, x0 + 2 * R + 1), min(h, y0 + 2 * R + 1)
        if fx1 <= fx0 or fy1 <= fy0:
            return
        sa = a[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0, None]
        sc = col[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0]
        reg = frame[fy0:fy1, fx0:fx1]
        reg += (sc - reg) * sa

    def _surface(self, i: int, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        """Albedo colour of planet i at the given longitude/latitude."""
        name = _PLANETS[i][0]
        base = self._pcol[i]
        li = ((lon / math.tau) % 1.0 * 63).astype(np.int32)
        la = np.clip((lat / math.pi + 0.5) * 31, 0, 31).astype(np.int32)
        n = self._noise[la, li]
        if name == "earth":
            land = self._land[la, li] > 0.55
            col = np.where(land[..., None], np.array((70, 130, 60), np.float32), base)
            cl = np.take(self._noise2.ravel(), la * 64 + (li + int(self._time * 6)) % 64)
            cloud = np.clip((cl - 0.5) * 3, 0, 1)
            ice = np.abs(lat) > 1.15
            col = np.where(ice[..., None], 235.0, col)
            return col + (240.0 - col) * cloud[..., None] * 0.8
        if name in ("jupiter", "saturn"):
            k = 11.0 if name == "jupiter" else 8.0
            band = np.sin(lat * k + 0.6 * np.sin(lat * 23 + n * 2))
            col = base * (0.85 + 0.2 * band[..., None]) + (n[..., None] - 0.5) * 20
            if name == "jupiter":
                dl = (lon - 1.0 + math.pi) % math.tau - math.pi
                spot = np.exp(-((dl / 0.35) ** 2) - ((lat + 0.38) / 0.13) ** 2)
                col = col + (np.array((200, 80, 50), np.float32) - col) * spot[..., None] * 0.8
            return col
        if name == "mars":
            col = base * (0.75 + 0.45 * n[..., None])
            return np.where((np.abs(lat) > 1.25)[..., None], 230.0, col)
        if name == "neptune":
            dl = (lon + math.pi) % math.tau - math.pi
            spot = np.exp(-((dl / 0.4) ** 2) - ((lat + 0.3) / 0.15) ** 2)
            return base * (0.92 + 0.12 * np.sin(lat * 5))[..., None] * (1 - 0.35 * spot[..., None])
        return base * (0.8 + 0.35 * n[..., None])

    def _draw_planet(
        self, frame: np.ndarray, i: int, x: float, y: float, d: float, th: float
    ) -> None:
        s = self._s
        name, _au, _p, rad, _c, _t0, spin = _PLANETS[i]
        r = max(0.8, rad * s * (1.0 + 0.22 * d))
        R, a, nx, ny, nz = self._sphere(r)
        # Light comes from the Sun: in orbit-plane coordinates the Sun lies
        # back along the orbit radius, tilted towards the viewer by depth
        lx, lz = -math.cos(th), -math.sin(th)
        # (with a fill light, so near-side planets aren't just their night side)
        lam = np.clip(0.9 * nx * lx + nz * (0.62 + 0.3 * lz), 0.0, 1.0) ** 0.8
        lon = np.arctan2(nx, np.maximum(nz, 1e-3)) + self._time * spin
        lat = np.arcsin(ny)
        col = self._surface(i, lon, lat) * (0.1 + 0.9 * lam)[..., None]
        if name == "saturn":
            self._draw_ring(frame, x, y, r, back=True, lit=lx)
        if name == "uranus":
            self._draw_ring(frame, x, y, r * 0.75, back=True, lit=lx, faint=True)
        self._composite(frame, x, y, R, a, col)
        if name == "saturn":
            self._draw_ring(frame, x, y, r, back=False, lit=lx)
        if name == "uranus":
            self._draw_ring(frame, x, y, r * 0.75, back=False, lit=lx, faint=True)
        if name == "earth":
            self._draw_moons(frame, x, y, r, ((2.6, 4.0),), th)
        if name == "jupiter":
            self._draw_moons(frame, x, y, r, ((1.7, 1.8), (2.3, 3.6), (3.1, 7.2), (4.2, 16.8)), th)

    def _draw_ring(
        self,
        frame: np.ndarray,
        x: float,
        y: float,
        r: float,
        back: bool,
        lit: float,
        faint: bool = False,
    ) -> None:
        h, w = self._h, self._w
        n = int(r * 40)
        ang = np.linspace(0, math.tau, n, endpoint=False)
        if back:
            ang = ang[np.sin(ang) < 0]
        else:
            ang = ang[np.sin(ang) >= 0]
        col = self._pcol[5] * (0.2 if faint else 1.0)
        rr = np.array((1.5, 1.8, 2.15), dtype=np.float32)[:, None]
        b = np.array((0.55, 0.85, 0.6), dtype=np.float32)[:, None]
        ca, sa = np.cos(ang)[None, :], np.sin(ang)[None, :]
        px = (x + ca * r * rr).ravel()
        py = (y + sa * r * rr * 0.32).ravel()
        shade = (b * (0.55 + 0.45 * np.clip(ca * lit + 0.4, 0, 1))).ravel()
        xi, yi = px.astype(np.int32), py.astype(np.int32)
        m = (xi >= 0) & (xi < w) & (yi >= 0) & (yi < h)
        frame[yi[m], xi[m]] = np.maximum(frame[yi[m], xi[m]], col * shade[m][:, None])

    def _draw_moons(
        self, frame: np.ndarray, x: float, y: float, r: float, moons: tuple, th: float
    ) -> None:
        h, w = self._h, self._w
        for k, (dist, per) in enumerate(moons):
            a = self._time * math.tau / per + k * 1.7
            mx = x + math.cos(a) * r * dist
            my = y + math.sin(a) * r * dist * 0.3
            xi, yi = int(round(mx)), int(round(my))
            if 0 <= xi < w and 0 <= yi < h:
                b = 150.0 + 70.0 * max(0.0, -math.cos(a - th + math.pi))
                frame[yi, xi] = np.maximum(frame[yi, xi], b)

    def _draw_sun(self, frame: np.ndarray) -> None:
        h, w = self._h, self._w
        r = self._sun_r
        tm = self._time
        G = int(math.ceil(r * 4.2))
        o = np.arange(-G, G + 1, dtype=np.float32)
        dx, dy = o[None, :], o[:, None]
        dist = np.sqrt(dx * dx + dy * dy) + 1e-3
        phi = np.arctan2(dy, dx)
        # Corona: streamers that slowly turn, plus a flare when one fires
        streak = 1.0 + 0.45 * np.sin(phi * 3 + tm * 0.12) * np.sin(phi * 5 - tm * 0.07 + 1.3)
        if self._flare is not None:
            fa, ft = self._flare
            env = math.sin(math.pi * min(1.0, ft / 3.0))
            da = (phi - fa + math.pi) % math.tau - math.pi
            streak = streak + 2.2 * env * np.exp(-((da / 0.28) ** 2))
        glow = np.exp(-(dist - r) / (r * 0.9)) * (dist > r * 0.9) * streak
        glow = np.clip(glow, 0, 3)
        # Disc: limb darkening and boiling granulation
        nz = np.sqrt(np.clip(1.0 - (dist / r) ** 2, 0, 1))
        a = np.clip(r - dist + 0.5, 0, 1)
        li = ((np.arctan2(dx, np.maximum(nz * r, 1e-3)) / math.tau + tm * 0.01) % 1.0 * 63).astype(
            np.int32
        )
        la = np.clip((dy / r * 0.5 + 0.5) * 31, 0, 31).astype(np.int32)
        gran = (
            self._noise[la, li] * 0.6
            + np.take(self._noise2.ravel(), la * 64 + (li + int(tm * 3)) % 64) * 0.4
        )
        limb = 0.45 + 0.55 * nz**0.5
        heat = np.clip(limb * (0.75 + 0.4 * gran), 0, 1.15)[..., None]
        disc = self._sun_cool + (self._sun_hot - self._sun_cool) * heat
        cx, cy = int(round(self._cx)), int(round(self._cy))
        x0, y0 = cx - G, cy - G
        fx0, fy0 = max(0, x0), max(0, y0)
        fx1, fy1 = min(w, x0 + 2 * G + 1), min(h, y0 + 2 * G + 1)
        if fx1 <= fx0 or fy1 <= fy0:
            return
        sl = (slice(fy0 - y0, fy1 - y0), slice(fx0 - x0, fx1 - x0))
        reg = frame[fy0:fy1, fx0:fx1]
        reg += glow[sl][..., None] * self._corona * 0.5
        sa = a[sl][..., None]
        reg += (disc[sl] - reg) * sa

    def _draw_comet(self, frame: np.ndarray, front: bool) -> None:
        if self._comet is None:
            return
        h, w, s = self._h, self._w, self._s
        # A long ellipse with the Sun at one focus, passing perihelion mid-way
        e = 0.93
        q = 0.9  # AU at perihelion
        a_ = q / (1 - e)
        M = (self._comet - 8.0) * 0.022  # mean anomaly, 0 at perihelion
        E = M
        for _ in range(8):
            E = E - (E - e * math.sin(E) - M) / (1 - e * math.cos(E))
        xo = a_ * (math.cos(E) - e)
        zo = a_ * math.sqrt(1 - e * e) * math.sin(E)
        rot = self._comet_w
        X = xo * math.cos(rot) - zo * math.sin(rot)
        Z = xo * math.sin(rot) + zo * math.cos(rot)
        rau = math.hypot(X, Z)
        th = math.atan2(Z, X)
        x, y, d = self._project(rau, th)
        x, y, d = float(x), float(y), float(d)
        if (d >= 0) != front:
            return
        bright = min(1.8, 1.6 / max(0.3, rau) ** 0.6)
        # Tails point away from the Sun
        vx, vy = x - self._cx, y - self._cy
        L = math.hypot(vx, vy) + 1e-3
        ux, uy = vx / L, vy / L
        n = 180
        rng = np.random.RandomState(int(self._time * 30) % 997)
        k = rng.random_sample(n).astype(np.float32) ** 1.6
        tail = (40.0 * s * bright) * k
        spread = (rng.normal(0, 1, n) * (0.6 + k * 4.0 * s)).astype(np.float32)
        px = x + ux * tail - uy * spread
        py = y + uy * tail * 0.6 + ux * spread * 0.4
        xi, yi = px.astype(np.int32), py.astype(np.int32)
        m = (xi >= 0) & (xi < w) & (yi >= 0) & (yi < h)
        wt = ((1.0 - k) * 40.0 * bright)[m]
        np.add.at(
            frame,
            (yi[m], xi[m]),
            (wt[:, None] * (self._comet_col / 255.0) * 2.0).astype(np.float32),
        )
        hx, hy = int(round(x)), int(round(y))
        for ddx, ddy, b in ((0, 0, 1.0), (1, 0, 0.4), (-1, 0, 0.4), (0, 1, 0.4), (0, -1, 0.4)):
            xx, yy = hx + ddx, hy + ddy
            if 0 <= xx < w and 0 <= yy < h:
                frame[yy, xx] += self._dust_col * b * bright * 1.4


solar = _SolarEffect()
