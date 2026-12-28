"""Zero-code parallel read-only batch tool (`batch_read`).

Runs up to BATCH_READ_MAX_CALLS read-only integration/tool calls concurrently
via ``dispatch_tool`` under ``AllowedEffect.READ_ONLY`` and ``enforce_hil_policy=True``,
with optional in-process ReDoS-free filtering, projection, sorting, deduplication,
and counting powered by ``query_json_tool.apply_in_memory_query``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
import json
from typing import Annotated, Literal, cast

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, InjectedToolCallId, tool
from pydantic import BaseModel, BeforeValidator, Field

from app.agents.tools.coding.query_json_tool import (
    InMemoryQuery,
    JSONRecord,
    apply_in_memory_query,
)
from app.agents.tools.execute.dispatch import ToolSpace, dispatch_tool
from app.agents.tools.execute.execute_tool import build_tool_space
from app.agents.tools.execute.exposure import ASK_GRANT_ENDED
from app.constants.execute import RAN_AS_ACCOUNT_KEY
from app.constants.log_tags import LogTag
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.execute_models import DispatchError
from app.utils.json_args import decode_json_container
from shared.py.analytics.catalog.properties import Identifier
from shared.py.wide_events import log

BATCH_READ_TOOL_NAME = "batch_read"
BATCH_READ_MAX_CALLS = 8
BATCH_READ_MAX_OUTPUT_CHARS = 24_000

_ENVELOPE_LIST_KEYS: tuple[str, ...] = (
    "messages",
    "events",
    "items",
    "todos",
    "issues",
    "results",
    "emails",
    "channels",
    "records",
    "files",
    "notes",
    "tasks",
    "pull_requests",
    "threads",
    "data",
)


class BatchReadCall(BaseModel):
    """One read-only tool call inside a parallel batch, with optional pure record filtering."""

    tool_name: Identifier = Field(description="Exact read-only tool name.")
    data: Annotated[
        dict[str, object],
        BeforeValidator(decode_json_container),
    ] = Field(default_factory=dict, description="Tool args matching schema ({} if none).")
    account: str | None = Field(default=None, description="Account name only when multiple exist.")
    records_path: str | None = Field(
        default=None,
        description="Optional dot-path to list of objects in output (e.g. 'data.messages').",
    )
    where: list[dict[str, object]] | None = Field(
        default=None,
        description="Optional [{field, op, value}] filters (contains/equals/not_equals/is_true/is_false/exists/gt/lt/in).",
    )
    match: Literal["all", "any"] = "all"
    fields: list[str] | None = Field(default=None, description="Optional fields to keep per item.")
    sort_by: str | None = None
    order: Literal["asc", "desc"] = "desc"
    limit: int = Field(default=50, ge=0, le=200)
    count_only: bool = False
    unique_by: str | None = None
    group_count_by: str | None = None

    def wants_query(self) -> bool:
        """Whether any in-process filter/project/sort/aggregate option was requested."""
        return any(
            (
                self.records_path is not None,
                self.where is not None,
                self.fields is not None,
                self.sort_by is not None,
                self.count_only,
                self.unique_by is not None,
                self.group_count_by is not None,
            )
        )


def _walk_dot_path(payload: object, path: str) -> object:
    current: object = payload
    for segment in path.split("."):
        if not isinstance(current, dict) or segment not in current:
            return None
        current = cast("dict[str, object]", current)[segment]
    return current


def _parse_json_output(output: object) -> object:
    """Decode JSON-encoded tool outputs (Composio tools often return JSON strings)."""
    if not isinstance(output, str):
        return output
    stripped = output.strip()
    if not stripped or stripped[0] not in "{[":
        return output
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return output


def _extract_record_list(output: object, records_path: str | None) -> list[JSONRecord] | None:
    """Locate a list of dict records from a tool output or explicit dot-path."""
    parsed = _parse_json_output(output)
    if records_path is not None:
        target = _walk_dot_path(parsed, records_path)
        return _as_records(target)
    if isinstance(parsed, list):
        return _as_records(parsed)
    if isinstance(parsed, dict):
        for key in _ENVELOPE_LIST_KEYS:
            value = parsed.get(key)
            if isinstance(value, list):
                return _as_records(value)
            if isinstance(value, dict):
                nested = _extract_record_list(value, None)
                if nested is not None:
                    return nested
    return None


def _as_records(value: object) -> list[JSONRecord] | None:
    if not isinstance(value, list):
        return None
    return [cast("JSONRecord", item) for item in value if isinstance(item, dict)]


def _apply_optional_query(call: BatchReadCall, output: object) -> tuple[object, str | None]:
    if not call.wants_query():
        return output, None
    records = _extract_record_list(output, call.records_path)
    if records is None:
        return None, "output did not contain a record list to filter/project"
    queried, err = apply_in_memory_query(
        records,
        InMemoryQuery(
            where=call.where,
            match=call.match,
            fields=call.fields,
            sort_by=call.sort_by,
            order=call.order,
            limit=call.limit,
            count_only=call.count_only,
            unique_by=call.unique_by,
            group_count_by=call.group_count_by,
        ),
    )
    if err is not None:
        return None, err
    return queried, None


def _error_json(error: DispatchError) -> str:
    return json.dumps(
        {"ok": False, "error": str(error.kind), "detail": error.detail, "next": error.hint}
    )


def _trim_record_list(
    items: Sequence[object],
    budget: int,
) -> tuple[list[object], int] | None:
    """Greedily pack complete items from a list to fit within ``budget`` JSON chars."""
    kept: list[object] = []
    used = 2  # "[]"
    for item in items:
        piece_len = len(json.dumps(item, default=str)) + (2 if kept else 0)
        if used + piece_len > budget:
            break
        kept.append(item)
        used += piece_len
    if not kept:
        return None
    return kept, len(items)


def _truncate_item_output(output: object, budget: int) -> tuple[object, dict[str, object]]:
    """Shrink one batch item's output to fit ``budget`` while keeping valid JSON structure."""
    parsed = _parse_json_output(output)
    if isinstance(parsed, list):
        trimmed = _trim_record_list(parsed, budget)
        if trimmed is not None:
            kept, total = trimmed
            return kept, {"truncated": True, "kept_items": len(kept), "total_items": total}
    if isinstance(parsed, dict):
        for key in _ENVELOPE_LIST_KEYS:
            value = parsed.get(key)
            if isinstance(value, list):
                shell = {k: v for k, v in parsed.items() if k != key}
                shell_len = len(json.dumps(shell, default=str)) + len(key) + 8
                trimmed = _trim_record_list(value, max(64, budget - shell_len))
                if trimmed is not None:
                    kept, total = trimmed
                    return (
                        {**shell, key: kept},
                        {"truncated": True, "kept_items": len(kept), "total_items": total},
                    )
            elif key == "data" and isinstance(value, dict):
                nested_data = cast("dict[str, object]", value)
                outer_shell = {k: v for k, v in parsed.items() if k != "data"}
                outer_len = len(json.dumps(outer_shell, default=str)) + 16
                inner_out, meta = _truncate_item_output(nested_data, max(128, budget - outer_len))
                if meta.get("kept_items") is not None:
                    return {**outer_shell, "data": inner_out}, meta

    raw = json.dumps(parsed, default=str)
    preview_cap = max(64, budget - 48)
    if len(raw) <= preview_cap:
        return parsed, {}
    return raw[:preview_cap] + "...[truncated]", {"truncated": True}


def _allocate_item_budgets(sizes: list[int], total_budget: int) -> list[int]:
    """Water-filling budget split so small sibling items keep 100% of their output."""
    n = len(sizes)
    budgets = [0] * n
    remaining = total_budget
    unassigned = sorted(range(n), key=lambda idx: sizes[idx])
    for pos, idx in enumerate(unassigned):
        share = remaining // (n - pos)
        if sizes[idx] <= share:
            budgets[idx] = sizes[idx]
            remaining -= sizes[idx]
        else:
            for rest_idx in unassigned[pos:]:
                budgets[rest_idx] = share
            break
    return budgets


def _truncate_output(payload: dict[str, object]) -> str:
    rendered = json.dumps(payload, default=str)
    if len(rendered) <= BATCH_READ_MAX_OUTPUT_CHARS:
        return rendered

    notice = (
        f"batch_read output truncated at {BATCH_READ_MAX_OUTPUT_CHARS} chars: "
        "narrow with fields/where/limit"
    )
    raw_results = payload.get("results")
    if isinstance(raw_results, list) and raw_results:
        entries = [cast("dict[str, object]", r) for r in raw_results if isinstance(r, dict)]
        envelope_overhead = len(notice) + 128 + 4 * len(entries)
        total_budget = max(512, BATCH_READ_MAX_OUTPUT_CHARS - envelope_overhead)
        sizes = [len(json.dumps(entry, default=str)) for entry in entries]
        budgets = _allocate_item_budgets(sizes, total_budget)

        trimmed_results: list[dict[str, object]] = []
        for entry, size, budget in zip(entries, sizes, budgets, strict=True):
            if size <= budget or "output" not in entry:
                trimmed_results.append(entry)
                continue
            shell = {k: v for k, v in entry.items() if k != "output"}
            meta_overhead = len(json.dumps(shell, default=str)) + 96
            shrunk_output, meta = _truncate_item_output(
                entry["output"],
                max(128, budget - meta_overhead),
            )
            trimmed_results.append({**shell, "output": shrunk_output, **meta})

        trimmed_payload = {
            "ok": payload.get("ok", False),
            "truncated": True,
            "notice": notice,
            "results": trimmed_results,
        }
        final = json.dumps(trimmed_payload, default=str)
        if len(final) <= BATCH_READ_MAX_OUTPUT_CHARS:
            return final

    fallback_notice = f"\n\n[{notice}]"
    return rendered[: BATCH_READ_MAX_OUTPUT_CHARS - len(fallback_notice)] + fallback_notice


async def _run_batch_item(
    index: int,
    item: BatchReadCall,
    *,
    user_id: str | None,
    config: RunnableConfig,
    tool_call_id: str,
    space: ToolSpace,
) -> dict[str, object]:
    item_config: RunnableConfig = {
        **config,
        "configurable": {
            **config.get("configurable", {}),
            "execute_call_id": f"{tool_call_id}:{index}",
        },
    }
    try:
        result = await dispatch_tool(
            user_id=user_id,
            tool_name=item.tool_name,
            data=item.data,
            config=item_config,
            account=item.account,
            space=space,
        )
    except Exception as exc:
        log.warning(
            f"{LogTag.TOOL} batch_read item raised unexpectedly; preserving sibling results",
            tool_name=item.tool_name,
            index=index,
            error_type=type(exc).__name__,
            error=str(exc),
        )
        return {
            "index": index,
            "tool_name": item.tool_name,
            "ok": False,
            "error": type(exc).__name__,
            "detail": str(exc),
        }
    if result.error is not None:
        return {
            "index": index,
            "tool_name": result.resolved_name,
            "ok": False,
            "error": str(result.error.kind),
            "detail": result.error.detail,
            "next": result.error.hint,
        }
    output, query_err = _apply_optional_query(item, result.output)
    if query_err is not None:
        return {
            "index": index,
            "tool_name": result.resolved_name,
            "ok": False,
            "error": "invalid_query",
            "detail": query_err,
        }
    entry: dict[str, object] = {
        "index": index,
        "tool_name": result.resolved_name,
        "ok": True,
        "output": output,
    }
    if result.account is not None:
        entry[RAN_AS_ACCOUNT_KEY] = result.account
    return entry


def build_batch_read_tool(scoped_tools: Mapping[str, BaseTool] | None = None) -> BaseTool:
    """Build a parallel read-only batch tool confined to ``scoped_tools`` (None = executor registry)."""

    @tool(BATCH_READ_TOOL_NAME)
    async def batch_read(
        config: RunnableConfig,
        tool_call_id: Annotated[str, InjectedToolCallId],
        calls: Annotated[
            list[BatchReadCall],
            f"1 to {BATCH_READ_MAX_CALLS} read-only tool calls to run in parallel.",
        ],
    ) -> str:
        """Run up to 8 read-only tool calls in parallel with optional pure filtering/projection.

        Read-only by construction: any write, delete, send, or approval-requiring tool is refused.
        Use for cross-app sweeps, triage, or multi-source lookups instead of serial execute() calls.
        For large list tools (GitHub PRs/issues, Gmail, Linear), pass fields=[...] to drop huge bodies so every item fits without truncation.
        """
        if not calls:
            return json.dumps({"ok": False, "error": "invalid_args", "detail": "calls is empty"})
        if len(calls) > BATCH_READ_MAX_CALLS:
            return json.dumps(
                {
                    "ok": False,
                    "error": "invalid_args",
                    "detail": f"batch_read allows at most {BATCH_READ_MAX_CALLS} calls (got {len(calls)}).",
                }
            )
        configurable: AgentConfigurable = agent_configurable(config)
        space = await build_tool_space(
            configurable,
            scoped_tools,
            force_read_only=True,
            enforce_hil_policy=True,
        )
        if space is None:
            return _error_json(ASK_GRANT_ENDED)
        user_id = configurable.get("user_id")
        results = await asyncio.gather(
            *(
                _run_batch_item(
                    idx,
                    item,
                    user_id=user_id,
                    config=config,
                    tool_call_id=tool_call_id,
                    space=space,
                )
                for idx, item in enumerate(calls)
            )
        )
        return _truncate_output({"ok": all(r["ok"] for r in results), "results": results})

    return batch_read


batch_read = build_batch_read_tool()
