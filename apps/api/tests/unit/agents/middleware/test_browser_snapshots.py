from __future__ import annotations

from typing import cast
from unittest.mock import MagicMock

from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
import pytest

from app.agents.middleware.browser_snapshots import (
    BrowserSnapshotTrimMiddleware,
    trim_snapshots,
)
from app.constants.browser_native import (
    SNAPSHOT_COLLAPSED_STUB,
    SNAPSHOT_END_MARKER,
    SNAPSHOT_MARKER,
    NativeBrowserTool,
)

pytestmark = pytest.mark.unit


def _page(body: str) -> str:
    return f"{SNAPSHOT_MARKER}{body}{SNAPSHOT_END_MARKER}"


def _result(
    content: str | list[str | dict[str, object]], name: str = NativeBrowserTool.ACT, n: int = 0
) -> ToolMessage:
    return ToolMessage(content=content, name=name, tool_call_id=f"call-{n}")


def _contents(messages: list[AnyMessage]) -> list[object]:
    return [message.content for message in messages]


class TestTrimSnapshots:
    def test_only_the_newest_snapshot_stays_whole(self) -> None:
        messages: list[AnyMessage] = [
            HumanMessage(content="buy the mug"),
            _result(
                f"Opened shop.test\n{_page('[1] Mugs')}\nGuessed: none", NativeBrowserTool.OPEN
            ),
            _result(f"Clicked Mugs\n{_page('[2] Blue mug')}", n=1),
            AIMessage(content="adding it"),
            _result(f"Clicked Add\n{_page('[3] Cart (1)')}\nFilled: size", n=2),
        ]

        trimmed = trim_snapshots(messages)

        assert _contents(trimmed) == [
            "buy the mug",
            f"Opened shop.test\n{SNAPSHOT_COLLAPSED_STUB}\nGuessed: none",
            f"Clicked Mugs\n{SNAPSHOT_COLLAPSED_STUB}",
            "adding it",
            f"Clicked Add\n{_page('[3] Cart (1)')}\nFilled: size",
        ]

    def test_a_collapsed_result_keeps_its_id_and_tool_and_the_thread_is_untouched(self) -> None:
        older = _result(f"Clicked Mugs\n{_page('[2] Blue mug')}", n=1)
        messages: list[AnyMessage] = [older, _result(_page("[3] Cart"), n=2)]

        collapsed = trim_snapshots(messages)[0]

        assert isinstance(collapsed, ToolMessage)
        assert (collapsed.tool_call_id, collapsed.name) == ("call-1", NativeBrowserTool.ACT)
        assert older.content == f"Clicked Mugs\n{_page('[2] Blue mug')}"

    def test_the_newest_snapshot_is_kept_wherever_it_sits(self) -> None:
        messages: list[AnyMessage] = [
            _result(f"Opened\n{_page('[1] Home')}", NativeBrowserTool.OPEN),
            _result("Read: the price is $8", NativeBrowserTool.READ, n=1),
            AIMessage(content="done"),
        ]

        assert _contents(trim_snapshots(messages)) == _contents(messages)

    def test_the_newest_snapshot_just_before_a_pageless_result_stays_whole(self) -> None:
        messages: list[AnyMessage] = [
            _result(f"Opened\n{_page('[1] Home')}", NativeBrowserTool.OPEN),
            _result(f"Clicked\n{_page('[2] Cart')}", n=1),
            _result("Read: the total is $8", NativeBrowserTool.READ, n=2),
        ]

        assert _contents(trim_snapshots(messages)) == [
            f"Opened\n{SNAPSHOT_COLLAPSED_STUB}",
            f"Clicked\n{_page('[2] Cart')}",
            "Read: the total is $8",
        ]

    def test_a_page_quoting_the_markers_collapses_whole_and_keeps_the_lines_around_it(
        self,
    ) -> None:
        body = f"docs on the {SNAPSHOT_MARKER} tag"
        after = f"Guessed: the {SNAPSHOT_END_MARKER} field"
        messages: list[AnyMessage] = [
            _result(f"Clicked Docs\n{_page(body)}\n{after}", n=1),
            _result(f"Clicked\n{_page('[2] Cart')}", n=2),
        ]

        assert trim_snapshots(messages)[0].content == (
            f"Clicked Docs\n{SNAPSHOT_COLLAPSED_STUB}\n{after}"
        )

    def test_a_tool_that_reads_no_page_is_never_trimmed(self) -> None:
        not_a_browser = _result(f"Searched\n{_page('raw html')}", "web_search", n=1)
        read = _result(f"Read\n{_page('the page text')}", NativeBrowserTool.READ, n=2)
        messages: list[AnyMessage] = [
            not_a_browser,
            read,
            _result(f"Clicked\n{_page('[1] Cart')}", n=3),
        ]

        assert _contents(trim_snapshots(messages)) == _contents(messages)

    def test_a_browser_result_without_a_page_is_left_alone(self) -> None:
        messages: list[AnyMessage] = [
            _result("No browser is open.", n=1),
            _result(f"Clicked\n{_page('[1] Cart')}", n=2),
        ]

        assert _contents(trim_snapshots(messages)) == _contents(messages)

    def test_block_content_is_left_alone(self) -> None:
        blocks: list[str | dict[str, object]] = [SNAPSHOT_MARKER, "[1] Mugs", SNAPSHOT_END_MARKER]
        messages: list[AnyMessage] = [
            _result(blocks, n=1),
            _result(f"Clicked\n{_page('[1] Cart')}", n=2),
        ]

        assert _contents(trim_snapshots(messages)) == _contents(messages)

    def test_a_single_snapshot_stays_whole(self) -> None:
        messages: list[AnyMessage] = [_result(f"Clicked\n{_page('[1] Cart')}")]

        assert _contents(trim_snapshots(messages)) == _contents(messages)

    def test_no_snapshot_at_all_leaves_every_message(self) -> None:
        messages: list[AnyMessage] = [HumanMessage(content="hi"), AIMessage(content="hello")]

        assert trim_snapshots(messages) == messages
        assert trim_snapshots([]) == []


async def test_the_model_is_called_with_the_trimmed_request() -> None:
    messages: list[AnyMessage] = [
        _result(f"Opened\n{_page('[1] Home')}", NativeBrowserTool.OPEN),
        _result(f"Clicked\n{_page('[2] Cart')}", n=1),
    ]
    request = ModelRequest(model=MagicMock(spec=BaseChatModel), messages=messages)
    seen: list[ModelRequest] = []
    response = ModelResponse(result=[AIMessage(content="ok")])

    async def handler(sent: ModelRequest) -> ModelResponse:
        seen.append(sent)
        return response

    answer = await BrowserSnapshotTrimMiddleware().awrap_model_call(request, handler)

    assert answer is response
    [sent] = seen
    assert _contents(sent.messages) == [
        f"Opened\n{SNAPSHOT_COLLAPSED_STUB}",
        f"Clicked\n{_page('[2] Cart')}",
    ]
    assert cast(ToolMessage, request.messages[0]).content == f"Opened\n{_page('[1] Home')}"
