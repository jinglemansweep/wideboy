import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from wideboy.widgets.tile_grid import (  # noqa: E402
    TILE_HEIGHT,
    Tile,
    TileGridWidget,
    TileGroup,
    split_value_units,
)


@pytest.fixture(autouse=True, scope="module")
def _pygame():
    pygame.init()
    pygame.display.set_mode((1, 1))
    yield
    pygame.quit()


def _settle(grid, seconds=3.0, dt=1 / 30):
    for _ in range(int(seconds / dt)):
        grid.update(dt)


def _grid(groups, **kw):
    grid = TileGridWidget(groups=[TileGroup(tiles) for tiles in groups], **kw)
    grid.set_anchor("top-center", (0, 0), 768, 64)
    return grid


def test_split_value_units():
    assert split_value_units("420W") == ("420", "W")
    assert split_value_units("20°") == ("20", "°")
    assert split_value_units("4.5m/s") == ("4.5", "m/s")
    assert split_value_units("3") == ("3", "")
    assert split_value_units("Front") == ("Front", "")
    assert split_value_units("N/A") == ("N/A", "")


def test_hidden_group_takes_no_width():
    hidden = [Tile("binary_sensor.bin", label="Bin", visible_when="on")]
    shown = [Tile("sensor.temp", label="Temp")]
    solo = _grid([shown])
    pair = _grid([hidden, shown])
    pair.set_state({"binary_sensor.bin": {"state": "off"}})
    _settle(solo)
    _settle(pair)
    assert pair.content_size == solo.content_size
    assert pair.content_size[0] > 0


def test_tile_width_tracks_label():
    short = _grid([[Tile("a", label="Hi", icon=0xF015)]])
    long = _grid([[Tile("a", label="A much longer label", icon=0xF015)]])
    _settle(short)
    _settle(long)
    assert short.content_size[0] < long.content_size[0] < 768


def test_recenters_when_width_changes():
    grid = _grid([[Tile("a", label="Alpha")], [Tile("b", label="Beta", visible_when="on")]])
    grid.set_state({"b": {"state": "off"}})
    _settle(grid)
    w1 = grid.content_size[0]
    assert grid.position == ((768 - w1) // 2, 0)
    grid.set_state({"b": {"state": "on"}})
    _settle(grid)
    w2 = grid.content_size[0]
    assert w2 > w1
    assert grid.position == ((768 - w2) // 2, 0)


ROW_H = TILE_HEIGHT + 1


def _rows(grid):
    return sorted({grid._anims[t].y for g in grid._groups for t in g.present})


def test_groups_share_a_row():
    grid = _grid([[Tile("a", label="A"), Tile("b", label="B")], [Tile("c", label="C")]])
    _settle(grid)
    assert grid.content_size[1] == TILE_HEIGHT
    assert _rows(grid) == [0.0]


def test_group_moves_whole_to_next_row():
    first = [Tile("a", label="Alpha"), Tile("b", label="Beta")]
    second = [Tile("c", label="Gamma"), Tile("d", label="Delta")]
    grid = _grid([first, second], max_width=120)
    _settle(grid)
    assert {grid._anims[t].y for t in first} == {0.0}
    assert {grid._anims[t].y for t in second} == {float(ROW_H)}
    assert grid.content_size[1] == 2 * TILE_HEIGHT + 1
    assert grid.content_size[0] <= 120


def test_oversized_group_wraps_its_own_tiles():
    tiles = [Tile(f"s{i}", label=f"Tile {i}") for i in range(4)]
    grid = _grid([tiles], max_width=100)
    _settle(grid)
    assert len(_rows(grid)) > 1
    assert grid.content_size[0] <= 100
    assert len(grid._groups[0].markers) == len(_rows(grid))


def test_max_rows_caps_height_and_pages():
    groups = [[Tile(f"s{i}", label=f"Tile {i}")] for i in range(5)]
    grid = _grid(groups, max_rows=3, max_width=60, page_seconds=2.0, gap=1)
    _settle(grid, seconds=1.0)
    assert grid._rows == 5
    assert grid.content_size[1] == 3 * TILE_HEIGHT + 2
    assert grid._scroll_target == 0
    _settle(grid, seconds=1.5)
    assert grid._scroll_target == 3 * ROW_H


def test_hidden_group_has_no_marker():
    grid = _grid([[Tile("b", label="Bin", visible_when="on")], [Tile("t", label="Temp")]])
    grid.set_state({"b": {"state": "off"}})
    _settle(grid)
    assert grid._groups[0].markers == []
    assert grid._groups[1].markers


def test_settles_and_stops_redrawing():
    grid = _grid([[Tile("a", label="A")], [Tile("b", label_template="{value}W")]])
    grid.set_state({"b": {"state": "420"}})
    _settle(grid)
    target = pygame.Surface((768, 64), pygame.SRCALPHA)
    grid.render(target)
    grid.update(1 / 30)
    assert grid._dirty is False


def test_value_change_flashes_then_settles():
    grid = _grid([[Tile("b", label_template="{value}W")]])
    grid.set_state({"b": {"state": "420"}})
    _settle(grid)
    tile = grid.groups[0].tiles[0]
    assert grid._anims[tile].flash == 0.0
    grid.set_state({"b": {"state": "500"}})
    grid.update(1 / 30)
    assert grid._anims[tile].flash > 0.0
    _settle(grid)
    assert grid._anims[tile].flash == 0.0


def test_alert_tile_pulses():
    tile = Tile(
        "p",
        label_template="{value}W",
        visible_when="defined",
        alert_above=1000,
        color_bg_alert=(64, 0, 0, 255),
    )
    grid = _grid([[tile]])
    grid.set_state({"p": {"state": "400"}})
    _settle(grid)
    assert grid._anims[tile].alert is False
    grid.render(pygame.Surface((768, 64), pygame.SRCALPHA))
    grid.update(1 / 30)
    assert grid._dirty is False

    grid.set_state({"p": {"state": "1500"}})
    _settle(grid)
    assert grid._anims[tile].alert is True
    grid.render(pygame.Surface((768, 64), pygame.SRCALPHA))
    grid.update(1 / 30)
    assert grid._dirty is True  # pulse keeps it redrawing


def _ts(days_from_today, hour=12):
    from datetime import date, datetime, time, timedelta

    d = date.today() + timedelta(days=days_from_today)
    return str(datetime.combine(d, time(hour)).timestamp())


def _dog_tile(**kw):
    return Tile(
        "input_datetime.flea",
        visible_when="days_until",
        visible_attribute="timestamp",
        threshold=7,
        **kw,
    )


def test_days_until_visibility_window():
    tile = _dog_tile()
    assert not tile.is_visible(_ts(8))
    assert tile.is_visible(_ts(7))
    assert tile.is_visible(_ts(0))
    assert tile.is_visible(_ts(-30))  # overdue stays until HA moves the date
    assert tile.is_visible("2000-01-01")  # ISO state works too
    assert not tile.is_visible(None)


def test_days_until_labels():
    tile = _dog_tile()
    assert tile.label_text(_ts(3)) == "3d"
    assert tile.label_text(_ts(0, hour=23)) == "Today"
    assert tile.label_text(_ts(-2)) == "2d ago"
    custom = _dog_tile(label_template="{value:+d}")
    assert custom.label_text(_ts(-2)) == "-2"


def test_days_until_overdue_alerts():
    tile = _dog_tile(color_bg_alert=(64, 0, 0, 255))
    assert not tile.is_alert(_ts(2))
    assert tile.is_alert(_ts(-1))
    assert not _dog_tile().is_alert(_ts(-1))


def test_attribute_read_from_ha_attributes():
    grid = _grid([[_dog_tile()]])
    grid.set_state(
        {"input_datetime.flea": {"state": "x", "attributes": {"timestamp": float(_ts(2))}}}
    )
    _settle(grid)
    assert grid._anims[grid.groups[0].tiles[0]].visible
    assert grid.content_size[0] > 0


def test_alert_below_separate_from_visibility():
    tile = Tile("dl", visible_when="below", threshold=200, alert_below=100)
    assert not tile.is_visible("250")
    assert tile.is_visible("150") and not tile.is_alert("150")
    assert tile.is_visible("80") and tile.is_alert("80")
    assert not tile.is_alert("unavailable")


def test_every_group_draws_its_marker():
    groups = [
        TileGroup([Tile("a", label="A")], color=(255, 0, 0, 255)),
        TileGroup([Tile("b", label="B")], color=(0, 255, 0, 255)),
    ]
    grid = TileGridWidget(groups=groups)
    _settle(grid)
    surface = pygame.Surface(grid.content_size, pygame.SRCALPHA)
    grid._render(surface)
    for gi, color in ((0, (255, 0, 0)), (1, (0, 255, 0))):
        m = grid._groups[gi].markers[0]
        x = int(m.x) - grid._origin + 1
        assert tuple(surface.get_at((x, TILE_HEIGHT // 2)))[:3] == color


def _calendar_start(days):
    from datetime import date, timedelta

    when = date.today() + timedelta(days=days)
    return f"{when.isoformat()} 00:00:00"


def _birthday_tile(**kw):
    return Tile(
        "calendar.birthdays",
        visible_when="days_until",
        visible_attribute="start_time",
        label_attribute="message",
        threshold=28,
        **kw,
    )


def test_calendar_event_window():
    tile = _birthday_tile()
    assert tile.is_visible(_calendar_start(10))
    assert tile.is_visible(_calendar_start(28))
    assert not tile.is_visible(_calendar_start(29))


def test_label_from_attribute():
    tile = _birthday_tile()
    assert tile.label_text(_calendar_start(5), "Alice") == "Alice"
    assert tile.label_text(_calendar_start(5), None) == "N/A"
    days = _birthday_tile(label_template="{value} ({days}d)")
    assert days.label_text(_calendar_start(5), "Alice") == "Alice (5d)"
    assert days.label_text(_calendar_start(0), "Alice") == "Alice (0d)"


def test_calendar_tile_shows_event_title():
    tile = _birthday_tile(label_template="{value} ({days}d)")
    grid = _grid([[tile]])
    grid.set_state(
        {
            "calendar.birthdays": {
                "state": "off",
                "attributes": {"message": "Alice", "start_time": _calendar_start(3)},
            }
        }
    )
    _settle(grid)
    assert grid._anims[tile].visible
    assert grid._anims[tile].text == "Alice (3d)"
