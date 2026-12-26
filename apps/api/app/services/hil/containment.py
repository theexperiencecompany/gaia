"""Whether a call may run as contained at all: it stays with the user, and they can undo it.

The judge says how contained a call's effect is; what the tool does decides whether that may count.
A tool on an app's ask-first list reaches people or cannot be undone, until UNDONE_ALONE says
otherwise. Of a tool nobody reviewed nothing is known, so it never counts.
"""

from collections.abc import Mapping

from app.constants.hil_destructive_tools import UNDONE_ALONE
from app.services.hil.classification import curated_flag
from app.services.hil.tool_key import MCPToolIdentity

#: A field "events[].attendees" is read from every item of the events list, as in hil_descriptions.py.
_EACH = "[]."


def can_be_contained(
    tool_name: str, args: Mapping[str, object], mcp_tool: MCPToolIdentity | None
) -> bool:
    """Whether the call is one the user can undo with nobody else reached, by its tool and the fields it fills."""
    # A server's tool is its own, whatever name it takes.
    if mcp_tool is not None:
        return False
    undone = UNDONE_ALONE.get(tool_name)
    if undone is None:
        return curated_flag(tool_name) is False
    names_nobody = all(not any(_filled(args, key)) for key in undone.others)
    is_theirs = all(
        value in (None, own) for key, own in undone.own.items() for value in _filled(args, key)
    )
    return names_nobody and is_theirs


def only_tells_them(tool_name: str, mcp_tool: MCPToolIdentity | None) -> bool:
    """Whether the call does nothing but tell the user something, on their own channels."""
    undone = UNDONE_ALONE.get(tool_name)
    return mcp_tool is None and undone is not None and undone.only_tells_them


def _filled(args: Mapping[str, object], key: str) -> list[object]:
    """Return what the call puts in a field, once for each item; one that cannot be read counts as filled."""
    if _EACH not in key:
        return [args.get(key)]
    items, name = key.split(_EACH)
    rows = args.get(items)
    if not isinstance(rows, list) or not rows:
        return [rows or items]
    return [row.get(name) if isinstance(row, Mapping) else row or items for row in rows]
