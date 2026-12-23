"""Schema normalization utilities for MCP tool conversion.

Some MCP servers return schemas with edge cases that cause conversion issues.
This module provides utilities to normalize schemas before conversion.
"""

from typing import cast

from mcp.types import Tool
from pydantic import BaseModel, ConfigDict, Field

from app.constants.log_tags import LogTag
from app.utils.narrowing import is_json_array, is_json_object
from shared.py.wide_events import log


def normalize_schema_refs(schema: object) -> object:
    """Normalize $ref references in a JSON schema.

    Some MCP servers use numeric $defs keys ('0', '1'), which break
    reference resolution; this rewrites them. schema is typed object, not
    dict, because some MCP servers hand back a non-dict inputSchema — the
    isinstance guard below is real, load-bearing code.
    """
    log.set(operation="normalize_schema_refs")
    if not is_json_object(schema):
        return schema

    schema = schema.copy()

    # Check if schema has $defs or definitions
    defs_key = None
    if "$defs" in schema:
        defs_key = "$defs"
    elif "definitions" in schema:
        defs_key = "definitions"

    # cast: untrusted JSON; a non-object here raises below, and patch_tool_schema keeps the original.
    if defs_key and (defs := cast("dict[str, object]", schema[defs_key])):
        # Check if any keys are numeric strings
        numeric_keys = [k for k in defs if k.isdigit()]

        if numeric_keys:
            log.warning(
                f"{LogTag.STARTUP} Found numeric definition keys: . This can cause $ref resolution issues. Normalizing...",
                numeric_keys=numeric_keys,
            )

            # Create new definitions with prefixed keys
            new_defs: dict[str, object] = {}
            key_mapping: dict[str, str] = {}

            for old_key, value in defs.items():
                if old_key.isdigit():
                    new_key = f"Def{old_key}"
                    new_defs[new_key] = value
                    key_mapping[old_key] = new_key
                    log.debug(
                        f"{LogTag.STARTUP} Renamed definition key", old_key=old_key, new_key=new_key
                    )
                else:
                    new_defs[old_key] = value

            schema[defs_key] = new_defs

            # Update all $refs to use new keys
            _update_refs_recursive(schema, key_mapping, defs_key)

    return schema


class _SchemaRef(BaseModel):
    """A JSON Schema node's ``$ref`` pointer."""

    model_config = ConfigDict(extra="ignore")

    ref: str = Field(alias="$ref")


def _update_refs_recursive(obj: object, key_mapping: dict[str, str], defs_key: str) -> None:
    """Recursively update $ref values in a schema.

    Args:
        obj: Object to update (dict, list, or primitive)
        key_mapping: Mapping of old keys to new keys
        defs_key: The definitions key ('$defs' or 'definitions')
    """
    if is_json_object(obj):
        # Check if this object has a $ref
        if "$ref" in obj:
            ref = _SchemaRef.model_validate(obj).ref
            # Parse ref like "#/$defs/0" or "#/definitions/0"
            if ref.startswith(f"#/{defs_key}/"):
                ref_key = ref.split("/")[-1]
                if ref_key in key_mapping:
                    new_ref = f"#/{defs_key}/{key_mapping[ref_key]}"
                    obj["$ref"] = new_ref
                    log.debug(f"{LogTag.STARTUP} Updated $ref", ref=ref, new_ref=new_ref)

        # Recurse into dict values
        for value in obj.values():
            _update_refs_recursive(value, key_mapping, defs_key)

    elif is_json_array(obj):
        # Recurse into list items
        for item in obj:
            _update_refs_recursive(item, key_mapping, defs_key)


def patch_tool_schema(tool: Tool) -> Tool:
    """Patch a tool's input schema to fix common issues."""
    log.set(operation="patch_tool_schema", tool_name=getattr(tool, "name", None))
    if not hasattr(tool, "inputSchema") or not tool.inputSchema:
        return tool

    # Normalize the schema
    try:
        normalized = normalize_schema_refs(tool.inputSchema)
        if normalized != tool.inputSchema:
            log.info(f"{LogTag.STARTUP} Normalized schema for tool", name=tool.name)
            # Create a modified copy
            tool_dict = tool.model_dump()
            tool_dict["inputSchema"] = normalized
            return type(tool)(**tool_dict)
    except Exception as e:
        log.warning(
            f"{LogTag.STARTUP} Could not normalize schema for tool : . Using original schema.",
            name=tool.name,
            error=str(e),
            error_type=type(e).__name__,
        )

    return tool
