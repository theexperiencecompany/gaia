"""What makes an app's event this one and no other."""

from collections.abc import Mapping
import hashlib
import json

from app.services.triggers.condition_matching import resolve_payload_value


def key_of(payload: Mapping[str, object], occurrence: str | None) -> str:
    """Name an event: by what happened when its handler can tell, by its message, else by all it says."""
    if occurrence is not None:
        return occurrence
    message_id = resolve_payload_value(payload, "message_id")
    if isinstance(message_id, str) and message_id:
        return message_id
    said = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(said.encode()).hexdigest()
