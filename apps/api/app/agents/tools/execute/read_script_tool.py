"""Zero-capability read-only Rust micro-runtime (`run_read_script`) via `pydantic-monty`.

Runs short Python data-shaping / cross-app read scripts inside Pydantic's
Rust-compiled micro-VM subprocess pool with ZERO OS, filesystem, network,
environment, or write access, hard CPU/RAM/recursion/sleep/suspension caps,
and a single host callback ``read_tool(tool_name, data=None, account=None)``
enforced at ``dispatch_tool`` with ``AllowedEffect.READ_ONLY`` and
``enforce_hil_policy=True``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
import json
from typing import TYPE_CHECKING, Annotated
import weakref

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, InjectedToolCallId, tool

from app.agents.tools.execute.dispatch import ToolSpace, dispatch_tool
from app.agents.tools.execute.execute_tool import build_tool_space
from app.agents.tools.execute.exposure import ASK_GRANT_ENDED
from app.constants.log_tags import LogTag
from app.models.agent_models import AgentConfigurable, agent_configurable
from app.models.execute_models import DispatchError
from shared.py.wide_events import log

if TYPE_CHECKING:
    from pydantic_monty import AsyncMonty

READ_SCRIPT_TOOL_NAME = "run_read_script"
READ_SCRIPT_MAX_CODE_CHARS = 8_000
READ_SCRIPT_MAX_TOOL_CALLS = 15
READ_SCRIPT_MAX_OUTPUT_CHARS = 12_000
READ_SCRIPT_WALL_TIMEOUT_SECONDS = 30.0
READ_SCRIPT_FEED_DURATION_SECS = 10.0
READ_SCRIPT_TURN_DURATION_SECS = 2.0
READ_SCRIPT_MAX_MEMORY_BYTES = 16 * 1024 * 1024
READ_SCRIPT_MAX_RECURSION_DEPTH = 64
READ_SCRIPT_MAX_SUSPENSIONS = 32

_POOLS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, AsyncMonty] = (
    weakref.WeakKeyDictionary()
)
_POOL_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    weakref.WeakKeyDictionary()
)


async def _get_monty_pool() -> AsyncMonty:
    """Return the active per-loop AsyncMonty worker pool, starting it lazily on first use."""
    loop = asyncio.get_running_loop()
    existing = _POOLS.get(loop)
    if existing is not None:
        return existing
    lock = _POOL_LOCKS.setdefault(loop, asyncio.Lock())
    async with lock:
        existing = _POOLS.get(loop)
        if existing is not None:
            return existing
        from pydantic_monty import (  # noqa: PLC0415 -- keep startup/import cost at 0ms
            AsyncMonty,
        )

        pool = AsyncMonty(min_processes=1, max_processes=4, pre_warm=1)
        await pool.__aenter__()
        _POOLS[loop] = pool
        return pool


async def close_read_script_pool() -> None:
    """Shut down the current event loop's Monty pool if one was started."""
    loop = asyncio.get_running_loop()
    pool = _POOLS.pop(loop, None)
    if pool is not None:
        await pool.__aexit__(None, None, None)


def _json_safe(value: object) -> object:
    """Coerce arbitrary tool outputs into plain JSON-compatible primitives for Monty."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return json.loads(json.dumps(value, default=str))


def _error_json(error: DispatchError) -> str:
    return json.dumps(
        {"ok": False, "error": str(error.kind), "detail": error.detail, "next": error.hint}
    )


def _truncate_output(payload: dict[str, object]) -> str:
    rendered = json.dumps(payload, default=str)
    if len(rendered) <= READ_SCRIPT_MAX_OUTPUT_CHARS:
        return rendered
    notice = (
        f"\n\n[run_read_script output truncated at {READ_SCRIPT_MAX_OUTPUT_CHARS} chars: "
        "return only the filtered fields or summary]"
    )
    return rendered[: READ_SCRIPT_MAX_OUTPUT_CHARS - len(notice)] + notice


def _make_read_callback(
    *,
    user_id: str | None,
    config: RunnableConfig,
    tool_call_id: str,
    space: ToolSpace,
    counter: list[int],
) -> Callable[..., Awaitable[object]]:
    async def read_tool(
        tool_name: object,
        data: object = None,
        account: object = None,
    ) -> object:
        if not isinstance(tool_name, str) or not tool_name.strip():
            raise ValueError("read_tool requires a non-empty string tool_name.")
        if data is not None and not isinstance(data, dict):
            raise ValueError("read_tool data must be a dict or None.")
        if account is not None and not isinstance(account, str):
            raise ValueError("read_tool account must be a string or None.")
        counter[0] += 1
        call_index = counter[0]
        if call_index > READ_SCRIPT_MAX_TOOL_CALLS:
            raise RuntimeError(
                f"Read call limit exceeded (max {READ_SCRIPT_MAX_TOOL_CALLS} calls per script)."
            )
        call_config: RunnableConfig = {
            **config,
            "configurable": {
                **config.get("configurable", {}),
                "execute_call_id": f"{tool_call_id}:r{call_index}",
            },
        }
        result = await dispatch_tool(
            user_id=user_id,
            tool_name=tool_name,
            data=dict(data) if data is not None else {},
            config=call_config,
            account=account,
            space=space,
        )
        if result.error is not None:
            raise RuntimeError(f"{result.error.kind}: {result.error.detail}")
        return _json_safe(result.output)

    return read_tool


def build_read_script_tool(scoped_tools: Mapping[str, BaseTool] | None = None) -> BaseTool:
    """Build a zero-capability read-only script tool confined to ``scoped_tools``."""

    @tool(READ_SCRIPT_TOOL_NAME)
    async def run_read_script(
        config: RunnableConfig,
        tool_call_id: Annotated[str, InjectedToolCallId],
        code: Annotated[
            str,
            (
                "Short Python snippet (max 8000 chars) that calls "
                "`await read_tool(tool_name, data=None, account=None)` "
                "(supports `import asyncio` + `await asyncio.gather(...)`) "
                "and evaluates to the compact result."
            ),
        ],
    ) -> str:
        """Run a short read-only Python script in an isolated Rust micro-VM (zero OS/FS/net/writes).

        Use when cross-app reads need joining, deduplication, date math, or multi-step read chaining
        beyond batch_read. Writes, deletes, sends, and approval-requiring tools are blocked.
        """
        if not code or not code.strip():
            return json.dumps({"ok": False, "error": "invalid_args", "detail": "code is empty"})
        if len(code) > READ_SCRIPT_MAX_CODE_CHARS:
            return json.dumps(
                {
                    "ok": False,
                    "error": "invalid_args",
                    "detail": (
                        f"code exceeds max length ({READ_SCRIPT_MAX_CODE_CHARS} chars; "
                        f"got {len(code)})."
                    ),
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

        from pydantic_monty import (  # noqa: PLC0415 -- keep startup/import cost at 0ms
            CollectString,
            MontyError,
            ResourceLimits,
        )

        limits = ResourceLimits(
            max_feed_duration_secs=READ_SCRIPT_FEED_DURATION_SECS,
            max_turn_duration_secs=READ_SCRIPT_TURN_DURATION_SECS,
            max_memory=READ_SCRIPT_MAX_MEMORY_BYTES,
            max_recursion_depth=READ_SCRIPT_MAX_RECURSION_DEPTH,
            max_suspensions=READ_SCRIPT_MAX_SUSPENSIONS,
            max_total_sleep_secs=0.0,
        )
        counter = [0]
        read_cb = _make_read_callback(
            user_id=configurable.get("user_id"),
            config=config,
            tool_call_id=tool_call_id,
            space=space,
            counter=counter,
        )
        stdout = CollectString()
        pool = await _get_monty_pool()
        try:
            async with (
                asyncio.timeout(READ_SCRIPT_WALL_TIMEOUT_SECONDS),
                pool.checkout(limits=limits) as session,
            ):
                output = await session.feed_run(
                    code,
                    external_lookup={"read_tool": read_cb},
                    print_callback=stdout,
                )
        except TimeoutError:
            log.warning(f"{LogTag.TOOL} run_read_script timed out", calls=counter[0])
            return json.dumps(
                {
                    "ok": False,
                    "error": "timeout",
                    "detail": f"Script exceeded {READ_SCRIPT_WALL_TIMEOUT_SECONDS}s wall-clock limit.",
                }
            )
        except MontyError as exc:
            log.warning(
                f"{LogTag.TOOL} run_read_script blocked or failed",
                error_type=type(exc).__name__,
                calls=counter[0],
            )
            return json.dumps(
                {
                    "ok": False,
                    "error": type(exc).__name__,
                    "detail": str(exc)[:1_000],
                    "calls": counter[0],
                }
            )

        payload: dict[str, object] = {
            "ok": True,
            "result": _json_safe(output),
            "calls": counter[0],
        }
        if stdout.output:
            payload["stdout"] = stdout.output
        return _truncate_output(payload)

    return run_read_script


run_read_script = build_read_script_tool()
