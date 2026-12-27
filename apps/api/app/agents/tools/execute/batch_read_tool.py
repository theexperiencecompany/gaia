"""Zero-code parallel read-only batch tool (`batch_read`).

Runs up to BATCH_READ_MAX_CALLS read-only integration/tool calls concurrently
via ``dispatch_tool`` under ``AllowedEffect.READ_ONLY`` and ``enforce_hil_policy=True``,
with optional in-process ReDoS-free filtering, projection, sorting, deduplication,
and counting powered by ``query_json_tool.apply_in_memory_query``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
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
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.execute_models import DispatchError
from app.utils.json_args import decode_json_container
from shared.py.analytics.catalog.properties import Identifier

BATCH_READ_TOOL_NAME = "batch_read"
BATCH_READ_MAX_CALLS = 8
BATCH_READ_MAX_OUTPUT_CHARS = 12_000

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


def _extract_record_list(output: object, records_path: str | None) -> list[JSONRecord] | None:
    """Locate a list of dict records from a tool output or explicit dot-path."""
    if records_path is not None:
        target = _walk_dot_path(output, records_path)
        return _as_records(target)
    if isinstance(output, list):
        return _as_records(output)
    if isinstance(output, dict):
        for key in _ENVELOPE_LIST_KEYS:
            value = output.get(key)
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


def _truncate_output(payload: dict[str, object]) -> str:
    rendered = json.dumps(payload, default=str)
    if len(rendered) <= BATCH_READ_MAX_OUTPUT_CHARS:
        return rendered
    notice = (
        f"\n\n[batch_read output truncated at {BATCH_READ_MAX_OUTPUT_CHARS} chars: "
        "narrow with fields/where/limit]"
    )
    return rendered[: BATCH_READ_MAX_OUTPUT_CHARS - len(notice)] + notice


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
    result = await dispatch_tool(
        user_id=user_id,
        tool_name=item.tool_name,
        data=item.data,
        config=item_config,
        account=item.account,
        space=space,
    )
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
