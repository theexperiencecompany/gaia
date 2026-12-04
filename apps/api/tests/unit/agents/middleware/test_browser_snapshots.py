"""A browser result retires the older page snapshots in the thread itself; browser_open's first page binds the session tools."""

from __future__ import annotations

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import StateGraph
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command
import pytest

from app.agents.middleware import BigtoolToolRuntime
from app.agents.middleware.browser_session_tools import BrowserSessionToolsMiddleware
from app.agents.middleware.browser_snapshots import (
    BrowserSnapshotMiddleware,
    ToolCallHandler,
    retired_snapshots,
)
from app.constants.browser_native import (
    BROWSER_SESSION_TOOLS,
    SNAPSHOT_COLLAPSED_STUB,
    SNAPSHOT_END_MARKER,
    SNAPSHOT_MARKER,
    NativeBrowserTool,
)
from app.override.langgraph_bigtool.utils import State

pytestmark = pytest.mark.unit


def _page(body: str) -> str:
    return f"{SNAPSHOT_MARKER}{body}{SNAPSHOT_END_MARKER}"


def _result(content: str, name: str = NativeBrowserTool.ACT, n: int = 0) -> ToolMessage:
    return ToolMessage(content=content, name=name, tool_call_id=f"call-{n}", id=f"result-{n}")


async def _stack(request: ToolCallRequest, handler: ToolCallHandler) -> ToolMessage | Command[str]:
    """Run a result through the two browser middlewares as the executor stack orders them."""

    async def bound(inner: ToolCallRequest) -> ToolMessage | Command[str]:
        return await BrowserSessionToolsMiddleware().awrap_tool_call(inner, handler)

    return await BrowserSnapshotMiddleware().awrap_tool_call(request, bound)


async def _call(
    result: ToolMessage, thread: list[AnyMessage], selected: list[str] | None = None
) -> ToolMessage | Command[str]:
    async def handler(_: ToolCallRequest) -> ToolMessage:
        return result

    request = ToolCallRequest(
        tool_call={"id": result.tool_call_id, "name": str(result.name), "args": {}},
        tool=None,
        state={"messages": thread, "selected_tool_ids": selected or []},
        runtime=BigtoolToolRuntime.from_graph_context({"configurable": {}}),
    )
    return await _stack(request, handler)


def _update(answer: ToolMessage | Command[str]) -> dict[str, object]:
    assert isinstance(answer, Command) and isinstance(answer.update, dict)
    return answer.update


class TestRetiredSnapshots:
    def test_each_page_becomes_its_stub_under_its_own_id_and_keeps_its_own_lines(self) -> None:
        body = f"docs on the {SNAPSHOT_MARKER} tag"
        thread: list[AnyMessage] = [
            HumanMessage(content="buy the mug"),
            _result(
                f"Opened shop.test\n{_page('[1] Mugs')}\nGuessed: none", NativeBrowserTool.OPEN
            ),
            _result("Read: the price is $8", NativeBrowserTool.READ, n=1),
            _result(f"Clicked Docs\n{_page(body)}\nGuessed: the {SNAPSHOT_END_MARKER} field", n=2),
        ]

        retired = retired_snapshots(thread)

        assert [(m.id, m.tool_call_id, m.name, m.content) for m in retired] == [
            (
                "result-0",
                "call-0",
                NativeBrowserTool.OPEN,
                f"Opened shop.test\n{SNAPSHOT_COLLAPSED_STUB}\nGuessed: none",
            ),
            (
                "result-2",
                "call-2",
                NativeBrowserTool.ACT,
                f"Clicked Docs\n{SNAPSHOT_COLLAPSED_STUB}\nGuessed: the {SNAPSHOT_END_MARKER} field",
            ),
        ]

    def test_a_stub_and_a_tool_that_reads_no_page_are_never_retired(self) -> None:
        thread: list[AnyMessage] = [
            _result(f"Clicked\n{SNAPSHOT_COLLAPSED_STUB}", n=1),
            _result(f"Searched\n{_page('raw html')}", "web_search", n=2),
            _result(f"Read\n{_page('the page text')}", NativeBrowserTool.READ, n=3),
        ]

        assert retired_snapshots(thread) == []


class TestBrowserResult:
    async def test_a_new_page_rewrites_the_older_ones_in_the_thread_and_stays_whole(self) -> None:
        thread: list[AnyMessage] = [
            _result(f"Opened\n{_page('[1] Home')}", NativeBrowserTool.OPEN),
            _result(f"Clicked\n{_page('[2] Cart')}", n=1),
        ]
        newest = _result(f"Clicked Pay\n{_page('[3] Pay')}", n=2)

        update = _update(await _call(newest, thread))

        assert [m.content for m in update["messages"]] == [  # type: ignore[attr-defined]  # the update's messages list
            f"Opened\n{SNAPSHOT_COLLAPSED_STUB}",
            f"Clicked\n{SNAPSHOT_COLLAPSED_STUB}",
            f"Clicked Pay\n{_page('[3] Pay')}",
        ]
        assert "selected_tool_ids" not in update

    async def test_a_result_without_a_page_passes_through_untouched(self) -> None:
        thread: list[AnyMessage] = [_result(f"Opened\n{_page('[1] Home')}", NativeBrowserTool.OPEN)]
        read = _result("Read: $8", NativeBrowserTool.READ, n=1)

        assert await _call(read, thread) is read

    async def test_the_first_page_browser_open_returns_binds_the_session_tools_once(self) -> None:
        opened = _result(f"Opened\n{_page('[1] Home')}", NativeBrowserTool.OPEN)

        first = _update(await _call(opened, []))
        again = _update(await _call(opened, [], selected=list(first["selected_tool_ids"])))  # type: ignore[call-overload]  # a list of tool ids

        assert [m.content for m in first["messages"]] == [opened.content]  # type: ignore[attr-defined]  # the update's messages list
        assert first["selected_tool_ids"] == [tool.value for tool in BROWSER_SESSION_TOOLS]
        assert NativeBrowserTool.OPEN not in first["selected_tool_ids"]  # type: ignore[operator]  # a list of tool ids
        assert "selected_tool_ids" not in again

    async def test_an_open_that_returned_no_page_binds_nothing(self) -> None:
        refused = _result(
            "I can't open http://localhost: not a public site.", NativeBrowserTool.OPEN
        )

        assert await _call(refused, []) is refused


def _thread_graph() -> StateGraph:
    """Build a graph on the executor's own State whose one node runs a browser result through the middleware."""

    async def tools(state: State) -> Command[str]:
        call = state["messages"][-1]
        assert isinstance(call, AIMessage)
        name, n = call.tool_calls[0]["name"], int(call.tool_calls[0]["id"].split("-")[1])
        result = _result(f"Did step {n}\n{_page(f'[{n}] page {n}')}", name, n=n)

        async def handler(_: ToolCallRequest) -> ToolMessage:
            return result

        request = ToolCallRequest(
            tool_call=call.tool_calls[0],
            tool=None,
            state=state,
            runtime=BigtoolToolRuntime.from_graph_context({"configurable": {}}),
        )
        answer = await _stack(request, handler)
        assert isinstance(answer, Command)
        return answer

    graph = StateGraph(State)
    graph.add_node("tools", tools)
    graph.set_entry_point("tools")
    return graph


def _model_call(name: str, n: int) -> AIMessage:
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": {}, "id": f"call-{n}"}], id=f"ai-{n}"
    )


async def test_older_pages_stay_stubbed_in_the_checkpoint_across_runs_and_after_a_fold() -> None:
    graph = _thread_graph().compile(checkpointer=InMemorySaver())
    config: RunnableConfig = {"configurable": {"thread_id": "executor_t"}}

    # Two executor runs on one thread, as call_executor makes them in one conversation.
    runs: list[list[AnyMessage]] = [
        [SystemMessage(content="static"), _model_call(NativeBrowserTool.OPEN, 0)],
        [HumanMessage(content="next task"), _model_call(NativeBrowserTool.ACT, 1)],
        [_model_call(NativeBrowserTool.ACT, 2)],
    ]
    for run in runs:
        await graph.ainvoke(State(messages=run), config)
    stored = (await graph.aget_state(config)).values

    results = [m for m in stored["messages"] if isinstance(m, ToolMessage)]
    assert [(m.id, m.content) for m in results] == [
        ("result-0", f"Did step 0\n{SNAPSHOT_COLLAPSED_STUB}"),
        ("result-1", f"Did step 1\n{SNAPSHOT_COLLAPSED_STUB}"),
        ("result-2", f"Did step 2\n{_page('[2] page 2')}"),
    ]
    assert stored["selected_tool_ids"] == [tool.value for tool in BROWSER_SESSION_TOOLS]

    # A summarization fold commits a summary and tombstones the folded messages; what it keeps stays as stored.
    folded = ["ai-0", "result-0", "ai-1"]
    await graph.aupdate_state(
        config,
        {
            "messages": [
                *(RemoveMessage(id=i) for i in folded),
                SystemMessage(content="summary", id="summary"),
            ]
        },
        as_node="tools",
    )
    kept = [
        m for m in (await graph.aget_state(config)).values["messages"] if isinstance(m, ToolMessage)
    ]
    assert [(m.id, m.content) for m in kept] == [
        ("result-1", f"Did step 1\n{SNAPSHOT_COLLAPSED_STUB}"),
        ("result-2", f"Did step 2\n{_page('[2] page 2')}"),
    ]
