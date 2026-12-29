"""`query_json` tool — filter/project/aggregate an offloaded JSON/JSONL file.

Runs entirely in the API process over the parsed records: filter by field
conditions, project fields, sort, limit, count, dedupe, group-count. It is safe
by construction — pure dict/list operations with no code execution, no file or
network access beyond the one workspace file, and bounded input/output. This is
the in-process, sandbox-free replacement for running `jq` on the host.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Annotated, TypeAliasType, cast

from langchain_core.runnables.config import RunnableConfig
from langchain_core.tools import tool
from pydantic import BaseModel

from app.agents.tools.coding._context import canonical_rel, get_session_id, get_user_id
from app.agents.workspace.offload import locate_record_list
from app.constants.log_tags import LogTag
from app.constants.offload import (
    MAX_FILTER_OUTPUT_CHARS,
    MAX_QUERY_CONCURRENCY,
    MAX_QUERY_INPUT_BYTES,
    MAX_QUERY_RECORDS,
)
from app.decorators import with_doc, with_rate_limiting
from app.services.storage import FsOps, fs_timer, resolve_user_file
from app.templates.docstrings.coding_tools_docs import QUERY_JSON_TOOL
from app.utils.concurrency import loop_bound_semaphore
from shared.py.wide_events import log

# Condition operators. All are pure comparisons over already-parsed JSON values —
# note there is deliberately no regex op (ReDoS can't be killed in-process); use
# `grep` for regex/free-text.
JSONScalar = str | int | float | bool | None
# Recursive, because a parsed JSON value nests arbitrarily deep.
JSONValue = TypeAliasType("JSONValue", "JSONScalar | dict[str, JSONValue] | list[JSONValue]")
# One record from the queried file. The keys are the user's data, not a schema we
# control, so the value type stays JSONValue rather than a named shape.
JSONRecord = dict[str, JSONValue]


class _Condition(BaseModel):
    """One LLM-supplied filter; the tool schema leaves its shape open, so op is checked against _OPS."""

    field: object = None
    op: object = None
    value: object = None


def _hashable(value: JSONValue) -> JSONScalar:
    """A stable hashable key for grouping/dedup — list/dict fields become a JSON string."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return json.dumps(value, sort_keys=True, default=str)


def _sort_key(value: JSONValue) -> tuple[int, int | float | bool | str]:
    """Type-ranked key so heterogeneous field values never compare across types."""
    if value is None:
        return (0, 0)
    if isinstance(value, bool):  # bool before int (bool is an int subclass)
        return (1, value)
    if isinstance(value, (int, float)):
        return (2, value)
    if isinstance(value, str):
        return (3, value)
    return (4, json.dumps(value, sort_keys=True, default=str))


@tool
@with_rate_limiting("workspace_query_json")
@with_doc(QUERY_JSON_TOOL)
async def query_json(
    config: RunnableConfig,
    path: Annotated[str, "Workspace JSON/JSONL path (relative = session scratch)"],
    where: Annotated[
        # An LLM-supplied filter bag, so the condition shape stays an unnamed dict:
        # naming it would publish a per-property JSON schema to the model and change
        # the tool contract. `op` is validated against _OPS below.
        list[dict[str, object]] | None,
        "[{field, op, value}]; op: contains, equals, not_equals, is_true, is_false, exists, gt, lt, in",
    ] = None,
    match: Annotated[str, "'all' (AND) or 'any' (OR)"] = "all",
    fields: Annotated[list[str] | None, "Fields to keep (None = all)"] = None,
    sort_by: Annotated[str | None, "Sort field"] = None,
    order: Annotated[str, "'asc' or 'desc'"] = "desc",
    limit: Annotated[int, "Max records"] = 50,
    count_only: Annotated[bool, "Count only"] = False,
    unique_by: Annotated[str | None, "Dedupe field"] = None,
    group_count_by: Annotated[str | None, "Group-count field"] = None,
) -> str:
    """Query a workspace JSON/JSONL file: filter, project, sort, count, dedupe, group."""
    log.set(tool={"name": "query_json", "action": "query"})
    try:
        user_id = get_user_id(config)
        abs_path, rel = canonical_rel(path, session_id=get_session_id(config))
    except ValueError as e:
        return f"Error: {e}"

    if match not in ("all", "any"):
        return "Error: match must be 'all' or 'any'"
    conditions = [_Condition.model_validate(c) for c in where or []]
    bad_ops = [c.op for c in conditions if c.op not in _OPS]
    if bad_ops:
        return f"Error: unknown filter op(s) {bad_ops}; allowed: {sorted(_OPS)}"

    try:
        # Hold a concurrency slot across the read + query so only a bounded number
        # of large record sets are alive at once (cap total memory).
        async with (
            loop_bound_semaphore("query_json", MAX_QUERY_CONCURRENCY),
            fs_timer(FsOps.TOOL_QUERY_JSON),
        ):
            target = await resolve_user_file(user_id, rel)
            records, dropped, truncated = await asyncio.to_thread(_load_records, target)
            requested = set(fields or [])
            requested.update(
                c.field for c in conditions if isinstance(c.field, str) and c.op != "exists"
            )
            for single in (group_count_by, sort_by, unique_by):
                if single:
                    requested.add(single)
            missing, available = _missing_fields(records, requested)
            if missing:
                return _missing_field_error(path, missing, available, truncated=truncated)
            result = _apply_query(
                records,
                _Query(
                    where=conditions,
                    match=match,
                    fields=fields,
                    sort_by=sort_by,
                    order=order,
                    limit=limit,
                    count_only=count_only,
                    unique_by=unique_by,
                    group_count_by=group_count_by,
                ),
            )
    except FileNotFoundError:
        return f"Error: file not found at {abs_path}"
    except Exception as e:
        log.error(f"{LogTag.SANDBOX} query_json failed", error_type=type(e).__name__, exc_info=True)
        return f"Error running query_json: {e}"

    return _format_result(result, dropped=dropped, truncated=truncated)


def _unwrap_single_envelope(
    records: list[JSONRecord], *, truncated: bool
) -> tuple[list[JSONRecord], bool]:
    """Unwrap a single enveloped JSON object (such as a Composio data wrapper) into its record list."""
    if len(records) != 1:
        return records, truncated
    located = locate_record_list(records[0], allow_empty=False)
    if located is None or not located.path:
        return records, truncated
    unwrapped: list[JSONRecord] = [
        {str(k): cast("JSONValue", v) for k, v in rec.items()} for rec in located.records
    ]
    if len(unwrapped) > MAX_QUERY_RECORDS:
        return unwrapped[:MAX_QUERY_RECORDS], True
    return unwrapped, truncated


def _load_json_array(text: str, *, truncated: bool) -> tuple[list[JSONRecord], int, bool]:
    try:
        data = cast("JSONValue", json.loads(text))
    except (RecursionError, ValueError):
        return [], 0, True
    records = [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
    if len(records) > MAX_QUERY_RECORDS:
        return records[:MAX_QUERY_RECORDS], 0, True
    return records, 0, truncated


def _load_jsonl_records(text: str, *, truncated: bool) -> tuple[list[JSONRecord], int, bool]:
    records: list[JSONRecord] = []
    dropped = 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = cast("JSONValue", json.loads(line))
        except (RecursionError, ValueError):
            dropped += 1
            continue
        if isinstance(obj, dict):
            records.append(obj)
        else:
            dropped += 1
        if len(records) >= MAX_QUERY_RECORDS:
            return records, dropped, True
    return records, dropped, truncated


def _load_records(target: Path) -> tuple[list[JSONRecord], int, bool]:
    """Read a JSON-array, JSON-object envelope, or JSONL file into dict records (bounded).

    Reads AT MOST MAX_QUERY_INPUT_BYTES (never the whole file — a multi-GB file
    would OOM the process) and parses AT MOST MAX_QUERY_RECORDS records.
    """
    with target.open("rb") as fh:
        raw = fh.read(MAX_QUERY_INPUT_BYTES + 1)  # cap+1 to detect overflow, no more
    truncated = len(raw) > MAX_QUERY_INPUT_BYTES
    text = raw[:MAX_QUERY_INPUT_BYTES].decode("utf-8", "replace")
    stripped = text.lstrip()

    if stripped.startswith("["):
        return _load_json_array(text, truncated=truncated)

    records, dropped, truncated = _load_jsonl_records(text, truncated=truncated)
    if not records and stripped.startswith("{"):
        try:
            obj = cast("JSONValue", json.loads(text))
        except (RecursionError, ValueError):
            return records, dropped, truncated
        if isinstance(obj, dict):
            records, truncated = _unwrap_single_envelope([obj], truncated=truncated)
            return records, 0, truncated

    if dropped == 0 and len(records) == 1:
        records, truncated = _unwrap_single_envelope(records, truncated=truncated)
    return records, dropped, truncated


def _contains(actual: object, value: object) -> bool:
    """Whether a string field holds value, case-insensitively; value=None must not become the literal "none"."""
    return value is not None and isinstance(actual, str) and str(value).lower() in actual.lower()


def _ordered(actual: object, value: object, *, greater: bool) -> bool:
    """Compare two numbers or two strings; any other pairing is not ordered, hence False."""
    if isinstance(actual, int | float) and isinstance(value, int | float):
        return bool(actual > value if greater else actual < value)
    if isinstance(actual, str) and isinstance(value, str):
        return actual > value if greater else actual < value
    return False


# Each op reads (the field is present, its value, the condition's value). is_true and is_false
# need presence: a missing field is neither true nor false.
_PREDICATES: dict[str, Callable[[bool, object, object], bool]] = {
    "exists": lambda present, _actual, _value: present,
    "is_true": lambda present, actual, _value: present and bool(actual),
    "is_false": lambda present, actual, _value: present and not bool(actual),
    "equals": lambda _present, actual, value: bool(actual == value),
    "not_equals": lambda _present, actual, value: bool(actual != value),
    "contains": lambda _present, actual, value: _contains(actual, value),
    "in": lambda _present, actual, value: isinstance(actual, list) and value in actual,
    "gt": lambda _present, actual, value: _ordered(actual, value, greater=True),
    "lt": lambda _present, actual, value: _ordered(actual, value, greater=False),
}
_OPS = frozenset(_PREDICATES)


def _match_condition(record: JSONRecord, cond: _Condition) -> bool:
    field = cond.field
    present = isinstance(field, str) and field in record
    actual = record.get(field) if isinstance(field, str) else None
    predicate = _PREDICATES.get(cond.op) if isinstance(cond.op, str) else None
    return predicate is not None and predicate(present, actual, cond.value)


def _match_record(record: JSONRecord, where: list[_Condition], match: str) -> bool:
    if not where:
        return True
    results = (_match_condition(record, c) for c in where)
    return all(results) if match == "all" else any(results)


def _missing_fields(records: list[JSONRecord], requested: set[str]) -> tuple[list[str], list[str]]:
    """Requested fields no record carries, plus the field names records do carry (bounded)."""
    if not records or not requested:
        return [], []
    available = sorted({key for record in records for key in record})
    return sorted(requested - set(available)), available[:50]


def _missing_field_error(
    path: str, missing: list[str], available: list[str], *, truncated: bool
) -> str:
    """Unknown-field error text, bounded like every other query_json output."""
    where = "the loaded records" if truncated else path
    text = (
        f"Error: no such field(s) in {where}: {', '.join(missing)}. "
        f"Available fields: {', '.join(available)}"
    )
    if truncated:
        text += " [input truncated (file too large): results may be incomplete]"
    if len(text) > MAX_FILTER_OUTPUT_CHARS:
        text = (
            text[:MAX_FILTER_OUTPUT_CHARS]
            + f"\n\n[output truncated at {MAX_FILTER_OUTPUT_CHARS} chars: "
            "narrow the filter or lower limit]"
        )
    return text


@dataclass(frozen=True)
class _Query:
    """What to filter, group, order and return from the records."""

    where: list[_Condition]
    match: str
    fields: list[str] | None
    sort_by: str | None
    order: str
    limit: int
    count_only: bool
    unique_by: str | None
    group_count_by: str | None


def _apply_query(records: list[JSONRecord], query: _Query) -> dict[str, int] | list[JSONRecord]:
    matched = [r for r in records if _match_record(r, query.where, query.match)]

    if query.count_only:
        return {"count": len(matched)}

    if query.group_count_by:
        counts: dict[JSONScalar, int] = {}
        originals: dict[JSONScalar, JSONValue] = {}
        for r in matched:
            v = r.get(query.group_count_by)
            k = _hashable(v)  # list/dict values would be unhashable otherwise
            counts[k] = counts.get(k, 0) + 1
            originals.setdefault(k, v)
        by_count = sorted(counts.items(), key=lambda item: item[1], reverse=True)
        return [{"value": originals[k], "count": n} for k, n in by_count]

    if query.unique_by:
        seen: set[JSONScalar] = set()
        deduped = []
        for r in matched:
            key = _hashable(r.get(query.unique_by))
            if key not in seen:
                seen.add(key)
                deduped.append(r)
        matched = deduped

    if query.sort_by:
        matched.sort(key=lambda r: _sort_key(r.get(query.sort_by)), reverse=(query.order == "desc"))

    matched = matched[
        : max(0, query.limit)
    ]  # query.limit<=0 -> empty (query.count_only exists for counts)

    if query.fields:
        matched = [{k: r.get(k) for k in query.fields} for r in matched]
    return matched


@dataclass(frozen=True)
class InMemoryQuery:
    """Parameters for running the pure JSON record query engine in memory."""

    where: list[dict[str, object]] | None = None
    match: str = "all"
    fields: list[str] | None = None
    sort_by: str | None = None
    order: str = "desc"
    limit: int = 50
    count_only: bool = False
    unique_by: str | None = None
    group_count_by: str | None = None


def apply_in_memory_query(
    records: list[JSONRecord],
    spec: InMemoryQuery,
) -> tuple[dict[str, int] | list[JSONRecord] | None, str | None]:
    """Validate and run the pure in-memory filter/project/sort/aggregate engine over JSON records."""
    if spec.match not in ("all", "any"):
        return None, "match must be 'all' or 'any'"
    conditions = [_Condition.model_validate(c) for c in spec.where or []]
    bad_ops = [c.op for c in conditions if c.op not in _OPS]
    if bad_ops:
        return None, f"unknown filter op(s) {bad_ops}; allowed: {sorted(_OPS)}"
    result = _apply_query(
        records,
        _Query(
            where=conditions,
            match=spec.match,
            fields=spec.fields,
            sort_by=spec.sort_by,
            order=spec.order,
            limit=spec.limit,
            count_only=spec.count_only,
            unique_by=spec.unique_by,
            group_count_by=spec.group_count_by,
        ),
    )
    return result, None


def _format_result(
    result: dict[str, int] | list[JSONRecord], *, dropped: int, truncated: bool
) -> str:
    if isinstance(result, dict):  # count_only
        body = json.dumps(result)
    elif not result:
        body = "(no matches)"
    else:
        body = "\n".join(json.dumps(r, default=str) for r in result)

    notes = []
    if truncated:
        notes.append("input truncated (file too large): results may be incomplete")
    if dropped:
        notes.append(f"{dropped} unparseable line(s) skipped")
    if len(body) > MAX_FILTER_OUTPUT_CHARS:
        body = body[:MAX_FILTER_OUTPUT_CHARS]
        notes.append(
            f"output truncated at {MAX_FILTER_OUTPUT_CHARS} chars: narrow the filter or lower limit"
        )

    return body + ("\n\n[" + "; ".join(notes) + "]" if notes else "")
