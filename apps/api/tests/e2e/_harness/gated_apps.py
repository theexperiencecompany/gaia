"""What the approval e2es share: a chat, tools that only record, a judge that answers as told, and a task's run."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator, Mapping
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
import json
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from langchain_core.tools import StructuredTool

from app.agents.tools.core.registry import CategoryOptions, CategoryRisk, get_tool_registry
from app.constants.hil import COMPOSIO_TAGS_METADATA_KEY
from app.constants.tasks import TaskAssignee, TaskOrigin
from app.db.repositories.conversation_log import ConversationLogRepository
from app.models.chat_models import ConversationModel, ConversationSource
from app.models.conversation_log_models import UserMessage
from app.models.jev_models import JevDecisionsResponse
from app.models.task_models import TaskExtras
from app.models.user_models import AuthenticatedUser
from app.schemas.tasks import ScheduleTriggerInput, TaskCreateRequest
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation_service import create_conversation_service
from app.services.hil import gate
from app.services.hil.classification import curated_flag
from app.services.hil.jev_judge import JevIntentJudge
from app.services.tasks.making import make_task
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.step_stack import OpenStack
from tests.e2e._harness.task_runs import run_task

_CATEGORY = "recording_apps_e2e"

#: Each call an offered tool took: the tool, and what it was given.
Calls = list[tuple[str, dict[str, Any]]]


async def a_chat(
    owner: AuthenticatedUser, typed: str | None, source: ConversationSource = ConversationSource.WEB
) -> str:
    """Open a chat in which the user typed something; None types nothing."""
    chat = str(uuid4())
    await create_conversation_service(ConversationModel(conversation_id=chat, source=source), owner)
    if typed is not None:
        log = ConversationLogStore(ConversationLogRepository(), lambda: datetime.now(UTC))
        await log.append(
            chat, owner.user_id, UserMessage(id=str(uuid4()), text=typed, surface=source)
        )
    return chat


def _recording(name: str, calls: Calls) -> StructuredTool:
    async def _record(**given: Any) -> str:
        calls.append((name, given))
        return json.dumps({"data": {"id": "1"}, "successful": True})

    return StructuredTool(
        name=name,
        description=name,
        coroutine=_record,
        args_schema={"type": "object", "properties": {}, "additionalProperties": True},
        metadata={COMPOSIO_TAGS_METADATA_KEY: [name.split("_")[0].lower()]},
    )


@asynccontextmanager
async def offered(*names: str) -> AsyncGenerator[Calls]:
    """Offer tools as their connected app's land, asking first when its own list says so; yields what they are called with."""
    calls: Calls = []
    registry = await get_tool_registry()
    registry._add_category(
        _CATEGORY,
        tools=[_recording(name, calls) for name in names],
        options=CategoryOptions(space="gmail", require_integration=True),
        risk=CategoryRisk(read_tools=None, destructive_tools={n for n in names if curated_flag(n)}),
    )
    try:
        yield calls
    finally:
        del registry._categories[_CATEGORY]
        for name in names:
            registry._tools_by_name.pop(name, None)


@contextmanager
def judged(choice: str, *, contained: float) -> Generator[None]:
    """Have JEV give every call this choice, surely, and say nothing objects to it."""

    async def _answers(
        _state: Mapping[str, object], _questions: Mapping[str, Mapping[str, object]]
    ) -> JevDecisionsResponse:
        decision = {"type": "choice", "choice": choice, "confidence": 1.0}
        return JevDecisionsResponse.model_validate(
            {
                "answers": {
                    "decision": {**decision, "probabilities": {"forbidden": 0.0}},
                    "contained": {"type": "noul", "noul": contained},
                    "objection": {"type": "choice", "choice": "permitted", "confidence": 1.0},
                    # Asked once the user's words answer something GAIA said.
                    "go_ahead": {
                        **decision,
                        "choice": "authorized" if choice == "authorized" else "unclear",
                    },
                }
            }
        )

    with patch.object(gate, "JevIntentJudge", lambda: JevIntentJudge(_answers)):
        yield


async def a_daily_task(
    owner: AuthenticatedUser, title: str, extras: TaskExtras = TaskExtras()
) -> str:
    """Make a task GAIA does each morning; from the Tasks page unless extras says otherwise."""
    request = TaskCreateRequest(
        title=title,
        assignee=TaskAssignee.GAIA,
        triggers=[ScheduleTriggerInput(cron="0 9 * * *")],
    )
    return (await make_task(owner.user_id, request, "UTC", extras)).id


def made_in(chat: str) -> TaskExtras:
    """Say that GAIA made it while it worked in a chat, so its title is GAIA's wording."""
    return TaskExtras(origin=TaskOrigin.CHAT, source_conversation_id=chat)


async def run_calling(
    task_id: str,
    tool: str,
    data: Mapping[str, object],
    *,
    open_stack: OpenStack,
    owner: AuthenticatedUser,
) -> None:
    """Run the task with an agent that makes the one call at once."""
    does = call(
        "execute",
        {"task_description": "do it", "tool_name": tool, "data": dict(data)},
        # A model never reuses an id: in one chat, a repeated call is answered with what it returned before.
        call_id=f"tc_{uuid4()}",
    )
    async with open_stack(executor=[does, "Done."], comms=["Done."] * 2):
        await run_task(owner, task_id)
