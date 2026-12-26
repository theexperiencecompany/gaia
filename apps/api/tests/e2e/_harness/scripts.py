"""The scripts an e2e gives the models: a run that uses a tool, and one that stops at an approval."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
import re
from typing import Any

from langchain_core.messages import BaseMessage
from pydantic import PrivateAttr

from app.db.repositories.users import user_repository
from tests.e2e._harness.graph_run import StreamingScriptedModel, call, streaming_model

#: Pure and outside the executor's initial tools: reaching it runs the real
#: retrieve -> bind -> call hop, and its card is the tool's own real output.
FLOWCHART = {"description": "the deploy's three checks", "direction": "LR"}
#: Stands in for the approval id in a scripted redeem: the model reads the real one off its prompt.
READ_APPROVAL_ID = "<the approval id in the prompt>"
APPROVAL_READY = re.compile(r"APPROVAL_READY (\S+):")
REPORT = "Deploy is green: all 3 checks passed."
WAITING = "Waiting on your approval to draw the deploy's flowchart."
DRAWN = "Drew the deploy's flowchart."
SKIPPED = "Skipped the flowchart, as you declined it."
_DRAW = (
    call("retrieve_tools", {"exact_tool_names": ["create_flowchart"]}, call_id="tc_find"),
    call("create_flowchart", FLOWCHART, call_id="tc_flow"),
)


def executor_run(report: str) -> list[Any]:
    """One executor run: find the tool, use it, report."""
    return [*_DRAW, report]


def task_run(report: str) -> list[Any]:
    """One run of a repeating task: the same work, ended with the record every such run leaves."""
    record = {"log": "Synced the tasks", "now_true": "All tasks are synced."}
    ended = {"result": report, "outcome": "schedule", "record": record}
    return [*_DRAW, call("finish_task", ended, call_id="tc_end")]


@dataclass
class Hold:
    """A model call kept waiting: reached is set when it starts, released lets it go on."""

    reached: asyncio.Event = field(default_factory=asyncio.Event)
    released: asyncio.Event = field(default_factory=asyncio.Event)


class PromptReadingModel(StreamingScriptedModel):
    """A scripted model that reads its prompt as a real one does: for an approval id, and to wait.

    A redeem scripted with READ_APPROVAL_ID carries the id the newest ticket names; a call whose
    prompt holds a held phrase waits for the test, as a slow model call keeps a run going.
    """

    _holds: dict[str, Hold] = PrivateAttr(default_factory=dict)

    def hold_calls_seeing(self, phrase: str) -> Hold:
        self._holds[phrase] = Hold()
        return self._holds[phrase]

    async def _astream(
        self, messages: list[BaseMessage], *args: Any, **kwargs: Any
    ) -> AsyncIterator[Any]:
        prompt = _prompt_text(messages)
        for phrase, hold in self._holds.items():
            if phrase in prompt:
                hold.reached.set()
                await hold.released.wait()
        async for chunk in super()._astream(messages, *args, **kwargs):
            yield chunk

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> Any:
        result = super()._generate(messages, *args, **kwargs)
        for tool_call in result.generations[0].message.tool_calls:
            data = tool_call["args"].get("data")
            if isinstance(data, dict) and data.get("id") == READ_APPROVAL_ID:
                # The newest ticket is the one this run was just handed.
                tickets = APPROVAL_READY.findall(_prompt_text(messages))
                assert tickets, "a redeem was scripted, but no APPROVAL_READY reached the model"
                data["id"] = tickets[-1]
        return result


def _prompt_text(messages: list[BaseMessage]) -> str:
    return " ".join(str(m.content) for m in messages)


def prompt_reading(script: Sequence[Any]) -> PromptReadingModel:
    return PromptReadingModel(responses=streaming_model(script).responses)


def gated_run(after_the_verdict: Sequence[Any]) -> PromptReadingModel:
    """Script a run that proposes the gated flowchart and says it waits, then what follows the verdict."""
    return prompt_reading(
        [
            call("retrieve_tools", {"exact_tool_names": ["create_flowchart"]}, call_id="tc_find"),
            call("create_flowchart", FLOWCHART, call_id="tc_flow"),
            WAITING,
            *after_the_verdict,
        ]
    )


def redeem() -> Any:
    return call(
        "execute",
        {
            "task_description": "draw the approved flowchart",
            "tool_name": "approve",
            "data": {"id": READ_APPROVAL_ID},
        },
        call_id="tc_redeem",
    )


async def ask_before(user_id: str, tool_name: str) -> None:
    """Set the user to be asked before every call of the tool, as their HIL settings would."""
    await user_repository.set_hil_preference_fields(
        user_id, mode="always_ask", tool_overrides={tool_name: True}
    )
