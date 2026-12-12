import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from datetime import datetime, timedelta  # noqa: E402

import pygame  # noqa: E402
import pytest  # noqa: E402

from wideboy.widgets.clock import ClockWidget, _card_face  # noqa: E402


@pytest.fixture(autouse=True, scope="module")
def _pygame():
    pygame.init()
    pygame.display.set_mode((1, 1))
    yield
    pygame.quit()


def _clock(start: datetime, **settings) -> tuple[ClockWidget, list[datetime]]:
    t = [start]
    clock = ClockWidget(settings=settings or None)
    clock._now = lambda: t[0]
    clock.update(0.0)
    return clock, t


def _tick(clock: ClockWidget, t: list[datetime], seconds: float, dt: float = 1 / 30) -> None:
    for _ in range(int(round(seconds / dt))):
        t[0] += timedelta(seconds=dt)
        clock.update(dt)


def _render(clock: ClockWidget) -> pygame.Surface:
    surface = pygame.Surface((128, 64), pygame.SRCALPHA)
    clock.render(surface)
    return surface


def test_content_size_is_fixed_box():
    assert ClockWidget().content_size == (128, 64)
    assert ClockWidget(settings={"width": 100, "height": 40}).content_size == (100, 40)


@pytest.mark.parametrize("show_date", [True, False])
def test_renders(show_date):
    clock, _ = _clock(datetime(2026, 12, 12, 14, 19, 30), show_date=show_date)
    assert _render(clock).get_bounding_rect().width > 0


def test_cards_fit_width():
    clock, _ = _clock(datetime(2026, 12, 12, 14, 19, 30))
    s = clock._merged
    cw = clock._card_width()
    row = 4 * cw + s["separator_width"] + 2 * s["card_gap"]
    assert row <= s["width"]
    assert cw > 20


def test_first_frame_does_not_animate():
    clock, _ = _clock(datetime(2026, 12, 12, 14, 19, 30))
    assert not clock.animating
    assert clock.time_text == "14:19"


def test_minute_change_flips_only_changed_digits_then_settles():
    clock, t = _clock(datetime(2026, 12, 12, 14, 19, 59, 950000))
    _tick(clock, t, 0.1)
    assert clock.time_text == "14:20"
    assert [s.flipping for s in clock._slots] == [False, False, False, True, True]

    # Render through both halves of the flip.
    duration = clock._merged["animation_seconds"]
    for _ in range(4):
        _render(clock)
        _tick(clock, t, duration / 4)
    _tick(clock, t, 0.1)
    assert not clock.animating


def test_layout_change_does_not_animate():
    clock, _ = _clock(datetime(2026, 12, 12, 9, 59, 30), time_format="%-I:%M")
    assert clock.time_text == "9:59"
    clock._now = lambda: datetime(2026, 12, 12, 10, 0, 0)
    clock.update(1 / 30)
    assert clock.time_text == "10:00"
    assert not any(s.flipping for s in clock._slots)


def test_date_change_fades_in():
    clock, t = _clock(datetime(2026, 12, 12, 23, 59, 59, 950000))
    _tick(clock, t, 0.1)
    assert clock._date_fade < 1.0
    _render(clock)
    _tick(clock, t, 1.0)
    assert clock._date_fade == 1.0


def test_card_faces_are_cached():
    clock, _ = _clock(datetime(2026, 12, 12, 14, 19, 30))
    _render(clock)
    misses = _card_face.cache_info().misses
    clock.update(0.0)
    _render(clock)
    assert _card_face.cache_info().misses == misses
