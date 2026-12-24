"""What a provider that holds a reply to its schema does with it: the caps it cuts at, the shapes it refuses."""

from pydantic import BaseModel, JsonValue

#: A held string ends mid-sentence at maxLength, a held list at maxItems. Code checks them after.
_SIZE_CAPS = frozenset({"maxLength", "maxItems"})
#: Keywords whose keys are names the schema's author chose, each mapping to a subschema.
_NAMED_SUBSCHEMAS = frozenset({"properties", "patternProperties", "$defs", "definitions"})
#: Keywords whose value is data, never a schema.
_DATA = frozenset({"enum", "const", "default", "examples"})


class _Node(BaseModel):
    """What makes one node of a schema holdable: its fields, and which of them must be there."""

    type: JsonValue = None
    properties: JsonValue = None
    required: JsonValue = None


def without_size_caps(schema: JsonValue) -> JsonValue:
    """Return the JSON schema without its size caps, so a held reply arrives whole and is checked."""
    if isinstance(schema, list):
        return [without_size_caps(node) for node in schema]
    if not isinstance(schema, dict):
        return schema
    stripped: dict[str, JsonValue] = {}
    for key, node in schema.items():
        if key in _SIZE_CAPS:
            continue
        if key in _DATA:
            stripped[key] = node
        elif key in _NAMED_SUBSCHEMAS and isinstance(node, dict):
            stripped[key] = {name: without_size_caps(sub) for name, sub in node.items()}
        else:
            stripped[key] = without_size_caps(node)
    return stripped


def not_holdable(schema: JsonValue, path: str = "") -> list[str]:
    """Return where a schema is too loose for a provider to hold a reply to it: it refuses the call.

    Every field must be required (null stands for one with nothing to say), and no object may be
    an open map.
    """
    if isinstance(schema, list):
        return [spot for node in schema for spot in not_holdable(node, path)]
    if not isinstance(schema, dict):
        return []
    spots: list[str] = []
    here = _Node.model_validate(schema)
    if isinstance(here.properties, dict):
        needed = here.required if isinstance(here.required, list) else []
        spots = [f"{path}.{name} is not required" for name in here.properties if name not in needed]
    elif here.type == "object":
        spots = [f"{path or 'it'} is an open map"]
    for key, node in schema.items():
        if key in _DATA:
            continue
        if key in _NAMED_SUBSCHEMAS and isinstance(node, dict):
            spots += [
                spot for name, sub in node.items() for spot in not_holdable(sub, f"{path}.{name}")
            ]
        else:
            spots += not_holdable(node, path)
    return spots
