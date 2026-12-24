"""What a provider that holds a reply to its schema does with it: the caps it cuts at, the shapes it refuses."""

from pydantic import JsonValue

#: A held string ends mid-sentence at maxLength, a held list at maxItems. Code checks them after.
_SIZE_CAPS = frozenset({"maxLength", "maxItems"})
#: Keywords whose keys are names the schema's author chose, each mapping to a subschema.
_NAMED_SUBSCHEMAS = frozenset({"properties", "patternProperties", "$defs", "definitions"})
#: Keywords whose value is data, never a schema.
_DATA = frozenset({"enum", "const", "default", "examples"})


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
    properties = schema.get("properties")
    if isinstance(properties, dict):
        required = schema.get("required")
        needed = required if isinstance(required, list) else []
        spots += [f"{path}.{name} is not required" for name in properties if name not in needed]
    elif schema.get("type") == "object":
        spots.append(f"{path or 'it'} is an open map")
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
