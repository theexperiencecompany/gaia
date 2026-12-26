"""The pictures a live view is sent: whole, or only where the page changed."""

from __future__ import annotations

from dataclasses import dataclass
import io
import json
from typing import TypeAlias

from PIL import Image, ImageChops
from pydantic import JsonValue

#: Left, top, right and bottom, in the picture's own pixels.
PixelBox: TypeAlias = tuple[int, int, int, int]

#: How far a channel must move to be a change: JPEG alone moves flat areas a little.
_CHANGE_LEVEL = 10
_HOVER_CHANGE_LEVEL = 24
#: Changes are found on squares this many pixels wide, and ones within two squares sent as one.
_SQUARE = 16
_ROWS_APART = 2
#: Past this many areas, or this share of the picture, the pieces cost more than the whole.
_MOST_AREAS = 6
_MOST_SHARE = 0.55
_QUALITY, _FINE_QUALITY = 74, 50
#: Drawn finer than this, a picture hides what JPEG does to it: far lighter, it still looks sharper.
_FINE_SCALE = 2.0
#: A piece is a second JPEG of the same pixels, so it is given a little more.
_PIECE_EXTRA = 6
#: A page not drawn yet is one flat colour.
_BLANK_SPREAD = 6
_HEADER_BYTES = 4
#: A look thinner than this many pixels is a sliver at the edge of the screen.
_SMALLEST_LOOK = 4


def quality_at(scale: float) -> int:
    """Return the JPEG quality for a page drawn with this many pixels to a CSS pixel."""
    return _FINE_QUALITY if scale > _FINE_SCALE else _QUALITY


def opened(jpeg: bytes) -> Image.Image:
    """Decode a picture whole."""
    image = Image.open(io.BytesIO(jpeg))
    image.load()
    return image


def is_blank(image: Image.Image) -> bool:
    """Say whether a picture is one flat colour, as a page is before it draws."""
    low, high = image.resize((64, 64)).convert("L").getextrema()
    return (
        isinstance(low, int | float)
        and isinstance(high, int | float)
        and high - low < _BLANK_SPREAD
    )


def _difference(before: Image.Image, after: Image.Image, level: int) -> Image.Image:
    grey = ImageChops.difference(before, after).convert("L")
    return grey.point([255 if value > level else 0 for value in range(256)])


def changed_areas(before: Image.Image, after: Image.Image) -> list[PixelBox]:
    """Return the boxes where after differs from before, top to bottom; changes far apart stay apart."""
    difference = _difference(before, after, _CHANGE_LEVEL)
    if difference.getbbox() is None:
        return []
    squares = difference.reduce(_SQUARE)
    rows = [
        y for y in range(squares.height) if squares.crop((0, y, squares.width, y + 1)).getbbox()
    ]
    bands: list[tuple[int, int]] = []
    for y in rows:
        if bands and y - bands[-1][1] <= _ROWS_APART:
            bands[-1] = (bands[-1][0], y)
        else:
            bands.append((y, y))
    areas: list[PixelBox] = []
    for top, bottom in bands:
        across = squares.crop((0, top, squares.width, bottom + 1)).getbbox()
        if across is not None:
            areas.append(
                (
                    across[0] * _SQUARE,
                    top * _SQUARE,
                    min(after.width, across[2] * _SQUARE),
                    min(after.height, (bottom + 1) * _SQUARE),
                )
            )
    return areas


def share_of(areas: list[PixelBox], image: Image.Image) -> float:
    """Return how much of the picture the areas cover, 0 to 1."""
    return sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in areas) / (image.width * image.height)


def worth_piecing(areas: list[PixelBox], image: Image.Image) -> bool:
    """Say whether sending only the areas beats sending the picture whole."""
    return len(areas) <= _MOST_AREAS and share_of(areas, image) <= _MOST_SHARE


def piece(image: Image.Image, area: PixelBox, scale: float) -> bytes:
    """Return one area of a picture as its own JPEG, scale being its pixels to a CSS pixel."""
    out = io.BytesIO()
    image.crop(area).save(out, "JPEG", quality=quality_at(scale) + _PIECE_EXTRA)
    return out.getvalue()


@dataclass(frozen=True, slots=True)
class HoverLook:
    """How one link or button looks under the mouse: which one asked for it, where, and its picture."""

    index: int
    area: PixelBox
    jpeg: bytes


def hover_looks(
    before: Image.Image, after: bytes, areas: list[PixelBox], scale: float
) -> list[HoverLook]:
    """Cut out each area that looks different with the mouse on it."""
    pointed_at = opened(after)
    if pointed_at.size != before.size:
        return []
    looks: list[HoverLook] = []
    for index, (x0, y0, x1, y1) in enumerate(areas):
        area = (max(0, x0), max(0, y0), min(before.width, x1), min(before.height, y1))
        if min(area[2] - area[0], area[3] - area[1]) < _SMALLEST_LOOK:
            continue
        if _difference(before.crop(area), pointed_at.crop(area), _HOVER_CHANGE_LEVEL).getbbox():
            looks.append(HoverLook(index, area, piece(pointed_at, area, scale)))
    return looks


def packed(header: dict[str, JsonValue], body: bytes) -> bytes:
    """Join what a picture is and its bytes into one message: the header's length, the header, the bytes."""
    head = json.dumps(header).encode()
    return len(head).to_bytes(_HEADER_BYTES, "big") + head + body
