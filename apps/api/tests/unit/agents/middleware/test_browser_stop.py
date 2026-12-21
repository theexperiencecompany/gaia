from __future__ import annotations

from typing import Any, cast

from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.middleware import browser_stop
from app.agents.middleware.browser_stop import BrowserStopMiddleware
from app.constants.browser import BrowserTool
from app.constants.llm import STOP_ANSWER_METADATA_KEY

pytestmark = pytest.mark.unit

_STOP = "I couldn't reach shop.test: ERR_CONNECTION_REFUSED"
_MODEL_SAID = "Let me try example.com instead."


async def _ask(
    monkeypatch: pytest.MonkeyPatch,
    thread: list[AnyMessage],
    stop: str | None,
    configurable: dict[str, str] | None = None,
) -> tuple[ModelResponse, list[tuple[str, str]]]:
    asked: list[tuple[str, str]] = []

    async def stop_run(conversation_id: str, stream_id: str) -> str | None:
        asked.append((conversation_id, stream_id))
        return stop

    request = ModelRequest(model=cast(Any, None), messages=thread)

    async def model(received: ModelRequest) -> ModelResponse:
        assert received is request
        return ModelResponse(result=[AIMessage(content=_MODEL_SAID)])

    config = RunnableConfig(
        configurable=configurable
        if configurable is not None
        else {"conversation_id": "c1", "stream_id": "run-1"}
    )
    monkeypatch.setattr(browser_stop, "stop_run", stop_run)
    monkeypatch.setattr(browser_stop, "current_run_config", lambda: config)
    return await BrowserStopMiddleware().awrap_model_call(request, model), asked


def _drove() -> list[AnyMessage]:
    return [
        HumanMessage(content="check shop.test"),
        ToolMessage(content="1. Opened shop.test", name=BrowserTool.OPEN, tool_call_id="1"),
    ]


async def test_a_stopped_run_is_answered_by_its_stop_and_never_reaches_the_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response, asked = await _ask(monkeypatch, _drove(), _STOP)

    (answer,) = response.result
    assert isinstance(answer, AIMessage)
    assert answer.content == _STOP
    assert answer.response_metadata[STOP_ANSWER_METADATA_KEY] is True
    assert asked == [("c1", "run-1")]


async def test_a_run_with_no_stop_reaches_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    response, _ = await _ask(monkeypatch, _drove(), None)

    assert response.result[0].content == _MODEL_SAID


async def test_a_thread_that_drove_no_browser_is_never_checked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response, asked = await _ask(monkeypatch, [HumanMessage(content="hi")], _STOP)

    assert response.result[0].content == _MODEL_SAID
    assert asked == []


async def test_a_thread_that_ran_only_other_tools_is_never_checked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread: list[AnyMessage] = [ToolMessage(content="results", name="web_search", tool_call_id="1")]

    response, asked = await _ask(monkeypatch, thread, _STOP)

    assert response.result[0].content == _MODEL_SAID
    assert asked == []


@pytest.mark.parametrize(
    "configurable",
    [{"conversation_id": "c1"}, {"stream_id": "run-1"}, {}],
    ids=["no stream", "no conversation", "neither"],
)
async def test_a_run_missing_its_conversation_or_stream_is_never_checked(
    monkeypatch: pytest.MonkeyPatch, configurable: dict[str, str]
) -> None:
    response, asked = await _ask(monkeypatch, _drove(), _STOP, configurable)

    assert response.result[0].content == _MODEL_SAID
    assert asked == []
