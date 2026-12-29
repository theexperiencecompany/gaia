"""Learn tool output shapes from real dispatch results.

Every proxied tool response funnels through dispatch_tool, so the observed shape
converges on ground truth with use — including MCP and Composio tools that
document no output schema. Only structure is learned (keys, types, array-ness);
values never leave this module and arrays are sampled.

The classification that matters is record vs map: a record's keys ARE its schema,
a map's keys are data. A dict is a map when it is wide or a key is not identifier-
shaped; its values store as additionalProperties, its keys never store. Value
homogeneity is NOT a map signal — a small dict of identifier-shaped keys stays a
record even when values repeat, so a genuine record is never destroyed. A catalog
tool's record is shared; an MCP tool's is kept under its integration
(ResolvedTool.mcp_integration_id). Concurrent read-merge-write may drop one observation; the schema converges
over later calls, so no lock is warranted.
"""

from collections import OrderedDict
from dataclasses import dataclass
import json
import re
from typing import cast

from genson import SchemaBuilder

from app.agents.workspace.offload import locate_record_list
from app.constants.execute import (
    TOOL_SHAPE_ARRAY_SAMPLE,
    TOOL_SHAPE_MAX_CHARS,
    TOOL_SHAPE_MAX_KEYS_PER_OBJECT,
)
from app.constants.log_tags import LogTag
from app.db.repositories.tool_shapes import tool_shapes_repository
from app.models.json_schema_models import JsonSchemaNode
from app.utils.narrowing import is_json_object
from shared.py.wide_events import log

_BLOAT_RADAR_MIN_CHARS = 8_000
_BLOAT_RADAR_TOP_FIELDS = 3
_BLOAT_RADAR_MAX_TOOLS = 256

# What may become a schema property name: an ALLOWLIST (the denylist it replaced
# passed everything unthought-of). Provider field names are identifier-shaped;
# user-authored labels carry spaces, punctuation or non-ASCII and are not.
_FIELD_NAME_KEY = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$.\-]{0,63}$")
# Identifier-shaped but still data: message/phone ids, hex UUIDs.
_ID_LIKE_KEY = re.compile(r"\d{6,}|^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}|^[0-9a-fA-F]{32}$")

# How a map rides through genson (which only speaks properties): its sampled
# values become an array under this key so genson unions their shapes, later
# rewritten to additionalProperties. Collision-free: * fails the allowlist.
_MAP_KEY_SENTINEL = "*"


@dataclass(frozen=True)
class PayloadMetrics:
    """Zero-PII size and field-weight snapshot for one tool response."""

    chars: int
    record_count: int | None
    heavy_fields: list[dict[str, object]]


@dataclass
class _BloatSummary:
    """In-memory rolling bloat stats for one tool."""

    calls: int
    max_chars: int
    total_chars: int
    last_record_count: int | None
    last_heavy_fields: list[dict[str, object]]


_bloat_radar: OrderedDict[str, _BloatSummary] = OrderedDict()


def _is_field_name(key: str) -> bool:
    return bool(_FIELD_NAME_KEY.match(key)) and not _ID_LIKE_KEY.search(key)


def _top_heavy_fields(
    output: object, records: list[dict[str, object]] | None
) -> list[dict[str, object]]:
    """Return top 3 identifier-shaped keys by serialized byte share (zero PII)."""
    totals: dict[str, int] = {}
    sample_bytes = 0
    if records:
        sampled = records[:TOOL_SHAPE_ARRAY_SAMPLE]
        for rec in sampled:
            for key, val in rec.items():
                if not _is_field_name(key):
                    continue
                size = len(json.dumps(val, default=str))
                totals[key] = totals.get(key, 0) + size
                sample_bytes += size
    elif is_json_object(output):
        for key, val in output.items():
            if not _is_field_name(key):
                continue
            size = len(json.dumps(val, default=str))
            totals[key] = size
            sample_bytes += size
    if not totals or sample_bytes <= 0:
        return []
    ranked = sorted(totals.items(), key=lambda item: item[1], reverse=True)[
        :_BLOAT_RADAR_TOP_FIELDS
    ]
    return [
        {"field": name, "share_pct": round((size / sample_bytes) * 100, 1)} for name, size in ranked
    ]


def compute_payload_metrics(output: object) -> PayloadMetrics:
    """Compute zero-PII payload size, record count, and heavy field shares."""
    chars = len(output) if isinstance(output, str) else len(json.dumps(output, default=str))
    located = locate_record_list(output, allow_empty=True)
    record_count = len(located.records) if located is not None else None
    heavy_fields = (
        _top_heavy_fields(output, located.records if located is not None else None)
        if chars > _BLOAT_RADAR_MIN_CHARS
        else []
    )
    return PayloadMetrics(chars=chars, record_count=record_count, heavy_fields=heavy_fields)


def _record_bloat_radar(
    tool_name: str,
    integration_id: str | None,
    metrics: PayloadMetrics,
) -> None:
    if metrics.chars <= _BLOAT_RADAR_MIN_CHARS:
        return
    radar_key = f"{integration_id}:{tool_name}" if integration_id else tool_name
    existing = _bloat_radar.get(radar_key)
    if existing is None:
        _bloat_radar[radar_key] = _BloatSummary(
            calls=1,
            max_chars=metrics.chars,
            total_chars=metrics.chars,
            last_record_count=metrics.record_count,
            last_heavy_fields=metrics.heavy_fields,
        )
        if len(_bloat_radar) > _BLOAT_RADAR_MAX_TOOLS:
            _bloat_radar.popitem(last=False)
    else:
        existing.calls += 1
        existing.max_chars = max(existing.max_chars, metrics.chars)
        existing.total_chars += metrics.chars
        existing.last_record_count = metrics.record_count
        existing.last_heavy_fields = metrics.heavy_fields
        _bloat_radar.move_to_end(radar_key)

    log.set_ns(
        "tool_bloat",
        tool=tool_name,
        chars=metrics.chars,
        record_count=metrics.record_count,
        heavy_fields=metrics.heavy_fields,
    )
    log.info(
        f"{LogTag.TOOL} tool payload bloat radar",
        tool_name=tool_name,
        integration_id=integration_id,
        chars=metrics.chars,
        record_count=metrics.record_count,
        heavy_fields=metrics.heavy_fields,
    )


def get_bloat_radar_snapshot() -> dict[str, dict[str, object]]:
    """Return a copy of the rolling in-memory bloat radar summary keyed by tool."""
    return {
        key: {
            "calls": summary.calls,
            "max_chars": summary.max_chars,
            "avg_chars": summary.total_chars // summary.calls,
            "last_record_count": summary.last_record_count,
            "last_heavy_fields": list(summary.last_heavy_fields),
        }
        for key, summary in _bloat_radar.items()
    }


async def record_observed_shape(
    tool_name: str, output: object, *, integration_id: str | None
) -> None:
    """Merge one real output's structure into the tool's stored shape and log bloat metrics."""
    if isinstance(output, dict | list):
        _record_bloat_radar(tool_name, integration_id, compute_payload_metrics(output))
    if not isinstance(output, dict):
        # Plain-string/None outputs teach nothing a script needs.
        return
    builder = SchemaBuilder()
    existing = await tool_shapes_repository.get_shape(integration_id, tool_name)
    if existing is not None:
        builder.add_schema(_additional_to_sentinel(existing.output_schema))
    builder.add_object(_sample(output))
    schema = builder.to_schema()
    del schema["$schema"]
    schema = cast(dict[str, object], _sentinel_to_additional(schema))
    if len(json.dumps(schema, default=str)) > TOOL_SHAPE_MAX_CHARS:
        log.warning(
            f"{LogTag.TOOL} observed shape exceeds the size cap; keeping the stored one",
            tool_name=tool_name,
        )
        return
    await tool_shapes_repository.record(integration_id, tool_name, schema)


def _sample(node: object) -> object:
    """Return a structure-preserving skeleton of node for schema inference."""
    if isinstance(node, list):
        return [_sample(item) for item in node[:TOOL_SHAPE_ARRAY_SAMPLE]]
    if is_json_object(node):
        return _sample_dict(node)
    if node is None or isinstance(node, str | int | float | bool):
        return node
    # Non-JSON scalar (datetime, Decimal, ...): its serialized form is a string.
    # Unmutated: only the type is learned, and every str() result is a string.
    return str(node)  # pragma: no mutate


def _sample_dict(node: dict[str, object]) -> dict[str, object]:
    keys = [str(key) for key in node]
    if len(keys) > TOOL_SHAPE_MAX_KEYS_PER_OBJECT or not all(_is_field_name(key) for key in keys):
        # A map keyed by data. Its values ride as a sampled list so genson
        # unions their shapes — an optional field or a differing type in a
        # later entry survives, not just whatever the first entry carried.
        values = list(node.values())[:TOOL_SHAPE_ARRAY_SAMPLE]
        return {_MAP_KEY_SENTINEL: [_sample(value) for value in values]}
    return {str(key): _sample(value) for key, value in node.items()}


def _sentinel_to_additional(node: object) -> object:
    """Rewrite the sentinel property into additionalProperties for storage.

    The sentinel is an array of sampled values (see _sample_dict), so its items
    schema is the map's value shape. Named properties learned from other
    observations survive beside it — valid JSON Schema, the honest reading.
    """
    if isinstance(node, list):
        return [_sentinel_to_additional(item) for item in node]
    if not isinstance(node, dict):
        return node
    out: JsonSchemaNode = cast(  # ty: ignore[disjoint-cast]  # a schema node is a plain dict
        JsonSchemaNode, {key: _sentinel_to_additional(value) for key, value in node.items()}
    )
    properties = out.get("properties")
    if isinstance(properties, dict) and _MAP_KEY_SENTINEL in properties:
        sampled = properties.pop(_MAP_KEY_SENTINEL)
        sentinel_schema: JsonSchemaNode | None = (
            cast(JsonSchemaNode, sampled) if isinstance(sampled, dict) else None
        )
        # Unmutated default: a sentinel always samples at least one value, so genson emits items.
        out["additionalProperties"] = (
            sentinel_schema.get("items", {})  # pragma: no mutate
            if sentinel_schema is not None
            else {}
        )
        if not properties:
            del out["properties"]
        required = out.get("required")
        if isinstance(required, list):
            out["required"] = [name for name in required if name != _MAP_KEY_SENTINEL]
            if not out["required"]:
                del out["required"]
    return out


def _additional_to_sentinel(node: object) -> object:
    """Rewrite additionalProperties back to the sentinel array-of-values genson expects."""
    if isinstance(node, list):
        return [_additional_to_sentinel(item) for item in node]
    if not isinstance(node, dict):
        return node
    out: JsonSchemaNode = cast(  # ty: ignore[disjoint-cast]  # a schema node is a plain dict
        JsonSchemaNode, {key: _additional_to_sentinel(value) for key, value in node.items()}
    )
    additional = out.get("additionalProperties")
    if isinstance(additional, dict):
        del out["additionalProperties"]
        properties = out.setdefault("properties", {})
        if is_json_object(properties):
            properties[_MAP_KEY_SENTINEL] = {
                # Unmutated: genson already reads "items" alone as an array schema.
                "type": "array",  # pragma: no mutate
                "items": additional,
            }
    return out
