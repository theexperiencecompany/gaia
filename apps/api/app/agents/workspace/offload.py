"""Structured marker + helpers for tool outputs offloaded to a workspace file.

The compaction middleware stamps an OffloadInfo under
additional_kwargs[OFFLOAD_KEY]. The compaction middleware reads it through
read_offload to decide which file-mining tools to surface. One marker, one
read path — no content parsing.
"""

from __future__ import annotations

import json
from typing import Literal, NamedTuple, TypedDict, cast

from langchain_core.messages import ToolMessage

from app.constants.offload import (
    GREP_TOOL_NAME,
    OFFLOAD_JSON_FORMATS,
    OFFLOAD_KEY,
    QUERY_JSON_TOOL_NAME,
)
from app.utils.narrowing import is_json_array, is_json_object


class OffloadInfo(TypedDict):
    path: str  # /workspace sandbox path of the offloaded file
    bytes: int  # file size in bytes
    fmt: Literal["jsonl", "json", "text"]  # how the file should be mined
    producer: str  # tool name that produced the offload
    records: int | None  # line/message count when known, else None


def mark_offload(additional_kwargs: dict[str, object], info: OffloadInfo) -> dict[str, object]:
    """Return a copy of additional_kwargs with the offload marker attached."""
    return {**additional_kwargs, OFFLOAD_KEY: info}


def read_offload(message: ToolMessage) -> OffloadInfo | None:
    """Extract the offload marker from a tool message, or None if absent."""
    kwargs = getattr(message, "additional_kwargs", None)
    if not isinstance(kwargs, dict):
        return None
    info: object = kwargs.get(OFFLOAD_KEY)
    match info:
        # Read off the wire, so the declared shape is only trusted once path checks out.
        case {"path": str()}:
            offload = cast("OffloadInfo", info)
        case _:
            offload = None
    return offload


def _is_json_object(line: str) -> bool:
    try:
        return isinstance(json.loads(line), dict)
    except ValueError:
        return False


def sniff_offload_fmt(text: str) -> Literal["json", "jsonl", "text"]:
    """Classify an offloaded payload so the right miner (query_json/grep) is bound.

    Cheap heuristic (samples a few lines, never full-parses a big blob): a leading
    [ is treated as a JSON array; a file whose first non-empty lines are all
    JSON objects is JSONL; anything else is free text.
    """
    if text.lstrip().startswith("["):
        return "json"
    sample = [ln for ln in text.splitlines() if ln.strip()][:5]
    if sample and all(_is_json_object(ln) for ln in sample):
        return "jsonl"
    return "text"


JSONScalar = str | int | float | bool | None


class OffloadRecords(NamedTuple):
    """A payload's one record list, plus the scalar fields around it that a JSONL file drops."""

    records: list[dict[str, object]]
    metadata: dict[str, JSONScalar]


class RecordListLocation(NamedTuple):
    """A located record list, the dict key path to it, and sibling scalar metadata."""

    records: list[dict[str, object]]
    path: tuple[str, ...]
    metadata: dict[str, JSONScalar]


def decode_json_payload(output: object) -> object:
    """Decode a JSON-encoded object or array string; pass other values through unchanged."""
    if not isinstance(output, str):
        return output
    stripped = output.strip()
    if not stripped or stripped[0] not in "{[":
        return output
    try:
        return json.loads(stripped)
    except (RecursionError, ValueError):
        return output


def _walk_dot_path(payload: object, path: str) -> object:
    current: object = payload
    for segment in path.split("."):
        if not is_json_object(current) or segment not in current:
            return None
        current = current[segment]
    return current


def _collect_record_lists(
    value: object,
    path: tuple[str, ...],
    *,
    depth: int,
    max_depth: int = 4,
) -> tuple[
    list[tuple[tuple[str, ...], list[dict[str, object]]]],
    list[tuple[str, ...]],
    dict[str, JSONScalar],
]:
    """Find non-empty dict-list branches, empty-list branches, and scalar metadata."""
    if is_json_array(value):
        if not value:
            return [], [path], {}
        records = [item for item in value if is_json_object(item)]
        if len(records) == len(value):
            return [(path, records)], [], {}
        return [], [], {}
    if not is_json_object(value) or depth >= max_depth:
        return [], [], {}
    non_empty: list[tuple[tuple[str, ...], list[dict[str, object]]]] = []
    empty_paths: list[tuple[str, ...]] = []
    scalars: dict[str, JSONScalar] = {}
    prefix = ".".join(path) + "." if path else ""
    for key, item in value.items():
        if item is None or isinstance(item, (str, int, float, bool)):
            scalars[f"{prefix}{key}"] = item
            continue
        sub_non_empty, sub_empty, sub_scalars = _collect_record_lists(
            item, (*path, key), depth=depth + 1, max_depth=max_depth
        )
        non_empty.extend(sub_non_empty)
        empty_paths.extend(sub_empty)
        scalars.update(sub_scalars)
    return non_empty, empty_paths, scalars


def _location_from_array(
    items: object,
    path: tuple[str, ...],
    *,
    allow_empty: bool,
    require_all_objects: bool,
) -> RecordListLocation | None:
    if not is_json_array(items):
        return None
    records = [item for item in items if is_json_object(item)]
    if require_all_objects and items and len(records) != len(items):
        return None
    if not records and not allow_empty:
        return None
    return RecordListLocation(records=records, path=path, metadata={})


def locate_record_list(
    output: object,
    *,
    records_path: str | None = None,
    allow_empty: bool = False,
) -> RecordListLocation | None:
    """Locate the single list of dict records in a tool output or at an explicit dot-path."""
    parsed = decode_json_payload(output)
    if records_path is not None:
        return _location_from_array(
            _walk_dot_path(parsed, records_path),
            tuple(records_path.split(".")),
            allow_empty=allow_empty,
            require_all_objects=False,
        )
    if is_json_array(parsed):
        return _location_from_array(parsed, (), allow_empty=allow_empty, require_all_objects=True)
    if not is_json_object(parsed):
        return None
    non_empty, empty_paths, scalars = _collect_record_lists(parsed, (), depth=0)
    if len(non_empty) == 1:
        found_path, records = non_empty[0]
        return RecordListLocation(records=records, path=found_path, metadata=scalars)
    if not non_empty and allow_empty and len(empty_paths) == 1:
        return RecordListLocation(records=[], path=empty_paths[0], metadata=scalars)
    return None


def replace_record_list(payload: object, path: tuple[str, ...], replacement: object) -> object:
    """Return a shallow copy of payload with the list at path replaced by replacement."""
    if not path:
        return replacement
    if not is_json_object(payload):
        return payload
    head, *tail = path
    if head not in payload:
        return payload
    updated = dict(payload)
    updated[head] = replace_record_list(payload[head], tuple(tail), replacement)
    return updated


def _records_in(value: object, path: str) -> OffloadRecords | None:
    """Descend a JSON object to its single list of objects, when every other field is a scalar."""
    if is_json_array(value):
        records = [item for item in value if is_json_object(item)]
        if value and len(records) == len(value):
            return OffloadRecords(records=records, metadata={})
        return None
    if not is_json_object(value):
        return None
    scalars: dict[str, JSONScalar] = {}
    nested: list[tuple[str, object]] = []
    for key, item in value.items():
        if item is None or isinstance(item, (str, int, float, bool)):
            scalars[f"{path}{key}"] = item
        else:
            nested.append((key, item))
    if len(nested) != 1:
        return None
    key, item = nested[0]
    found = _records_in(item, f"{path}{key}.")
    if found is None:
        return None
    return OffloadRecords(records=found.records, metadata={**scalars, **found.metadata})


def extract_offload_records(text: str) -> OffloadRecords | None:
    """Split out the record list an enveloped object carries, e.g. {"data": {"messages": [...]}}.

    None for anything else: a top-level array is already queryable as-is, and an
    object holding two collections (or none) has no single record set to split out.
    """
    if not text.lstrip().startswith("{"):
        return None
    try:
        payload = json.loads(text)
    except (RecursionError, ValueError):
        return None
    return _records_in(payload, "")


def tools_for_offload(info: OffloadInfo) -> list[str]:
    """Mining tools to surface for an offload: query_json for records, grep for text.

    Tolerant of a missing/unknown fmt (defaults to grep) so it never raises on
    a marker that only satisfied read_offload's path check.
    """
    if info.get("fmt") in OFFLOAD_JSON_FORMATS:
        return [QUERY_JSON_TOOL_NAME, GREP_TOOL_NAME]
    return [GREP_TOOL_NAME]
