"""What the live view sends, read as the web page reads it (features/browser/live/wire.ts)."""

from __future__ import annotations

import json
from typing import Any

_LENGTH_BYTES = 4


def read_live_message(raw: str | bytes) -> dict[str, Any]:
    """Return one message; a picture's header, with its bytes as jpeg."""
    if isinstance(raw, str):
        return dict(json.loads(raw))
    body = _LENGTH_BYTES + int.from_bytes(raw[:_LENGTH_BYTES], "big")
    return {**json.loads(raw[_LENGTH_BYTES:body]), "jpeg": raw[body:]}
