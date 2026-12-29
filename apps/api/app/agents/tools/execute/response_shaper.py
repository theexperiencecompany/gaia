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

from app.agents.workspace.offload import (
    JSONScalar,
    decode_json_payload,
    locate_record_list,
    replace_record_list,
)
from app.constants.summarization import COMPACTION_MAX_OUTPUT_CHARS
from app.utils.narrowing import is_json_object

SLIM_MIN_RECORDS = 6
SLIM_MIN_CHARS = 8_000
MIN_PROSE_EXCERPT_CHARS = 80
MAX_PROSE_EXCERPT_CHARS = 160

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
    if primary is None:
        return None
    keys = list(value.keys())
    plumbing_matches = sum(1 for key in keys if _is_identity_key_or_url(key))
    if plumbing_matches == len(keys):
        return primary
    if force_identity_key and plumbing_matches >= len(keys) / 2:
        has_prose = any(k.lower() in _PROSE_KEYS for k in keys)
        if not has_prose:
            return primary
    return None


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
        raw_name = item.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            return None
        if len(item) >= 2:
            has_verbose = True
        if not all(k in _LABEL_PLUMBING_KEYS or k.lower().endswith("_url") for k in item):
            return None
        names.append(raw_name.strip())
    return names if has_verbose else None


def _slim_list_value(key: str, value: Sequence[object], *, depth: int) -> object:
    if key.lower() in _IDENTITY_LIST_KEYS:
        identities = _collapse_identity_list(value)
        if identities is not None:
            return identities
    labels = _collapse_label_list(value)
    if labels is not None:
        return labels
    if depth < 1 and all(is_json_object(item) for item in value):
        nested_list = [
            _slim_mapping(item, depth=depth + 1) for item in value if is_json_object(item)
        ]
        return [item for item in nested_list if item]
    return value


def _slim_mapping(record: Mapping[str, object], *, depth: int = 0) -> dict[str, object]:
    """Drop null/empty fields, API plumbing keys, and verbose identity/label objects."""
    slim: dict[str, object] = {}
    for key, value in record.items():
        if value is None or value == {} or value == [] or _is_plumbing_key(key):
            continue
        if is_json_object(value):
            collapsed = _collapse_identity_dict(
                value, force_identity_key=(key.lower() in _IDENTITY_CONTAINER_KEYS)
            )
            if collapsed is not None:
                slim[key] = collapsed
            elif depth < 2:
                nested = _slim_mapping(value, depth=depth + 1)
                if nested:
                    slim[key] = nested
            else:
                slim[key] = value
            continue
        if isinstance(value, list):
            slim[key] = _slim_list_value(key, value, depth=depth)
            continue
        slim[key] = value
    return slim


def _excerpt_prose(text: str, max_chars: int) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_chars:
        return collapsed
    return collapsed[: max_chars - 1].rstrip() + "…"


def _water_fill_prose(
    records: list[dict[str, object]],
    *,
    target_chars: int,
    envelope_overhead: int,
) -> tuple[list[dict[str, object]], bool]:
    """Excerpt prose fields uniformly across all records so every item fits inline."""
    long_prose_count = 0
    non_prose_chars = 2
    for record in records:
        skeleton: dict[str, object] = {}
        for key, value in record.items():
            if key.lower() in _PROSE_KEYS and isinstance(value, str):
                collapsed = " ".join(value.split())
                if len(collapsed) > MIN_PROSE_EXCERPT_CHARS or "\n" in value:
                    long_prose_count += 1
                    skeleton[key] = ""
                    continue
            skeleton[key] = value
        non_prose_chars += len(json.dumps(skeleton, separators=(",", ":"), default=str)) + 1

    if long_prose_count == 0:
        return records, False

    remaining = max(0, target_chars - envelope_overhead - non_prose_chars)
    cap = max(
        MIN_PROSE_EXCERPT_CHARS,
        min(MAX_PROSE_EXCERPT_CHARS, remaining // long_prose_count),
    )

    changed = False
    excerpted: list[dict[str, object]] = []
    for record in records:
        updated: dict[str, object] = {}
        for key, value in record.items():
            if key.lower() in _PROSE_KEYS and isinstance(value, str):
                snippet = _excerpt_prose(value, cap)
                if snippet != value:
                    changed = True
                if snippet:
                    updated[key] = snippet
                continue
            updated[key] = value
        excerpted.append(updated)
    return excerpted, changed


def _serialize_compact(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def slim_records_for_preview(
    records: list[dict[str, object]],
    *,
    budget: int,
) -> tuple[list[dict[str, object]], bool]:
    """Slim a list of dict records for bounded inline previews."""
    if len(records) < SLIM_MIN_RECORDS:
        return records, False
    slimmed = [_slim_mapping(record) for record in records]
    rendered_len = len(_serialize_compact(slimmed))
    if rendered_len <= budget:
        return slimmed, False
    return _water_fill_prose(slimmed, target_chars=budget, envelope_overhead=256)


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
    if located is None or len(located.records) < SLIM_MIN_RECORDS:
        return None

    slimmed_records = [_slim_mapping(record) for record in located.records]
    rebuilt = replace_record_list(parsed, located.path, slimmed_records)
    rendered = _serialize_compact(rebuilt)
    prose_excerpted = False

    if len(rendered) > max_chars:
        shell = replace_record_list(parsed, located.path, [])
        envelope_overhead = len(_serialize_compact(shell)) + 64
        slimmed_records, prose_excerpted = _water_fill_prose(
            slimmed_records,
            target_chars=max_chars,
            envelope_overhead=envelope_overhead,
        )
        if prose_excerpted:
            rebuilt = replace_record_list(parsed, located.path, slimmed_records)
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
