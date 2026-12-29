"""Countdown effect: wall-clock phases and rendering in each phase."""

from __future__ import annotations

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from datetime import datetime

import numpy as np
import pytest

from wideboy.backgrounds.procedural.countdown import (
    CELEBRATE,
    COUNT,
    FINAL,
    MINUTE,
    count_text,
    countdown,
    countdown_state,
)
from wideboy.render.palette import Palette


def _ts(iso: str) -> float:
    return datetime.fromisoformat(iso).timestamp()


def test_days_left():
    phase, left, year = countdown_state(_ts("2026-12-29T12:00:00"))
    assert (phase, year) == (COUNT, 2027)
    assert left == 2.5 * 86400
    assert count_text(left) == "2 DAYS 12:00:00"


def test_last_day_and_rounding_up():
    _, left, _ = countdown_state(_ts("2026-12-31T22:58:59.5"))
    assert count_text(left) == "01:01:01"
    assert count_text(86400 + 5) == "1 DAY 00:00:05"


def test_last_minute_and_final_seconds():
    assert countdown_state(_ts("2026-12-31T23:59:00"))[0] == MINUTE
    assert countdown_state(_ts("2026-12-31T23:59:49"))[0] == MINUTE
    phase, left, year = countdown_state(_ts("2026-12-31T23:59:50"))
    assert (phase, left, year) == (FINAL, 10, 2027)


def test_celebrate_for_the_first_hour():
    phase, since, year = countdown_state(_ts("2027-01-01T00:00:00"))
    assert (phase, since, year) == (CELEBRATE, 0, 2027)
    assert countdown_state(_ts("2027-01-01T00:59:59"))[0] == CELEBRATE


def test_counts_to_next_year_after_celebrating():
    phase, _, year = countdown_state(_ts("2027-01-01T01:00:00"))
    assert (phase, year) == (COUNT, 2028)


@pytest.fixture
def clock():
    """Drive the countdown's wall clock; restores the real one afterwards."""
    state = {"start": 0.0, "t": 0.0}
    countdown.now = lambda: state["start"] + state["t"]
    yield state
    del countdown.now


@pytest.mark.parametrize(
    "start",
    ["2026-12-29T12:00:00", "2026-12-31T23:59:30", "2026-12-31T23:59:58.5", "2027-01-01T00:10:00"],
)
def test_renders_through_each_phase(clock, start):
    clock["start"] = _ts(start)
    palette = Palette()
    countdown._w = 0  # fresh state
    for _ in range(90):  # 3 s, crossing midnight from 23:59:58.5
        frame = countdown(clock["t"], 768, 64, palette)
        assert frame.shape == (64, 768, 3)
        assert frame.dtype == np.uint8
        clock["t"] += 1 / 30
    assert frame.max() > 200  # the text is lit
