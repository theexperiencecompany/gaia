"""Render a tool's contract as a compact text doc for the model.

This is what replaces bind_tools for proxied tools: the model reads this doc
and constructs `data` for execute() from it. The args carry what building a
call needs; the return shape is keys and types only. get_tool_schema always
renders it; discovery docs render args only unless ENABLE_INLINE_TOOL_RETURNS is on.
"""

import re
from typing import cast

from pydantic import JsonValue

from app.agents.tools.execute.schema_notation import (
    inline_local_refs,
    render_args_budgeted,
    render_compact_type_budgeted,
)
from app.agents.tools.execute.tool_info import ToolContract
from app.constants.execute import ARGS_SCHEMA_MAX_CHARS, EXECUTE_TOOL_NAME
from app.models.json_schema_models import JsonSchemaNode
from app.utils.general_utils import clip_text

_DESCRIPTION_MAX_CHARS = 120
_DIRECTIVE_MAX_CHARS = 320
_RECORD_FIELDS_LINE_MAX_CHARS = 120
_RECORD_FIELDS_PREFIX = "Record fields: "
_UNDOCUMENTED_RETURNS = "Return shape: undocumented; inspect first response."
_TRAILING_SECTION_RE = re.compile(
    r"\n\s*(?:Args|Arguments|Parameters|USAGE|Usage|Returns|RECURRENCE|Notes)\s*:",
    re.IGNORECASE,
)
_IMPORTANT_DIRECTIVE_RE = re.compile(
    r"(?:^|\n)\s*(?:⚠️\s*)?(IMPORTANT(?:\s+WORKFLOW)?\s*:.*)",
    re.DOTALL,
)
_ALLCAPS_BANNER_RE = re.compile(r"^[A-Z0-9_ /:()\-]{4,80}\n+")


def _summary_line(description: str) -> str:
    """Keep the concise opening summary plus any IMPORTANT directive appended by schema modifiers."""
    stripped = description.strip()
    directive = ""
    if (imp := _IMPORTANT_DIRECTIVE_RE.search(stripped)) is not None:
        directive_body = imp.group(1)
        if (trail := _TRAILING_SECTION_RE.search(directive_body)) is not None:
            directive_body = directive_body[: trail.start()]
        directive = clip_text(" ".join(directive_body.split()), _DIRECTIVE_MAX_CHARS)
        stripped = stripped[: imp.start()].strip()

    cleaned = _ALLCAPS_BANNER_RE.sub("", stripped)
    cut = _TRAILING_SECTION_RE.search(cleaned)
    if cut is not None:
        cleaned = cleaned[: cut.start()]
    summary = clip_text(" ".join(cleaned.split()), _DESCRIPTION_MAX_CHARS)
    if summary and directive:
        return f"{summary} {directive}"
    return summary or directive


def render_tool_doc(
    info: ToolContract, returns_budget: int | None, *, compact_header: bool = False
) -> str:
    """One tool's doc: description, args, and its return shape within returns_budget; None renders args only."""
    lines = [f"## {info.tool_name}"]
    if info.description:
        summary = _summary_line(info.description)
        if summary:
            lines.append(summary)
    if not compact_header:
        lines.append(f"Args for {EXECUTE_TOOL_NAME}(tool_name=..., data={{...}}), ? = optional:")
    lines.append(render_args_budgeted(info.input_schema, ARGS_SCHEMA_MAX_CHARS))
    if returns_budget is not None:
        lines.extend(_returns_lines(info, returns_budget))
    return "\n".join(lines)


def _object_property_names(node: JsonValue) -> list[str] | None:
    if not isinstance(node, dict):
        return None
    schema: JsonSchemaNode = cast(JsonSchemaNode, node)
    for union_key in ("anyOf", "oneOf"):
        arms = schema.get(union_key)
        if isinstance(arms, list):
            for arm in arms:
                found = _object_property_names(arm)
                if found:
                    return found
    props = schema.get("properties")
    if isinstance(props, dict) and props:
        return [str(k) for k in props]
    return None


def _extract_from_unions(node: JsonSchemaNode, *, depth: int) -> list[str] | None:
    for union_key in ("anyOf", "oneOf"):
        arms = node.get(union_key)
        if not isinstance(arms, list):
            continue
        for arm in arms:
            found = _extract_array_record_fields(arm, depth=depth + 1)
            if found:
                return found
    return None


def _extract_array_record_fields(node: JsonValue, *, depth: int = 0) -> list[str] | None:
    """Locate the first array-of-objects item schema and return its field names."""
    if not isinstance(node, dict) or depth > 4:
        return None
    schema: JsonSchemaNode = cast(JsonSchemaNode, node)
    if union_fields := _extract_from_unions(schema, depth=depth):
        return union_fields
    if schema.get("type") == "array":
        return _object_property_names(schema.get("items"))
    props = schema.get("properties")
    if not isinstance(props, dict):
        return None
    for sub in props.values():
        if isinstance(sub, dict):
            sub_schema: JsonSchemaNode = cast(JsonSchemaNode, sub)
            if sub_schema.get("type") == "array":
                if found := _object_property_names(sub_schema.get("items")):
                    return found
    for sub in props.values():
        if found := _extract_array_record_fields(sub, depth=depth + 1):
            return found
    return None


def _record_fields_line(schema: dict[str, JsonValue]) -> str | None:
    """Render one compact Record fields line (<= 120 chars) for record-array return schemas."""
    resolved = inline_local_refs(schema)
    names = _extract_array_record_fields(resolved)
    if not names:
        return None
    kept: list[str] = []
    used = len(_RECORD_FIELDS_PREFIX)
    truncated = False
    for name in names:
        sep = 2 if kept else 0
        if used + sep + len(name) > _RECORD_FIELDS_LINE_MAX_CHARS:
            truncated = True
            break
        kept.append(name)
        used += sep + len(name)
    if not kept:
        return None
    line = _RECORD_FIELDS_PREFIX + ", ".join(kept)
    if truncated:
        suffix = ", ..."
        while (
            kept
            and len(_RECORD_FIELDS_PREFIX + ", ".join(kept) + suffix)
            > _RECORD_FIELDS_LINE_MAX_CHARS
        ):
            kept.pop()
        line = (
            (_RECORD_FIELDS_PREFIX + ", ".join(kept) + suffix)
            if kept
            else (
                _RECORD_FIELDS_PREFIX
                + names[0][: _RECORD_FIELDS_LINE_MAX_CHARS - len(_RECORD_FIELDS_PREFIX) - 3]
                + "..."
            )
        )
    return line


def _returns_lines(info: ToolContract, budget: int) -> list[str]:
    returns = info.effective_output_schema
    if returns is None:
        return [_UNDOCUMENTED_RETURNS]
    lines = [f"Returns: {render_compact_type_budgeted(returns, budget)}"]
    record_fields = _record_fields_line(returns)
    if record_fields is not None:
        lines.append(record_fields)
    if info.provider_output_schema is None:
        # Never how many: the number moves with every call, and this text sits in cached prefixes.
        lines.append("(shape observed from real calls)")
    return lines
