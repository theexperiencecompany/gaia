"""Universal deterministic structural slimmer for structured record lists.

Trims hypermedia/API plumbing, null/empty fields, verbose nested identity and
label objects, and oversized prose fields across all integrations (Composio and
MCP) without per-app hooks. Always runs on copies so callers can persist the
raw untouched payload losslessly before slimming the in-context view.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
from typing import TypedDict, cast

from app.agents.workspace.offload import (
    JSONScalar,
    decode_json_payload,
    locate_record_list,
    replace_record_list,
)
from app.constants.summarization import COMPACTION_MAX_OUTPUT_CHARS
from app.utils.narrowing import is_json_array, is_json_object

SLIM_MIN_RECORDS = 6
SLIM_MIN_CHARS = 8_000
MIN_PROSE_EXCERPT_CHARS = 80
MIN_TIGHT_PROSE_CHARS = 40
MAX_PROSE_EXCERPT_CHARS = 160
MAX_SMALL_LIST_PROSE_CHARS = 2_000
OVERSIZED_STRING_CHARS = 240
_MAX_SLIM_DEPTH = 6

_KEEP_URL_KEYS = frozenset(
    {
        "url",
        "html_url",
        "web_url",
        "permalink",
        "link",
        "href",
        "download_url",
    }
)
_PRESERVED_SCALAR_KEYS = _KEEP_URL_KEYS | frozenset(
    {
        "id",
        "identifier",
        "key",
        "number",
        "title",
        "name",
        "subject",
        "state",
        "status",
        "created_at",
        "updated_at",
        "created_time",
        "last_edited_time",
        "date",
        "timestamp",
    }
)
_PLUMBING_KEYS = frozenset(
    {
        "avatar_url",
        "gravatar_id",
        "node_id",
        "etag",
        "selfLink",
        "self_link",
        "_links",
        "merge_commit_sha",
        "cover",
        "banner_url",
        "thumbnail_url",
        "icon_url",
        "photo_url",
        "profile_image_url",
    }
)
_IDENTITY_CONTAINER_KEYS = frozenset(
    {
        "author",
        "user",
        "owner",
        "assignee",
        "creator",
        "created_by",
        "updated_by",
        "last_edited_by",
        "edited_by",
        "modified_by",
        "merged_by",
        "reporter",
        "sender",
        "reviewer",
        "committer",
    }
)
_IDENTITY_LIST_KEYS = frozenset(
    {
        "assignees",
        "reviewers",
        "requested_reviewers",
        "collaborators",
        "members",
        "participants",
    }
)
_IDENTITY_VALUE_KEYS = (
    "login",
    "username",
    "name",
    "display_name",
    "displayName",
    "email",
    "emailAddress",
)
_IDENTITY_PLUMBING_KEYS = frozenset(
    {
        "id",
        "node_id",
        "login",
        "username",
        "name",
        "display_name",
        "displayName",
        "email",
        "emailAddress",
        "avatar_url",
        "avatarUrl",
        "avatarUrls",
        "gravatar_id",
        "url",
        "html_url",
        "web_url",
        "type",
        "user_view_type",
        "site_admin",
        "account_id",
        "accountId",
        "active",
        "self",
        "key",
        "timeZone",
        "object",
    }
)
_LABEL_PLUMBING_KEYS = frozenset(
    {
        "id",
        "node_id",
        "name",
        "url",
        "color",
        "description",
        "default",
        "slug",
        "key",
        "self",
        "iconUrl",
    }
)
_PROSE_KEYS = frozenset(
    {
        "body",
        "description",
        "html",
        "content",
        "selftext",
        "markdown",
        "text",
    }
)
_RICH_TEXT_SPAN_KEYS = frozenset(
    {
        "plain_text",
        "text",
        "annotations",
        "marks",
        "style",
        "type",
        "href",
        "link",
        "mention",
        "equation",
    }
)
_TYPED_WRAPPER_META_KEYS = frozenset({"id", "type", "object", "has_more"})


@dataclass(frozen=True)
class SlimResult:
    """Outcome of slimming one structured list payload."""

    rendered: str
    records: list[dict[str, object]]
    record_count: int
    raw_chars: int
    slimmed_chars: int
    prose_excerpted: bool
    metadata: dict[str, JSONScalar]


def _is_plumbing_key(key: str) -> bool:
    lowered = key.lower()
    if key in _PLUMBING_KEYS or lowered in _PLUMBING_KEYS:
        return True
    return lowered.endswith("_url") and lowered not in _KEEP_URL_KEYS


def _is_identity_key_or_url(key: str) -> bool:
    return key in _IDENTITY_PLUMBING_KEYS or key.lower().endswith("_url")


class _IdentityRecord(TypedDict, total=False):
    id: object


class _LabelRecord(TypedDict, total=False):
    name: object


class _RichTextContent(TypedDict, total=False):
    content: object


class _RichTextSpan(TypedDict, total=False):
    plain_text: object
    text: object


class _ConnectionEdge(TypedDict, total=False):
    node: object


class _ConnectionWrapper(TypedDict, total=False):
    nodes: object
    edges: object


class _TypedWrapper(TypedDict, total=False):
    type: object
    has_more: object


def _collapse_identity_dict(value: object, *, force_identity_key: bool) -> str | None:
    """Collapse a verbose nested user/author dict to its clean display scalar."""
    if not is_json_object(value) or len(value) < 2:
        return None
    primary: str | None = None
    for candidate in _IDENTITY_VALUE_KEYS:
        raw = value.get(candidate)
        if isinstance(raw, str) and raw.strip():
            primary = raw.strip()
            break
    keys = list(value.keys())
    plumbing_matches = sum(1 for key in keys if _is_identity_key_or_url(key))
    if primary is None:
        identity: _IdentityRecord = cast(_IdentityRecord, value)
        raw_id = identity.get("id")
        if (
            force_identity_key
            and plumbing_matches == len(keys)
            and isinstance(raw_id, (str, int))
            and str(raw_id).strip()
        ):
            return str(raw_id).strip()
        return None
    if plumbing_matches == len(keys):
        return primary
    if force_identity_key and plumbing_matches >= len(keys) / 2:
        has_prose = any(k.lower() in _PROSE_KEYS for k in keys)
        if not has_prose:
            return primary
    return None


def _collapse_label_dict(value: Mapping[str, object]) -> str | None:
    """Collapse a small named-option or status dict (for example state or select) to its name."""
    label: _LabelRecord = cast(_LabelRecord, value)
    raw_name = label.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        return None
    if all(k in _LABEL_PLUMBING_KEYS or k.lower().endswith("_url") for k in value):
        return raw_name.strip()
    return None


def _collapse_rich_text_list(value: Sequence[object]) -> str | None:
    """Collapse a list of structured rich-text spans into their joined plain text."""
    if not value or not all(is_json_object(item) for item in value):
        return None
    parts: list[str] = []
    for item in value:
        if not is_json_object(item):
            return None
        if not all(k in _RICH_TEXT_SPAN_KEYS for k in item):
            return None
        span: _RichTextSpan = cast(_RichTextSpan, item)
        plain = span.get("plain_text")
        if isinstance(plain, str):
            parts.append(plain)
            continue
        text_obj = span.get("text")
        if is_json_object(text_obj):
            content_obj: _RichTextContent = cast(_RichTextContent, text_obj)
            raw_content = content_obj.get("content")
            if isinstance(raw_content, str):
                parts.append(raw_content)
                continue
        return None
    return "".join(parts).strip()


def _unwrap_connection(value: Mapping[str, object]) -> list[object] | None:
    """Unwrap single-key GraphQL connection wrappers ({nodes: [...]} or {edges: [{node: ...}]})."""
    if len(value) != 1:
        return None
    conn: _ConnectionWrapper = cast(_ConnectionWrapper, value)
    nodes = conn.get("nodes")
    if is_json_array(nodes):
        return nodes
    edges = conn.get("edges")
    if is_json_array(edges) and all(is_json_object(edge) and "node" in edge for edge in edges):
        typed_edges: list[_ConnectionEdge] = [
            cast(_ConnectionEdge, edge) for edge in edges if is_json_object(edge)
        ]
        return [edge["node"] for edge in typed_edges]
    return None


def _unwrap_typed_wrapper(value: Mapping[str, object]) -> tuple[bool, object]:
    """Unwrap typed property wrappers like {id, type: 'title', title: ...} into their inner value."""
    wrapper: _TypedWrapper = cast(_TypedWrapper, value)
    kind = wrapper.get("type")
    if not isinstance(kind, str) or not kind or kind not in value:
        return False, value
    if wrapper.get("has_more") is True:
        return False, value
    if not all(k == kind or k in _TYPED_WRAPPER_META_KEYS for k in value):
        return False, value
    inner = value[kind]
    if isinstance(inner, bool):
        return False, value
    return True, inner


def _collapse_id_ref_list(value: Sequence[object]) -> list[str | int] | None:
    """Collapse a list of single-key id reference dicts ([{id: ...}]) into plain id scalars."""
    if not value:
        return None
    ids: list[str | int] = []
    for item in value:
        if not is_json_object(item) or set(item.keys()) != {"id"}:
            return None
        record: _IdentityRecord = cast(_IdentityRecord, item)
        raw_id = record.get("id")
        if not isinstance(raw_id, (str, int)) or isinstance(raw_id, bool):
            return None
        ids.append(raw_id)
    return ids


def _collapse_identity_list(value: Sequence[object]) -> list[str] | None:
    if not value:
        return None
    collapsed: list[str] = []
    for item in value:
        name = _collapse_identity_dict(item, force_identity_key=True)
        if name is None:
            return None
        collapsed.append(name)
    return collapsed


def _collapse_label_list(value: Sequence[object]) -> list[str] | None:
    """Collapse verbose label/tag dict lists into plain name strings."""
    if not value:
        return None
    names: list[str] = []
    has_verbose = False
    for item in value:
        if not is_json_object(item):
            return None
        label: _LabelRecord = cast(_LabelRecord, item)
        raw_name = label.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            return None
        if len(item) >= 2:
            has_verbose = True
        if not all(k in _LABEL_PLUMBING_KEYS or k.lower().endswith("_url") for k in item):
            return None
        names.append(raw_name.strip())
    return names if has_verbose else None


def _slim_list_value(key: str, value: Sequence[object], *, depth: int) -> object:
    if not value:
        return []
    rich_text = _collapse_rich_text_list(value)
    if rich_text is not None:
        return rich_text
    if key.lower() in _IDENTITY_LIST_KEYS:
        identities = _collapse_identity_list(value)
        if identities is not None:
            return identities
    labels = _collapse_label_list(value)
    if labels is not None:
        return labels
    id_refs = _collapse_id_ref_list(value)
    if id_refs is not None:
        return id_refs
    if depth < _MAX_SLIM_DEPTH and all(is_json_object(item) for item in value):
        nested_list = [
            _slim_mapping(item, depth=depth + 1) for item in value if is_json_object(item)
        ]
        return [item for item in nested_list if item]
    return value


def _slim_value(key: str, value: object, *, depth: int) -> object:
    """Recursively slim one field value; returns None when empty/collapsible to nothing."""
    if value is None or value == {} or value == []:
        return None
    if is_json_object(value):
        return _slim_object_value(key, value, depth=depth)
    if isinstance(value, list):
        slimmed_list = _slim_list_value(key, value, depth=depth)
        return None if slimmed_list in ("", [], {}) else slimmed_list
    return value


def _slim_object_value(key: str, value: Mapping[str, object], *, depth: int) -> object:
    """Slim a nested dict: unwrap connections, typed wrappers, identity refs, and named labels."""
    connection = _unwrap_connection(value)
    if connection is not None:
        return _slim_value(key, connection, depth=depth)
    unwrapped, inner = _unwrap_typed_wrapper(value)
    if unwrapped:
        return _slim_value(key, inner, depth=depth)
    collapsed = _collapse_identity_dict(
        value, force_identity_key=(key.lower() in _IDENTITY_CONTAINER_KEYS)
    )
    if collapsed is not None:
        return collapsed
    label = _collapse_label_dict(value)
    if label is not None:
        return label
    if depth < _MAX_SLIM_DEPTH:
        nested = _slim_mapping(value, depth=depth + 1)
        return nested or None
    return value


def _slim_mapping(record: Mapping[str, object], *, depth: int = 0) -> dict[str, object]:
    """Drop null/empty fields, API plumbing keys, and verbose nested metadata objects."""
    slim: dict[str, object] = {}
    for key, value in record.items():
        if value is None or value == {} or value == [] or _is_plumbing_key(key):
            continue
        slimmed = _slim_value(key, value, depth=depth)
        if slimmed is not None and slimmed != {} and slimmed != []:
            slim[key] = slimmed
    return slim


def _excerpt_prose(text: str, max_chars: int) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max_chars - 1].rstrip() + "…"


def _is_trimmable_string(key: str, value: object, *, include_oversized: bool) -> bool:
    if not isinstance(value, str):
        return False
    lowered = key.lower()
    if lowered in _PROSE_KEYS:
        collapsed = " ".join(value.split())
        return len(collapsed) > MIN_PROSE_EXCERPT_CHARS or "\n" in value
    return (
        include_oversized
        and lowered not in _PRESERVED_SCALAR_KEYS
        and len(value) > OVERSIZED_STRING_CHARS
    )


def _water_fill_strings(
    records: list[dict[str, object]],
    *,
    target_chars: int,
    envelope_overhead: int,
    max_cap: int,
    include_oversized: bool = False,
) -> tuple[list[dict[str, object]], bool]:
    """Excerpt prose or oversized string fields uniformly across all records so they fit inline."""
    long_count = 0
    non_prose_chars = 2
    for record in records:
        skeleton: dict[str, object] = {}
        for key, value in record.items():
            if _is_trimmable_string(key, value, include_oversized=include_oversized):
                long_count += 1
                skeleton[key] = ""
                continue
            skeleton[key] = value
        non_prose_chars += len(json.dumps(skeleton, separators=(",", ":"), default=str)) + 1

    if long_count == 0:
        return records, False

    remaining = target_chars - envelope_overhead - non_prose_chars
    per_field = remaining // long_count
    # Only drop pure prose keys when non-prose fields alone already fill the budget;
    # arbitrary non-prose strings are excerpted down to MIN_TIGHT_PROSE_CHARS, never dropped.
    drop_prose = (not include_oversized) and per_field < MIN_TIGHT_PROSE_CHARS
    cap = 0 if drop_prose else min(max_cap, max(MIN_TIGHT_PROSE_CHARS, per_field))

    changed = False
    excerpted: list[dict[str, object]] = []
    for record in records:
        updated: dict[str, object] = {}
        for key, value in record.items():
            if isinstance(value, str) and _is_trimmable_string(
                key, value, include_oversized=include_oversized
            ):
                if drop_prose and key.lower() in _PROSE_KEYS:
                    changed = True
                    continue
                snippet = _excerpt_prose(value, cap)
                if snippet != value:
                    changed = True
                if snippet:
                    updated[key] = snippet
                continue
            updated[key] = value
        excerpted.append(updated)
    return excerpted, changed


def _trim_nested_strings(value: object, *, cap: int) -> tuple[object, bool]:
    """Cap oversized string values inside nested dicts/lists when a record still exceeds budget."""
    if isinstance(value, str):
        if len(value) <= cap:
            return value, False
        return _excerpt_prose(value, cap), True
    if is_json_object(value):
        changed = False
        out: dict[str, object] = {}
        for key, item in value.items():
            if key.lower() in _PRESERVED_SCALAR_KEYS and isinstance(item, str):
                out[key] = item
                continue
            trimmed, item_changed = _trim_nested_strings(item, cap=cap)
            changed = changed or item_changed
            out[key] = trimmed
        return out, changed
    if isinstance(value, list):
        changed = False
        out_list: list[object] = []
        for item in value:
            trimmed, item_changed = _trim_nested_strings(item, cap=cap)
            changed = changed or item_changed
            out_list.append(trimmed)
        return out_list, changed
    return value, False


def _fit_records_to_budget(
    records: list[dict[str, object]],
    *,
    target_chars: int,
    envelope_overhead: int,
) -> tuple[list[dict[str, object]], bool]:
    """Progressively tighten prose, oversized strings, and nested strings to fit target_chars."""
    max_cap = (
        MAX_PROSE_EXCERPT_CHARS if len(records) >= SLIM_MIN_RECORDS else MAX_SMALL_LIST_PROSE_CHARS
    )
    slimmed, changed = _water_fill_strings(
        records,
        target_chars=target_chars,
        envelope_overhead=envelope_overhead,
        max_cap=max_cap,
    )
    if len(_serialize_compact(slimmed)) + envelope_overhead <= target_chars:
        return slimmed, changed
    slimmed, more_changed = _water_fill_strings(
        slimmed,
        target_chars=target_chars,
        envelope_overhead=envelope_overhead,
        max_cap=max_cap,
        include_oversized=True,
    )
    changed = changed or more_changed
    if len(_serialize_compact(slimmed)) + envelope_overhead <= target_chars:
        return slimmed, changed
    nested_trimmed: list[dict[str, object]] = []
    for record in slimmed:
        trimmed, rec_changed = _trim_nested_strings(record, cap=MAX_PROSE_EXCERPT_CHARS)
        changed = changed or rec_changed
        nested_trimmed.append(trimmed if is_json_object(trimmed) else record)
    return nested_trimmed, changed


def _serialize_compact(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def slim_records_for_preview(
    records: list[dict[str, object]],
    *,
    budget: int,
) -> tuple[list[dict[str, object]], bool]:
    """Slim a list of dict records for bounded inline previews."""
    if not records:
        return records, False
    raw_len = len(_serialize_compact(records))
    if len(records) < SLIM_MIN_RECORDS and raw_len <= budget:
        return records, False
    slimmed = [_slim_mapping(record) for record in records]
    if len(_serialize_compact(slimmed)) <= budget:
        return slimmed, False
    return _fit_records_to_budget(slimmed, target_chars=budget, envelope_overhead=256)


def _hoist_shared_constant_fields(
    records: list[dict[str, object]],
) -> tuple[list[dict[str, object]], dict[str, JSONScalar]]:
    """Factor scalar fields identical on every record out once so large lists fit inline losslessly."""
    if len(records) < SLIM_MIN_RECORDS:
        return records, {}
    shared: dict[str, JSONScalar] = {}
    first = records[0]
    for key, val in first.items():
        if val is not None and not isinstance(val, (str, int, float, bool)):
            continue
        if all(
            key in rec and rec[key] == val and type(rec[key]) is type(val) for rec in records[1:]
        ):
            shared[key] = val
    if not shared:
        return records, {}
    hoisted = [{k: v for k, v in rec.items() if k not in shared} for rec in records]
    return hoisted, shared


def _attach_shared_fields(rebuilt: object, shared: dict[str, JSONScalar]) -> object:
    if not shared:
        return rebuilt
    if is_json_object(rebuilt):
        return {**rebuilt, "_shared_record_fields": shared}
    return {"_shared_record_fields": shared, "records": rebuilt}


def slim_structured_payload(
    content_str: str,
    *,
    max_chars: int = COMPACTION_MAX_OUTPUT_CHARS,
) -> SlimResult | None:
    """Structurally slim an oversized structured list payload; None when not applicable."""
    raw_chars = len(content_str)
    if raw_chars <= SLIM_MIN_CHARS:
        return None
    parsed = decode_json_payload(content_str)
    located = locate_record_list(parsed, allow_empty=False)
    if located is None:
        return None
    if len(located.records) < SLIM_MIN_RECORDS and raw_chars <= max_chars:
        return None

    slimmed_records = [_slim_mapping(record) for record in located.records]
    rebuilt = replace_record_list(parsed, located.path, slimmed_records)
    rendered = _serialize_compact(rebuilt)
    prose_excerpted = False

    if len(rendered) > max_chars:
        shell = replace_record_list(parsed, located.path, [])
        envelope_overhead = len(_serialize_compact(shell)) + 64
        slimmed_records, prose_excerpted = _fit_records_to_budget(
            slimmed_records,
            target_chars=max_chars,
            envelope_overhead=envelope_overhead,
        )
        if prose_excerpted:
            rebuilt = replace_record_list(parsed, located.path, slimmed_records)
            rendered = _serialize_compact(rebuilt)

    if len(rendered) > max_chars:
        hoisted_records, shared = _hoist_shared_constant_fields(slimmed_records)
        if shared:
            slimmed_records = hoisted_records
            rebuilt = _attach_shared_fields(
                replace_record_list(parsed, located.path, slimmed_records), shared
            )
            rendered = _serialize_compact(rebuilt)

    if len(rendered) >= raw_chars and not prose_excerpted:
        return None

    return SlimResult(
        rendered=rendered,
        records=slimmed_records,
        record_count=len(slimmed_records),
        raw_chars=raw_chars,
        slimmed_chars=len(rendered),
        prose_excerpted=prose_excerpted,
        metadata=located.metadata,
    )
