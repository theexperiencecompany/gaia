"""Payload models for phone events, derived from the Android capability catalog.

The catalog owns every event's fields; these models are built from it, so a new
field is one catalog change and never a second list here.
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Final

from pydantic import BaseModel, Field, create_model

from shared.py.device.capabilities import EVENT_CAPABILITIES, EventCapability, JsonScalarType

_PYTHON_TYPES: Final[Mapping[JsonScalarType, type]] = MappingProxyType(
    {"string": str, "integer": int, "number": float, "boolean": bool}
)


def _model_name(event_type: str) -> str:
    """Name the model for an event type, e.g. sms.received -> SmsReceivedEventPayload."""
    words = event_type.replace(".", " ").replace("_", " ").split()
    return "".join(word.capitalize() for word in words) + "EventPayload"


def _payload_model(event: EventCapability) -> type[BaseModel]:
    """Build the model of one event's payload; every field is optional, as a phone may omit it."""
    # create_model takes field definitions as bare keyword arguments, which mypy checks against its own options.
    fields: dict[str, Any] = {
        spec.name: (
            _PYTHON_TYPES[spec.field_type] | None,
            Field(default=None, description=spec.description),
        )
        for spec in event.fields
    }
    return create_model(_model_name(event.event_type), **fields)


DEVICE_EVENT_PAYLOADS: Final[Mapping[str, type[BaseModel]]] = MappingProxyType(
    {event.event_type: _payload_model(event) for event in EVENT_CAPABILITIES.values()}
)
