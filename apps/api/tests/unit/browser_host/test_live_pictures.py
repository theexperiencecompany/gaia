"""What of a picture a viewer is sent: only where it changed, and nothing when it did not."""

from __future__ import annotations

import io

from PIL import Image, ImageDraw
import pytest

from app.browser_host.live_pictures import (
    changed_areas,
    hover_looks,
    is_blank,
    opened,
    piece,
    worth_piecing,
)

pytestmark = pytest.mark.unit


def _page(*boxes: tuple[int, int, int, int]) -> Image.Image:
    """Return a white page with a black box at each place, as a JPEG brings it."""
    image = Image.new("RGB", (640, 480), "white")
    draw = ImageDraw.Draw(image)
    for box in boxes:
        draw.rectangle(box, fill="black")
    out = io.BytesIO()
    image.save(out, "JPEG", quality=74)
    return opened(out.getvalue())


def test_two_changes_far_apart_are_two_areas_that_hold_them_and_little_more() -> None:
    top, bottom = (100, 20, 140, 40), (300, 400, 420, 440)

    areas = changed_areas(_page(), _page(top, bottom))

    assert len(areas) == 2
    for area, changed in zip(areas, (top, bottom), strict=True):
        assert area[0] <= changed[0] and area[1] <= changed[1]
        assert area[2] > changed[2] and area[3] > changed[3]
        assert area[2] - area[0] <= changed[2] - changed[0] + 48


def test_the_same_page_has_no_changes_and_a_change_at_its_edge_stays_inside_it() -> None:
    assert changed_areas(_page(), _page()) == []

    [area] = changed_areas(_page(), _page((630, 470, 639, 479)))
    assert area[2:] == (640, 480)


def test_a_page_mostly_changed_is_sent_whole() -> None:
    small, large = _page((0, 0, 60, 60)), _page((0, 0, 639, 400))

    assert worth_piecing(changed_areas(_page(), small), small)
    assert not worth_piecing(changed_areas(_page(), large), large)


def test_only_a_page_of_one_colour_is_blank() -> None:
    assert is_blank(_page())
    assert not is_blank(_page((100, 100, 300, 300)))


def test_only_what_looks_different_under_the_mouse_has_a_look_and_it_is_that_part() -> None:
    link, plain, sliver = (100, 100, 200, 140), (300, 100, 400, 140), (638, 100, 640, 140)
    pointed_at = piece(_page((110, 110, 190, 130)), (0, 0, 640, 480), 1.0)

    looks = hover_looks(_page(), pointed_at, [link, plain, sliver], 1.0)

    assert [(look.index, look.area) for look in looks] == [(0, link)]
    assert opened(looks[0].jpeg).size == (100, 40)


def test_a_page_resized_meanwhile_has_no_looks() -> None:
    other = piece(_page(), (0, 0, 320, 480), 1.0)
    assert hover_looks(_page(), other, [(0, 0, 100, 100)], 1.0) == []
