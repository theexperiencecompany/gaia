"""A run's first step activates what it was handed; every other step is the model's."""

from collections.abc import Sequence
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
import pytest

from app.agents.core.background.executor_channel import InboxEntry, as_interjection
from app.agents.core.subagents.integration_activation import ActivationRecord
from app.agents.middleware.opening_activations import OpeningActivationsMiddleware
from app.constants.agents import AgentTag, wrap_agent_payload
from app.constants.llm import OPENING_STEP_METADATA_KEY

TASK = HumanMessage("what came in today?", id="task")
MODELS_OWN = ModelResponse(result=[AIMessage("the model answered")])


def _activation(integration_id: str) -> list[AnyMessage]:
    record = ActivationRecord(activated_integration=integration_id).model_dump()
    call = {"name": "activate_integration", "args": {"integration_id": integration_id}, "id": "c1"}
    return [
        AIMessage("", tool_calls=[call]),
        ToolMessage(
            "now active", name="activate_integration", tool_call_id="c1", artifact=record, id="r1"
        ),
    ]


async def _first_reply(opens_with: Sequence[str] | None, thread: Sequence[AnyMessage]) -> AIMessage:
    """Return what the model node gets back for a call on thread in a run handed opens_with; None never set it."""
    handed = {} if opens_with is None else {"opens_with": list(opens_with)}
    request = ModelRequest(
        model=MagicMock(),
        messages=list(thread),
        state=cast("Any", {"messages": list(thread), **handed}),
    )
    model = AsyncMock(return_value=MODELS_OWN)
    response = await OpeningActivationsMiddleware().awrap_model_call(request, model)
    if response is MODELS_OWN:
        model.assert_awaited_once_with(request)
    return cast("AIMessage", response.result[0])


def _opened(reply: AIMessage) -> list[str]:
    assert {call["name"] for call in reply.tool_calls} == {"activate_integration"}
    return [call["args"]["integration_id"] for call in reply.tool_calls]


async def test_a_run_s_first_step_activates_everything_it_was_handed_once() -> None:
    """In one order whatever order they came in, so two runs handed the same apps open alike."""
    reply = await _first_reply(["todos", "gmail", "todos"], [TASK])

    assert _opened(reply) == ["gmail", "todos"]
    assert len({call["id"] for call in reply.tool_calls}) == 2
    assert reply.content == ""
    # What keeps accounting from pricing it, and the finish gate from counting it as work.
    assert reply.response_metadata == {OPENING_STEP_METADATA_KEY: True}


async def test_what_the_user_adds_before_the_first_step_does_not_keep_the_app_shut() -> None:
    """The run is the new request's, not the finished one's before it in the same chat."""
    added = as_interjection(
        InboxEntry(id="e1", text="only today's", tag=AgentTag.USER_INTERJECTION)
    )

    reply = await _first_reply(["gmail"], [TASK, AIMessage("done"), TASK, added, added])

    assert _opened(reply) == ["gmail"]


async def test_an_app_an_earlier_request_loaded_is_not_loaded_again() -> None:
    thread = [HumanMessage("earlier", id="old"), *_activation("gmail"), AIMessage("done"), TASK]

    assert _opened(await _first_reply(["gmail", "todos"], thread)) == ["todos"]


async def test_a_word_added_before_the_first_step_still_opens_the_runs_apps() -> None:
    """The steps of an earlier request are not this run's: it has taken none yet."""
    earlier = [HumanMessage("earlier", id="old"), AIMessage("done")]
    added = as_interjection(InboxEntry(id="e1", text="only unread", tag=AgentTag.USER_INTERJECTION))

    assert _opened(await _first_reply(["gmail"], [*earlier, TASK, added])) == ["gmail"]


@pytest.mark.parametrize(
    ("opens_with", "thread"),
    [
        pytest.param([], [TASK], id="handed nothing"),
        pytest.param(None, [TASK], id="a graph that hands nothing over"),
        pytest.param(["gmail"], [TASK, AIMessage("working")], id="already under way"),
        pytest.param(["gmail"], [AIMessage("a thread with no request")], id="no request"),
        pytest.param(["gmail"], [*_activation("gmail"), TASK], id="everything still active"),
        pytest.param(
            ["gmail"],
            [
                TASK,
                AIMessage("working"),
                HumanMessage(wrap_agent_payload(AgentTag.FINISH_GATE, "keep going")),
            ],
            id="a notice mid-run is no new request",
        ),
        pytest.param(
            ["gmail"],
            [
                TASK,
                AIMessage("", tool_calls=[]),
                as_interjection(
                    InboxEntry(id="e1", text="skip Gmail", tag=AgentTag.USER_INTERJECTION)
                ),
            ],
            id="nor is what the user adds while it runs",
        ),
    ],
)
async def test_every_other_step_is_the_models(
    opens_with: list[str] | None, thread: list[AnyMessage]
) -> None:
    assert await _first_reply(opens_with, thread) is MODELS_OWN.result[0]
