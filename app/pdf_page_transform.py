"""Page geometry for PDF rotation, margin crop, and dual-page layout.

Coordinates stay in PDF points with a top-left origin, y increasing downward —
the same space ``QPdfDocument`` selection and search rectangles use. Display
space is the cropped, rotated page that the viewer lays out and scrolls.
Identity transforms (no rotation, no crop) return the input unchanged so the
existing single-page layout and overlay mapping stay bit-identical.
"""

from __future__ import annotations

from dataclasses import dataclass

ROTATIONS = (0, 90, 180, 270)


def normalize_rotation(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return 0
    try:
        angle = int(value)
    except (TypeError, ValueError):
        return 0
    angle %= 360
    if angle < 0:
        angle += 360
    if angle not in ROTATIONS:
        angle = min(ROTATIONS, key=lambda item: abs(item - angle))
    return angle


def rotate_clockwise(rotation: int) -> int:
    return (normalize_rotation(rotation) + 90) % 360


def rotate_counterclockwise(rotation: int) -> int:
    return (normalize_rotation(rotation) - 90) % 360


def normalize_crop(
    page_width: float,
    page_height: float,
    crop: tuple[float, float, float, float] | None,
) -> tuple[float, float, float, float] | None:
    """Return a crop inside the page, or None when the full page is visible."""
    if crop is None or page_width <= 0 or page_height <= 0:
        return None
    left, top, right, bottom = (float(part) for part in crop)
    left = min(max(0.0, left), page_width)
    top = min(max(0.0, top), page_height)
    right = min(max(0.0, right), page_width)
    bottom = min(max(0.0, bottom), page_height)
    if right - left < 1.0 or bottom - top < 1.0:
        return None
    if left <= 0.0 and top <= 0.0 and right >= page_width and bottom >= page_height:
        return None
    return (left, top, right, bottom)


@dataclass(frozen=True)
class PageFrame:
    page_width: float
    page_height: float
    rotation: int = 0
    crop: tuple[float, float, float, float] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "rotation", normalize_rotation(self.rotation))
        object.__setattr__(
            self,
            "crop",
            normalize_crop(self.page_width, self.page_height, self.crop),
        )

    @property
    def identity(self) -> bool:
        return self.rotation == 0 and self.crop is None

    def visible_box(self) -> tuple[float, float, float, float]:
        if self.crop is None:
            return (0.0, 0.0, float(self.page_width), float(self.page_height))
        return self.crop

    def display_size(self) -> tuple[float, float]:
        left, top, right, bottom = self.visible_box()
        width = right - left
        height = bottom - top
        if self.rotation in (90, 270):
            return (height, width)
        return (width, height)


def display_point_size(
    page_width: float,
    page_height: float,
    rotation: int = 0,
    crop: tuple[float, float, float, float] | None = None,
) -> tuple[float, float]:
    return PageFrame(page_width, page_height, rotation, crop).display_size()


def page_point_to_display(frame: PageFrame, x: float, y: float) -> tuple[float, float]:
    if frame.identity:
        return (x, y)
    left, top, right, bottom = frame.visible_box()
    local_x = x - left
    local_y = y - top
    width = right - left
    height = bottom - top
    rotation = frame.rotation
    if rotation == 0:
        return (local_x, local_y)
    if rotation == 90:
        return (height - local_y, local_x)
    if rotation == 180:
        return (width - local_x, height - local_y)
    return (local_y, width - local_x)


def display_point_to_page(frame: PageFrame, x: float, y: float) -> tuple[float, float]:
    if frame.identity:
        return (x, y)
    left, top, right, bottom = frame.visible_box()
    width = right - left
    height = bottom - top
    rotation = frame.rotation
    if rotation == 0:
        local_x, local_y = x, y
    elif rotation == 90:
        local_x, local_y = y, height - x
    elif rotation == 180:
        local_x, local_y = width - x, height - y
    else:
        local_x, local_y = width - y, x
    return (local_x + left, local_y + top)


def page_rect_to_display(
    frame: PageFrame, x: float, y: float, width: float, height: float
) -> tuple[float, float, float, float]:
    if frame.identity:
        return (x, y, width, height)
    corners = (
        page_point_to_display(frame, x, y),
        page_point_to_display(frame, x + width, y),
        page_point_to_display(frame, x, y + height),
        page_point_to_display(frame, x + width, y + height),
    )
    xs = [point[0] for point in corners]
    ys = [point[1] for point in corners]
    left = min(xs)
    top = min(ys)
    return (left, top, max(xs) - left, max(ys) - top)


def display_rect_to_page(
    frame: PageFrame, x: float, y: float, width: float, height: float
) -> tuple[float, float, float, float]:
    if frame.identity:
        return (x, y, width, height)
    corners = (
        display_point_to_page(frame, x, y),
        display_point_to_page(frame, x + width, y),
        display_point_to_page(frame, x, y + height),
        display_point_to_page(frame, x + width, y + height),
    )
    xs = [point[0] for point in corners]
    ys = [point[1] for point in corners]
    left = min(xs)
    top = min(ys)
    return (left, top, max(xs) - left, max(ys) - top)


def screen_rect(
    frame: PageFrame,
    page_left: float,
    page_top: float,
    scale: float,
    offset_x: float,
    offset_y: float,
    x: float,
    y: float,
    width: float,
    height: float,
) -> tuple[float, float, float, float]:
    dx, dy, dw, dh = page_rect_to_display(frame, x, y, width, height)
    return (
        page_left + dx * scale - offset_x,
        page_top + dy * scale - offset_y,
        dw * scale,
        dh * scale,
    )


def spread_rows(
    page_count: int, dual: bool, cover_alone: bool = True
) -> list[tuple[int, ...]]:
    """Group pages into rows. Dual view can keep the cover on its own row."""
    count = max(0, int(page_count))
    if not dual or count <= 1:
        return [(index,) for index in range(count)]
    rows: list[tuple[int, ...]] = []
    index = 0
    if cover_alone:
        rows.append((0,))
        index = 1
    while index < count:
        if index + 1 < count:
            rows.append((index, index + 1))
            index += 2
        else:
            rows.append((index,))
            index += 1
    return rows


@dataclass(frozen=True)
class DocumentLayout:
    tops: list[int]
    lefts: list[int]
    pixels: list[tuple[int, int]]
    content_width: int
    content_height: int
    scale: float
    row_widths: list[float]


def layout_document(
    page_sizes: list[tuple[float, float]],
    *,
    scale: float,
    viewport_width: int,
    margin: int,
    spacing: int,
    dual: bool = False,
    cover_alone: bool = True,
    rotation: int = 0,
    crops: dict[int, tuple[float, float, float, float] | None] | None = None,
    column_gap: int | None = None,
) -> DocumentLayout:
    """Place every page. Single-page, unrotated, uncropped layout matches PdfView."""
    crops = crops or {}
    gap = spacing if column_gap is None else column_gap
    frames = [
        PageFrame(width, height, rotation, crops.get(index))
        for index, (width, height) in enumerate(page_sizes)
    ]
    rows = spread_rows(len(frames), dual, cover_alone)
    row_point_widths = [
        sum(frames[page].display_size()[0] for page in row)
        for row in rows
    ]
    tops = [0] * len(frames)
    lefts = [0] * len(frames)
    pixels: list[tuple[int, int]] = [(1, 1)] * len(frames)
    if not frames:
        return DocumentLayout([], [], [], 0, 0, scale, [])
    max_row = max(row_point_widths) if row_point_widths else 1.0
    extra_gap = gap if dual and any(len(row) == 2 for row in rows) else 0
    content_width = max(
        viewport_width,
        int(max_row * scale) + extra_gap + 2 * margin,
    )
    y = margin
    for row in rows:
        sizes = []
        for page in row:
            width, height = frames[page].display_size()
            sizes.append((max(1, round(width * scale)), max(1, round(height * scale))))
        row_width = sum(size[0] for size in sizes) + gap * (len(sizes) - 1)
        row_height = max(size[1] for size in sizes)
        x = max(margin, (content_width - row_width) // 2)
        for page, (width, height) in zip(row, sizes):
            tops[page] = y
            lefts[page] = x
            pixels[page] = (width, height)
            x += width + gap
        y += row_height + spacing
    content_height = y - spacing + margin
    return DocumentLayout(
        tops, lefts, pixels, content_width, content_height, scale, row_point_widths
    )


def detect_margin_crop(
    grid: list[list[int]],
    *,
    white: int = 248,
    pad: int = 2,
) -> tuple[int, int, int, int] | None:
    """Trim near-white margins from a brightness grid.

    Returns ``(left, top, right, bottom)`` with exclusive right/bottom, or None
    when the page is blank or already tight.
    """
    height = len(grid)
    width = len(grid[0]) if height else 0
    if width <= 0 or height <= 0:
        return None

    def row_empty(y: int) -> bool:
        return all(grid[y][x] >= white for x in range(width))

    def col_empty(x: int) -> bool:
        return all(grid[y][x] >= white for y in range(height))

    top = 0
    while top < height and row_empty(top):
        top += 1
    if top >= height:
        return None
    bottom = height - 1
    while bottom > top and row_empty(bottom):
        bottom -= 1
    left = 0
    while left < width and col_empty(left):
        left += 1
    right = width - 1
    while right > left and col_empty(right):
        right -= 1
    top = max(0, top - pad)
    left = max(0, left - pad)
    bottom = min(height - 1, bottom + pad)
    right = min(width - 1, right + pad)
    if top == 0 and left == 0 and bottom == height - 1 and right == width - 1:
        return None
    return (left, top, right + 1, bottom + 1)


def grid_crop_to_points(
    box: tuple[int, int, int, int],
    grid_width: int,
    grid_height: int,
    page_width: float,
    page_height: float,
) -> tuple[float, float, float, float]:
    left, top, right, bottom = box
    return (
        left / max(1, grid_width) * page_width,
        top / max(1, grid_height) * page_height,
        right / max(1, grid_width) * page_width,
        bottom / max(1, grid_height) * page_height,
    )


def crop_from_content_bounds(
    page_width: float,
    page_height: float,
    bounds: tuple[float, float, float, float] | None,
    *,
    margin: float = 12.0,
) -> tuple[float, float, float, float] | None:
    """Provisional crop from a content rectangle ``(x, y, w, h)`` in page points."""
    if bounds is None:
        return None
    x, y, width, height = bounds
    if width <= 0 or height <= 0:
        return None
    return normalize_crop(
        page_width,
        page_height,
        (x - margin, y - margin, x + width + margin, y + height + margin),
    )
