"""The inputs that would paste the engine's clipboard, which every user's session shares."""

from __future__ import annotations

import pytest

from app.browser_host.shared_clipboard import pastes

pytestmark = pytest.mark.unit

_CTRL, _META, _SHIFT, _ALT = 2, 4, 8, 1
_V, _INSERT, _C = 86, 45, 67


@pytest.mark.parametrize(
    ("key_code", "modifiers", "commands"),
    [
        (_V, _CTRL, ()),
        (_V, _META, ()),
        (_V, _CTRL | _SHIFT, ()),
        (_INSERT, _SHIFT, ()),
        (0, 0, ("paste",)),
        (0, 0, ("selectAll", "PasteAndMatchStyle")),
    ],
)
def test_every_way_chrome_pastes_is_named(
    key_code: int, modifiers: int, commands: tuple[str, ...]
) -> None:
    assert pastes(key_code, modifiers, commands)


@pytest.mark.parametrize(
    ("key_code", "modifiers", "commands"),
    [
        (_V, 0, ()),
        (_V, _SHIFT, ()),
        (_V, _ALT, ()),
        (_C, _CTRL, ()),
        (_INSERT, 0, ()),
        (_INSERT, _CTRL, ()),
        (0, 0, ("selectAll",)),
    ],
)
def test_typing_copying_and_selecting_are_not_pastes(
    key_code: int, modifiers: int, commands: tuple[str, ...]
) -> None:
    assert not pastes(key_code, modifiers, commands)
