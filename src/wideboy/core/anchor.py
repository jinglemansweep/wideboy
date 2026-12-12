from __future__ import annotations


def resolve_position(
    position: tuple[int, int],
    anchor: str,
    canvas_width: int,
    canvas_height: int,
    content_width: int = 0,
    content_height: int = 0,
) -> tuple[int, int]:
    """Turn an anchor-relative offset into a top-left canvas position."""
    x, y = position
    vertical, _, horizontal = anchor.partition("-")
    match horizontal:
        case "right":
            x = canvas_width - x - content_width
        case "center":
            x = (canvas_width - content_width) // 2 + x
    if vertical == "bottom":
        y = canvas_height - y - content_height
    return (x, y)
