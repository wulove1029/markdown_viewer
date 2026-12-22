"""PDF night-mode colour remapping.

``remap_rgb`` is the canonical pixel rule used by tests and by ``recolor_image``.
Paint-time composition in the viewer is the immediate preview while a worker
produces the exact remapped raster, including the preserve-image modes.
"""

from __future__ import annotations

NIGHT_MODES = (
    "off",
    "inverted",
    "warm",
    "inverted_preserve",
    "warm_preserve",
)

# Saturation above this, on a pixel that is not near-black, counts as image colour.
_PRESERVE_SATURATION = 28
_PRESERVE_MIN_VALUE = 36


def normalize_night_mode(value: object) -> str:
    text = str(value or "off").strip().lower().replace("-", "_")
    aliases = {
        "": "off",
        "dark": "inverted",
        "invert": "inverted",
        "inverted_dark": "inverted",
        "eye_care": "warm",
        "warm_dark": "warm",
        "preserve": "inverted_preserve",
    }
    text = aliases.get(text, text)
    return text if text in NIGHT_MODES else "off"


def next_night_mode(mode: str) -> str:
    current = normalize_night_mode(mode)
    index = NIGHT_MODES.index(current)
    return NIGHT_MODES[(index + 1) % len(NIGHT_MODES)]


def _is_image_color(red: int, green: int, blue: int) -> bool:
    high = max(red, green, blue)
    low = min(red, green, blue)
    return high >= _PRESERVE_MIN_VALUE and (high - low) > _PRESERVE_SATURATION


def remap_rgb(red: int, green: int, blue: int, mode: str) -> tuple[int, int, int]:
    """Remap one sRGB pixel. Channels are 0–255."""
    mode = normalize_night_mode(mode)
    red = max(0, min(255, int(red)))
    green = max(0, min(255, int(green)))
    blue = max(0, min(255, int(blue)))
    if mode == "off":
        return (red, green, blue)
    preserve = mode.endswith("_preserve")
    if preserve and _is_image_color(red, green, blue):
        return (red, green, blue)
    inverted = (255 - red, 255 - green, 255 - blue)
    if mode in {"inverted", "inverted_preserve"}:
        return inverted
    # Warm eye-care: invert, then pull the result toward amber.
    warm_red = inverted[0]
    warm_green = min(255, int(round(inverted[1] * 0.94)))
    warm_blue = min(255, int(round(inverted[2] * 0.78)))
    return (warm_red, warm_green, warm_blue)


def page_fill_color(mode: str) -> str:
    mode = normalize_night_mode(mode)
    if mode == "off":
        return "#ffffff"
    if mode.startswith("warm"):
        return "#1c1612"
    return "#121212"


def recolor_image(image, mode: str):
    """Return a remapped copy of *image*. *mode* ``off`` returns the input."""
    from PySide6.QtGui import QImage

    mode = normalize_night_mode(mode)
    if mode == "off" or image is None or image.isNull():
        return image
    source = image.convertToFormat(QImage.Format.Format_ARGB32)
    width = source.width()
    height = source.height()
    stride = source.bytesPerLine()
    buffer = bytearray(source.bits())
    for y in range(height):
        row = y * stride
        for x in range(width):
            index = row + x * 4
            # Format_ARGB32 is stored as B, G, R, A on little-endian Qt builds.
            blue = buffer[index]
            green = buffer[index + 1]
            red = buffer[index + 2]
            new_red, new_green, new_blue = remap_rgb(red, green, blue, mode)
            buffer[index] = new_blue
            buffer[index + 1] = new_green
            buffer[index + 2] = new_red
    remapped = QImage(
        bytes(buffer),
        width,
        height,
        stride,
        QImage.Format.Format_ARGB32,
    )
    return remapped.copy()


def apply_night_composition(image, mode: str):
    """Fast invert / warm preview using QPainter composition. Not used for preserve."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage, QPainter

    mode = normalize_night_mode(mode)
    if mode == "off" or image is None or image.isNull():
        return image
    result = image.convertToFormat(QImage.Format.Format_ARGB32)
    painter = QPainter(result)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Difference)
    painter.fillRect(result.rect(), QColor(255, 255, 255))
    if mode.startswith("warm"):
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        painter.fillRect(result.rect(), QColor(255, 240, 199))
    painter.end()
    result.setDevicePixelRatio(image.devicePixelRatio())
    _ = Qt
    return result
