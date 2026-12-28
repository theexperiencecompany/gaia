"""A card overlay is a colour or a gradient, and nothing in it can load a URL."""

from pydantic import TypeAdapter, ValidationError
import pytest

from app.models.card_overlay import OVERLAY_MAX_LENGTH, CardOverlay, StoredCardOverlay
from app.services.onboarding.profile_card import generate_random_color

_WRITTEN = TypeAdapter(CardOverlay)
_STORED = TypeAdapter(StoredCardOverlay)

_COLOR = "rgba(1,2,3,1)"
#: Every shape the web editor and its colour picker write.
EDITOR_VALUES = [
    "rgba(0,0,0,0)",
    "rgba(175, 51, 242, 1)",
    "rgb(12.5, 0, 255)",
    "rgba(12, 0, 255, 0.35)",
    "#fff",
    "#FF0000",
    "linear-gradient(90deg, rgba(2,0,36,1) 0%, rgba(9,9,121,1) 35%, rgba(0,212,255,1) 100%)",
    "linear-gradient(45deg, RGBA(2, 0, 36, 1) 0%, rgb(0, 212, 255) 100%)",
    "radial-gradient(circle, RGB(2, 0, 36) 0%, rgba(0,212,255,1) 100%)",
    "radial-gradient(circle at top left, rgba(2, 0, 36, 1) 0%, rgba(0, 212, 255, 1) 100%)",
    "radial-gradient(ellipse at center, rgba(2, 0, 36, 1) 0%, rgba(0, 212, 255, 1) 100%)",
    "radial-gradient(circle at bottom right, rgba(2, 0, 36, 1) 0%, rgba(0, 0, 0, 1) 100%)",
    "conic-gradient(from 180deg, rgba(1, 2, 3, 1), rgba(4, 5, 6, 1), rgba(1, 2, 3, 1))",
]

REFUSED_VALUES = [
    "",
    "url(https://tracker.example/p.gif)",
    "rgba(1,2,3,1), url(https://tracker.example/p.gif)",
    "rgba(1,2,3,1) url(//tracker.example/p.gif)",
    f"linear-gradient(90deg, {_COLOR} 0%, url(https://tracker.example/p.gif) 100%)",
    f"linear-gradient(url(//tracker.example/p.gif), {_COLOR} 0%, {_COLOR} 100%)",
    'image-set("https://tracker.example/p.gif" 1x)',
    f"linear-gradient(90deg, {_COLOR} 0%)",
    "rgba(1,2,3,1); background: red",
    "rgba(1,2,3,1)\nurl(//tracker.example/p.gif)",
    "rgba(1,2,3,1)\n",
    "var(--x)",
    "rgba(1,2)",
    "#ff",
]


@pytest.mark.parametrize("value", EDITOR_VALUES)
def test_what_the_editor_writes_is_accepted_and_read_back_unchanged(value: str) -> None:
    assert _WRITTEN.validate_python(value) == value
    assert _STORED.validate_python(value) == value


def test_every_generated_overlay_is_accepted() -> None:
    for _ in range(200):
        overlay, _opacity = generate_random_color()
        assert _WRITTEN.validate_python(overlay) == overlay


@pytest.mark.parametrize("value", REFUSED_VALUES)
def test_any_other_css_is_refused_on_write_and_reads_as_no_overlay(value: str) -> None:
    with pytest.raises(ValidationError):
        _WRITTEN.validate_python(value)
    assert _STORED.validate_python(value) == "rgba(0,0,0,0)"


def test_a_gradient_may_be_as_long_as_the_limit_and_no_longer() -> None:
    gradient = f"linear-gradient(90deg, {_COLOR}, {_COLOR})"
    padded = gradient.replace("90deg", "90deg" + " " * (OVERLAY_MAX_LENGTH - len(gradient)))
    assert _WRITTEN.validate_python(padded) == padded
    with pytest.raises(ValidationError):
        _WRITTEN.validate_python(padded.replace("90deg", "090deg"))
