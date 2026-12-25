"""Every way a tool can run lands the call in the run record.

The static half enumerates every invoking call (ainvoke, invoke, arun, abatch, batch)
in app/ and requires each to be classified: a tool invocation is allowed only in
app/agents/tools/invocation.py, and anything else is named below with why it is not
a tool. A new path that runs tools on its own (as #1252's in-context execute did)
fails here until it routes through invoke_tool.

The runtime half drives each real execution path with a probe tool and reads the
record back.
"""

from __future__ import annotations

import ast
import functools
from pathlib import Path
from typing import Annotated, Any
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
from langchain.agents.middleware import AgentMiddleware
from langchain.agents.middleware.types import ToolCallRequest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import InjectedToolCallId, StructuredTool, tool
from langgraph.prebuilt import InjectedState
from langgraph.runtime import Runtime
from langgraph.types import Command
import pytest

from app.agents.middleware.executor import MiddlewareExecutor
from app.agents.tools import run_record
from app.agents.tools.execute.execute_tool import execute
from app.agents.tools.execute.resolver import ResolvedTool
from app.agents.tools.invocation import invoke_tool
from app.agents.tools.run_record import read_run_record
from app.api.v1.endpoints.sandbox_execute import SandboxExecuteRequest, sandbox_execute
from app.config.settings import settings
from app.models.agent_config import ComposioAccountSelection
from app.models.execute_models import AccountChoice
from app.override.langgraph_bigtool.dynamic_tool_node import DynamicToolNode
from app.services.sandbox.execute_client import (
    WORKSPACE_LAYOUT,
    agent_run_grant,
    mint_execute_env,
)
from tests.factories import make_tool_call

APP = Path(__file__).resolve().parents[4] / "app"
INVOKING = frozenset({"ainvoke", "invoke", "arun", "_arun", "abatch", "batch"})
#: The one module allowed to invoke a tool.
INVOCATION_MODULE = "agents/tools/invocation.py"

#: Every invoking call in app/ that is not a tool, as (file, receiver source): why.
NOT_A_TOOL: dict[tuple[str, str], str] = {
    ("agents/middleware/compaction.py", "summary_llm"): "an LLM summarising history",
    ("agents/tools/flowchart_tool.py", "FLOWCHART_PROMPT_TEMPLATE"): "a prompt template",
    (
        "agents/llm/client.py",
        "with_llm_retry(primary, max_attempts=opts.max_attempts, "
        "retry_rate_limits=_retries_rate_limits(provider, fallback))",
    ): "the LLM client with retries",
    (
        "agents/llm/client.py",
        "with_llm_retry(primary, max_attempts=opts.max_attempts, "
        "retry_rate_limits=_retries_rate_limits(provider, fallback), "
        "retry_stalls=fallback is None)",
    ): "the async LLM client with retries",
    ("agents/llm/client.py", "self.bound"): "one model attempt under the stream stall deadlines",
    ("agents/llm/client.py", "fallback_runnable"): "the LLM client's fallback model",
    ("agents/memory/profile_crawler.py", "crawler"): "a web crawler",
    ("utils/crawl4ai_utils.py", "crawler"): "a web crawler",
    ("services/mcp/custom_mcp_index.py", "store"): "a LangGraph store batch write",
    ("agents/tools/core/retrieval.py", "store"): "a LangGraph store batch of searches",
    ("agents/llm/recorded.py", "super()"): "a chat client answering as LangChain does",
    ("services/files/file_utils.py", "with_llm_retry(self.llm)"): "an LLM summarising file chunks",
    ("services/workflow/playbook/tool_graph.py", "graph"): (
        "a playbook replay graph; its tools run in its DynamicToolNode, which records them"
    ),
}

STREAM_ID = "stream-paths"
RUN_ID = "wf-paths"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"


@functools.cache
def _invoking_sites() -> list[tuple[str, str]]:
    sites: list[tuple[str, str]] = []
    for path in sorted(APP.rglob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in INVOKING
            ):
                sites.append((str(path.relative_to(APP)), ast.unparse(node.func.value)))
    return sites


def test_every_invoking_call_is_a_recorded_tool_call_or_named_as_not_a_tool() -> None:
    unclassified = [
        site
        for site in _invoking_sites()
        if site[0] != INVOCATION_MODULE and site not in NOT_A_TOOL
    ]
    assert unclassified == [], (
        "Run a tool through app.agents.tools.invocation.invoke_tool so its call is "
        "recorded, or add the site to NOT_A_TOOL with why it is not a tool: "
        f"{unclassified}"
    )


def test_the_not_a_tool_table_has_no_stale_entries() -> None:
    assert set(NOT_A_TOOL) <= set(_invoking_sites())


# --- runtime: each path lands the call in the record ------------------------


@tool
async def probe(query: str) -> str:
    """Answer with the query."""
    return f"answered {query}"


@tool
def probe_sync(query: str) -> str:
    """Answer with the query, synchronously."""
    return f"answered {query}"


@tool
async def probe_with_state(query: str, state: Annotated[dict[str, Any], InjectedState]) -> str:
    """Answer with the query, reading graph state the way the playbook tools do."""
    del state
    return f"answered {query}"


@tool
async def probe_command(
    query: str,
    state: Annotated[dict[str, Any], InjectedState],
    tool_call_id: Annotated[str, InjectedToolCallId],
) -> Command:
    """Answer by updating graph state, the way a state-writing tool does."""
    del state
    return Command(
        update={"messages": [ToolMessage(f"answered {query}", tool_call_id=tool_call_id)]}
    )


@tool
def probe_command_sync(
    query: str,
    state: Annotated[dict[str, Any], InjectedState],
    tool_call_id: Annotated[str, InjectedToolCallId],
) -> Command:
    """Answer by updating graph state, synchronously."""
    del state
    return Command(
        update={"messages": [ToolMessage(f"answered {query}", tool_call_id=tool_call_id)]}
    )


@tool
async def probe_error(query: str, tool_call_id: Annotated[str, InjectedToolCallId]) -> ToolMessage:
    """Fail under a normal return, the way a tool's own handle_tool_error does."""
    del query
    return ToolMessage("Permission denied", tool_call_id=tool_call_id, status="error")


@tool
def probe_error_sync(query: str, tool_call_id: Annotated[str, InjectedToolCallId]) -> ToolMessage:
    """Fail under a normal return, synchronously."""
    del query
    return ToolMessage("Permission denied", tool_call_id=tool_call_id, status="error")


class _Passthrough(AgentMiddleware):
    async def awrap_tool_call(self, request: ToolCallRequest, handler: Any) -> Any:
        return await handler(request)


def _run_config() -> RunnableConfig:
    return {"configurable": {"stream_id": STREAM_ID, "task_run_id": RUN_ID, "user_id": USER_ID}}


def _one_call(name: str) -> dict[str, Any]:
    call = {"name": name, "args": {"query": "q"}, "id": "call_1", "type": "tool_call"}
    return {"messages": [AIMessage(content="", tool_calls=[call])]}


async def _recorded() -> list[tuple[str, dict[str, object], str]]:
    return [(c.tool_name, c.args, c.result_digest) for c in await read_run_record(RUN_ID)]


@pytest.mark.parametrize(
    ("tool_name", "middleware"),
    [
        ("probe", MiddlewareExecutor([_Passthrough()])),
        ("probe", None),
        ("probe_with_state", MiddlewareExecutor([_Passthrough()])),
        ("probe_with_state", None),
    ],
    ids=["middleware", "parent", "injected-state-with-middleware", "injected-state"],
)
async def test_the_graph_tool_node_records_the_call(
    fake_redis: Any, tool_name: str, middleware: MiddlewareExecutor | None
) -> None:
    node = DynamicToolNode(
        {"probe": probe, "probe_with_state": probe_with_state}, middleware_executor=middleware
    )

    await node._afunc(_one_call(tool_name), _run_config(), Runtime())

    assert await _recorded() == [(tool_name, {"query": "q"}, "answered q")]


async def test_a_password_typed_for_the_user_is_not_kept_in_the_record(fake_redis: Any) -> None:
    @tool
    async def opens(task: str, secrets: dict[str, dict[str, str]]) -> str:
        """Open a page and sign in."""
        assert secrets["login"]["value"] == "hunter2"
        return "signed in"

    typed = {"login": {"value": "hunter2", "site": "github.com"}}
    call = make_tool_call("opens", {"task": "Sign in with hunter2", "secrets": typed})
    node = DynamicToolNode({"opens": opens})

    await node._afunc(
        {"messages": [AIMessage(content="", tool_calls=[call])]}, _run_config(), Runtime()
    )

    ((_, args, _result),) = await _recorded()
    assert args["task"] == "Sign in with <secret>login</secret>"
    assert "hunter2" not in str(args)


def test_the_sync_graph_tool_node_records_the_call(monkeypatch: pytest.MonkeyPatch) -> None:
    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(run_record, "_sync_client", lambda: client)
    node = DynamicToolNode({"probe_sync": probe_sync})

    node._func(_one_call("probe_sync"), _run_config(), Runtime())

    recorded = client.lrange(f"run_record:{RUN_ID}", 0, -1)
    assert isinstance(recorded, list)
    (raw,) = recorded
    assert isinstance(raw, str)
    assert '"tool_name":"probe_sync"' in raw


async def test_a_tool_that_returns_an_error_message_is_recorded_as_failed(fake_redis: Any) -> None:
    """handle_tool_error's plain-text ToolMessage(status="error") is not an envelope, and still failed."""
    node = DynamicToolNode({"probe_error": probe_error})

    await node._afunc(_one_call("probe_error"), _run_config(), Runtime())

    (call,) = await read_run_record(RUN_ID)
    assert call.result_digest == "Permission denied"
    assert call.failed is True


def test_the_sync_node_records_an_error_message_as_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(run_record, "_sync_client", lambda: client)
    node = DynamicToolNode({"probe_error_sync": probe_error_sync})

    node._func(_one_call("probe_error_sync"), _run_config(), Runtime())

    recorded = client.lrange(f"run_record:{RUN_ID}", 0, -1)
    assert isinstance(recorded, list)
    (raw,) = recorded
    assert isinstance(raw, str)
    assert '"failed":true' in raw


async def test_the_execute_proxy_records_the_real_tool_and_not_itself(fake_redis: Any) -> None:
    resolved = ResolvedTool(name="probe", tool=probe, is_integration=False)
    with (
        patch("app.agents.tools.execute.dispatch.resolve_tool", AsyncMock(return_value=resolved)),
        patch("app.agents.tools.execute.dispatch.choose_account", AsyncMock(return_value=None)),
        patch("app.agents.tools.execute.dispatch.capture"),
    ):
        await execute.ainvoke(
            make_tool_call(
                "execute",
                {
                    "task_description": "probing",
                    "tool_name": "probe",
                    "data": {"query": "q"},
                    "account": "work@acme.com",
                },
            ),
            config=_run_config(),
        )

    assert await _recorded() == [("probe", {"query": "q"}, "answered q")]
    # A playbook replays it through execute; with no account resolved it pins none.
    (call,) = await read_run_record(RUN_ID)
    assert (call.proxied, call.account) == (True, None)


@pytest.mark.parametrize(
    ("account_arg", "account_id", "expected"),
    [("work", "ca_work", "ca_work"), (None, None, None)],
    ids=["named", "primary"],
)
async def test_the_execute_proxy_records_the_chosen_account_id(
    fake_redis: Any, account_arg: str | None, account_id: str | None, expected: str | None
) -> None:
    """A replay must target the same account after a rename, so the GAIA id is what is kept."""
    resolved = ResolvedTool(name="probe", tool=probe, is_integration=True)
    choice = AccountChoice(
        selection=ComposioAccountSelection(toolkit="gmail", connected_account_id="provider-1"),
        display_name="Work",
        is_primary=account_id is None,
        account_count=1,
        account_id=account_id,
    )
    with (
        patch("app.agents.tools.execute.dispatch.resolve_tool", AsyncMock(return_value=resolved)),
        patch("app.agents.tools.execute.dispatch.choose_account", AsyncMock(return_value=choice)),
        patch("app.agents.tools.execute.dispatch.capture"),
    ):
        await execute.ainvoke(
            make_tool_call(
                "execute",
                {
                    "task_description": "probing",
                    "tool_name": "probe",
                    "data": {"query": "q"},
                    "account": account_arg,
                },
            ),
            config=_run_config(),
        )

    (call,) = await read_run_record(RUN_ID)
    assert call.account == expected


async def test_a_directly_bound_call_is_not_recorded_as_proxied(fake_redis: Any) -> None:
    await DynamicToolNode({"probe": probe})._afunc(_one_call("probe"), _run_config(), Runtime())

    (call,) = await read_run_record(RUN_ID)
    assert (call.proxied, call.account) == (False, None)


@pytest.mark.usefixtures("no_stored_home_timezone")
@pytest.mark.parametrize("subagent_id", [None, "playbook-agent"], ids=["executor", "subagent"])
async def test_a_sandbox_script_calling_back_records_into_its_run(
    fake_redis: Any, monkeypatch: pytest.MonkeyPatch, subagent_id: str | None
) -> None:
    """The token minted for the bash run carries the run and the scope its calls land in."""
    monkeypatch.setattr(settings, "SANDBOX_EXECUTE_TOKEN_SECRET", "s" * 32)
    monkeypatch.setattr(
        settings, "SANDBOX_EXECUTE_CALLBACK_URL", "https://api.test/sandbox/execute"
    )
    configurable = {
        "stream_id": STREAM_ID,
        "task_run_id": RUN_ID,
        "user_id": USER_ID,
        "subagent_id": subagent_id,
    }
    grant = agent_run_grant(
        {"configurable": configurable}, user_id=USER_ID, run_id="bash-run-1", scoped_tool_names=None
    )
    token = mint_execute_env(grant, command_timeout_seconds=60, layout=WORKSPACE_LAYOUT)[
        "GAIA_EXECUTE_TOKEN"
    ]
    resolved = ResolvedTool(name="probe", tool=probe, is_integration=True)
    with (
        patch("app.agents.tools.execute.dispatch.resolve_tool", AsyncMock(return_value=resolved)),
        patch("app.agents.tools.execute.dispatch.choose_account", AsyncMock(return_value=None)),
        patch("app.agents.tools.execute.dispatch.capture"),
        patch("app.agents.tools.execute.dispatch.spawn_logged_task", MagicMock()),
        patch("app.api.v1.endpoints.sandbox_execute.enforce_token_budget", AsyncMock()),
    ):
        response = await sandbox_execute(
            SandboxExecuteRequest(tool_name="probe", data={"query": "q"}),
            authorization=f"Bearer {token}",
        )

    assert response.ok
    assert await _recorded() == [("probe", {"query": "q"}, "answered q")]
    (call,) = await read_run_record(RUN_ID)
    assert call.subagent_id == subagent_id


async def test_a_state_updating_tool_still_updates_state_and_is_recorded(fake_redis: Any) -> None:
    """The node hands LangGraph its own input shape, which decides whether a Command's update is accepted."""
    node = DynamicToolNode({"probe_command": probe_command})

    output = await node._afunc(_one_call("probe_command"), _run_config(), Runtime())

    assert [type(item) for item in output] == [Command]
    assert await _recorded() == [("probe_command", {"query": "q"}, "answered q")]


def test_a_sync_state_updating_tool_still_updates_state(monkeypatch: pytest.MonkeyPatch) -> None:
    client = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(run_record, "_sync_client", lambda: client)
    node = DynamicToolNode({"probe_command_sync": probe_command_sync})

    output = node._func(_one_call("probe_command_sync"), _run_config(), Runtime())

    assert [type(item) for item in output] == [Command]


@tool
async def start_job(task: str, tool_call_id: Annotated[str, InjectedToolCallId]) -> str:
    """Start a job tied to the call that ran it, as a tool injecting its call id does."""
    return f"{task} under {tool_call_id}"


@tool
async def structured(query: str) -> dict[str, str]:
    """Answer with structure, as an integration tool does."""
    return {"answer": query}


EXECUTE_CALL: RunnableConfig = {"configurable": {"execute_call_id": "call_exec"}}


@pytest.mark.regression
async def test_bare_args_to_a_tool_that_takes_its_call_id_run_under_the_execute_call() -> None:
    """Regression: every approved tool taking its call id failed with 'must always be invoked with a full model ToolCall'."""
    assert await invoke_tool(start_job, {"task": "login"}, EXECUTE_CALL) == "login under call_exec"


async def test_a_graph_tool_call_keeps_its_own_id_and_answers_as_a_message() -> None:
    output = await invoke_tool(
        start_job, make_tool_call("start_job", {"task": "login"}, "call_graph"), EXECUTE_CALL
    )
    assert isinstance(output, ToolMessage)
    assert (output.content, output.tool_call_id) == ("login under call_graph", "call_graph")


async def test_a_tool_without_a_call_id_keeps_its_structured_output_under_an_execute_call() -> None:
    assert await invoke_tool(structured, {"query": "q"}, EXECUTE_CALL) == {"answer": "q"}


async def test_bare_args_to_a_tool_that_takes_its_call_id_fail_loud_outside_an_execute_call() -> (
    None
):
    with pytest.raises(ValueError, match="InjectedToolCallId"):
        await invoke_tool(start_job, {"task": "login"}, {"configurable": {}})


async def test_the_full_tool_call_names_the_tool_and_keeps_the_run_config() -> None:
    sent: list[tuple[object, object]] = []
    real = StructuredTool.ainvoke

    async def spy(self: StructuredTool, input: Any, config: Any = None, **kwargs: Any) -> Any:  # noqa: A002 -- BaseTool's own parameter name
        sent.append((input, config))
        return await real(self, input, config, **kwargs)

    with patch.object(StructuredTool, "ainvoke", spy):
        await invoke_tool(start_job, {"task": "login"}, EXECUTE_CALL)

    assert sent == [
        (
            {
                "name": "start_job",
                "args": {"task": "login"},
                "id": "call_exec",
                "type": "tool_call",
            },
            EXECUTE_CALL,
        )
    ]


async def test_a_tool_with_a_json_schema_runs_on_bare_args_under_an_execute_call() -> None:
    async def answer(query: str) -> dict[str, str]:
        return {"answer": query}

    json_schema_tool = StructuredTool.from_function(
        coroutine=answer,
        name="json_schema_tool",
        description="A tool whose schema is plain JSON schema, as some MCP adapters build.",
        args_schema={"type": "object", "properties": {"query": {"type": "string"}}},
    )

    assert await invoke_tool(json_schema_tool, {"query": "q"}, EXECUTE_CALL) == {"answer": "q"}
