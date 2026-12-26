"""The engine's one clipboard, shared by every user's session on it: written by any copy, read by none.

A paste key or a middle click in one session would type what another user copied. Pages
cannot read it themselves (Chrome refuses them the permission), so these inputs are the
only way in, and neither the live view nor the sandbox may send them.
"""

from __future__ import annotations

from collections.abc import Collection

_CTRL, _META, _SHIFT = 2, 4, 8
_V_KEY_CODE = 86
_INSERT_KEY_CODE = 45

#: The mouse button that pastes where a page takes typing, besides opening links in a new tab.
MIDDLE_BUTTON = "middle"
#: What opens a link in a new tab without the middle button: a left click with Ctrl held.
NEW_TAB_MODIFIER = _CTRL


def pastes(key_code: int, modifiers: int, commands: Collection[str] = ()) -> bool:
    """Say whether a key event makes the engine paste, by its chord or by an editing command it carries."""
    if any("paste" in command.lower() for command in commands):
        return True
    if key_code == _V_KEY_CODE:
        return bool(modifiers & (_CTRL | _META))
    return key_code == _INSERT_KEY_CODE and bool(modifiers & _SHIFT)
