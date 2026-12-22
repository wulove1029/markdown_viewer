"""PDF reading-ruler geometry, matching the Markdown preview ruler."""

from __future__ import annotations


def _finite(value: object, fallback: float) -> float:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback
    if number != number or number in (float("inf"), float("-inf")):
        return fallback
    return number


def ruler_geometry(
    pointer_y: float, line_height: float, viewport_height: float
) -> tuple[float, float]:
    """Return ``(top, height)`` for a band centred on *pointer_y*."""
    height = _finite(line_height, 28.0)
    viewport = _finite(viewport_height, 0.0)
    y = _finite(pointer_y, 0.0)
    if height < 12.0:
        height = 12.0
    if height > 80.0:
        height = 80.0
    if viewport < height:
        viewport = height
    top = y - height / 2.0
    if top < 0.0:
        top = 0.0
    if top > viewport - height:
        top = viewport - height
    return (top, height)


def step_ruler(
    top: float,
    direction: int,
    line_height: float,
    viewport_height: float,
    height: float | None = None,
) -> tuple[float, float]:
    band = _finite(height if height is not None else line_height, 28.0) or 28.0
    step = _finite(line_height, band) or band
    delta = (-1 if int(direction) < 0 else 1) * step
    center = _finite(top, 0.0) + band / 2.0 + delta
    return ruler_geometry(center, band, viewport_height)
