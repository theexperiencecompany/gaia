"""E2E: a no, a no with a change or an expiry reaches the run that asked as that decision, whenever it lands.

Real: the send route, the decision route and the expiry sweep, the comms and executor graphs, the
finish gate, the busy lock, the inbox and the carry run, on real Postgres, Redis and the Postgres
checkpointer. Substituted: both graphs' model (scripted), the tool store, the memory engine and
the WebSocket fan-out (the e2e step stack).

Not exercised: a real LLM, so not whether one makes the change a no asks for.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import StrEnum
import re
from typing import Any
from uuid import uuid4

from httpx import AsyncClient
from langchain_core.messages import BaseMessage
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.constants.conversation import SETTLED_AS
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.models.conversation_log_models import (
    ApprovalDecided,
    ApprovalRequested,
    Entry,
    Reply,
    WorkFinished,
)
from app.models.user_models import AuthenticatedUser
from app.services.conversation.sweeper import sweep_conversations
from shared.py.approvals import ActionResult, ApprovalOutcome
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import asked, call, finished, streaming_model
from tests.e2e._harness.step_stack import OpenStack, entries_of, replayed
from tests.e2e.test_tracked_todo_chat_e2e import (
    FLOWCHART,
    PromptReadingModel,
    ask_before,
    prompt_reading,
    redeem,
)

pytestmark = pytest.mark.e2e

ASK = "draw the deploy's checks"
STALE_ASK = "Waiting for your approval to draw it."
CLOSING = "Skipped the flowchart; the rest is done."
CHANGE = "make it top to bottom"
CHANGED = {**FLOWCHART, "direction": "TB"}
DREW_IT = "Drew it top to bottom."
_REFUSED = "Not finished:"
_REPORT = re.compile(r"so report it in your reply: (.*)\]$", re.DOTALL)
_WAIT_SECONDS = 40.0


class Decision(StrEnum):
    EXPIRY = "expiry"
    NO = "no"
    NO_WITH_A_REASON = "no_with_a_reason"
    NO_WITH_A_CHANGE = "no_with_a_change"


FEEDBACK = {Decision.NO_WITH_A_REASON: "I drew it myself", Decision.NO_WITH_A_CHANGE: CHANGE}


class Lands(StrEnum):
    MID_RUN = "mid_run"
    DURING_THE_LAST_CALL = "during_the_last_call"
    AFTER_THE_RUN = "after_the_run"


class ReportingComms(PromptReadingModel):
    """Comms that says a finished work's report word for word, so a reply shows what the run reported."""

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> Any:
        result = super()._generate(messages, *args, **kwargs)
        reports = [r for m in messages if (r := _REPORT.search(str(m.content)))]
        if reports:
            result.generations[0].message.content = reports[-1].group(1)
        return result


def _find(call_id: str) -> Any:
    return call("retrieve_tools", {"exact_tool_names": ["create_flowchart"]}, call_id=call_id)


def _executor(lands: Lands, after: list[Any]) -> PromptReadingModel:
    asked = [_find("tc_find"), call("create_flowchart", FLOWCHART, call_id="tc_flow")]
    goes_on = _find("tc_more") if lands is Lands.MID_RUN else finished(STALE_ASK)
    # A run sent back repeats its honest closing: it has nothing else to say.
    return prompt_reading([*asked, goes_on, *after, *[after[-1]] * 20])


def _comms() -> ReportingComms:
    script = [call("call_executor", {"task": ASK}, call_id="tc_exec"), *["On it."] * 20]
    return ReportingComms(responses=streaming_model(script).responses)


@dataclass
class Chat:
    """One user's conversation, driven the way its screen and the expiry sweep drive it."""

    client: AsyncClient
    engine: AsyncEngine
    user_id: str
    id: str = field(default_factory=lambda: str(uuid4()))

    async def shown(self) -> list[Entry]:
        return await replayed(self.id, self.user_id)

    async def answer(self, approval_id: str, decision: str, feedback: str | None = None) -> None:
        body = {"decision": decision} | ({"feedback": feedback} if feedback else {})
        decided = await self.client.post(f"/api/v1/approvals/{approval_id}/decision", json=body)
        assert decided.status_code == 200, decided.text

    async def decide(self, decision: Decision) -> None:
        [asked] = entries_of(await self.shown(), ApprovalRequested)
        if decision is not Decision.EXPIRY:
            await self.answer(asked.approval_id, "deny", FEEDBACK.get(decision))
            return
        async with self.engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE conversation_entries SET body = jsonb_set(body, '{expires_at}',"
                    " to_jsonb(now() - interval '1 day'))"
                    " WHERE approval_id = :approval_id AND kind = 'approval_requested'"
                ),
                {"approval_id": asked.approval_id},
            )
        await sweep_conversations()

    async def ask_and_decide(
        self, executor: PromptReadingModel, decision: Decision, lands: Lands
    ) -> None:
        """Send the ask and decide its approval while the run that asked is held in its next model call, or once it ended."""
        held = executor.hold_calls_seeing("PENDING ap_")
        sent = await self.client.post(
            f"/api/v1/conversations/{self.id}/messages",
            json={"message_id": str(uuid4()), "text": ASK},
        )
        assert sent.status_code == 202, sent.text
        try:
            async with asyncio.timeout(_WAIT_SECONDS):
                await held.reached.wait()
                if lands is Lands.AFTER_THE_RUN:
                    held.released.set()
                    await drain_background_runs()
                await self.decide(decision)
        finally:
            held.released.set()
            await drain_background_runs()

    async def said_after_the_decision(self) -> list[str]:
        shown = await self.shown()
        decided = max(n for n, entry in enumerate(shown) if isinstance(entry, ApprovalDecided))
        return [e.text for n, e in enumerate(shown) if isinstance(e, Reply) and n > decided]


@pytest.fixture
async def chat(owner: AuthenticatedUser, client: AsyncClient, pg_engine: AsyncEngine) -> Chat:
    """Open a conversation whose user is asked before a flowchart is drawn."""
    await ask_before(owner.user_id, "create_flowchart")
    return Chat(client, pg_engine, owner.user_id)


def _sent_back(executor: PromptReadingModel) -> list[str]:
    return [str(m.content) for m in executor.prompts[-1] if _REFUSED in str(m.content)]


@pytest.mark.parametrize(
    ("decision", "lands"),
    [
        (Decision.EXPIRY, Lands.MID_RUN),
        (Decision.EXPIRY, Lands.DURING_THE_LAST_CALL),
        (Decision.EXPIRY, Lands.AFTER_THE_RUN),
        (Decision.NO, Lands.MID_RUN),
        (Decision.NO, Lands.DURING_THE_LAST_CALL),
        # A plain no after the run is final: nothing is left to tell (the screen suite pins it).
        # A no can also say why rather than what to change: then nothing more is to be done.
        (Decision.NO_WITH_A_REASON, Lands.MID_RUN),
        (Decision.NO_WITH_A_REASON, Lands.DURING_THE_LAST_CALL),
        (Decision.NO_WITH_A_REASON, Lands.AFTER_THE_RUN),
    ],
)
async def test_a_refusal_ends_the_work_in_one_honest_report_whenever_it_lands(
    open_stack: OpenStack, chat: Chat, decision: Decision, lands: Lands
) -> None:
    executor = _executor(lands, [CLOSING])

    async with open_stack(executor=executor, comms=_comms()):
        await chat.ask_and_decide(executor, decision, lands)

    assert _sent_back(executor) == []
    # The two calls that asked, the one the decision met, and the closing.
    assert len(executor.prompts) == 4
    assert await chat.said_after_the_decision() == [CLOSING]
    reports = entries_of(await chat.shown(), WorkFinished)
    assert reports[-1].report == CLOSING
    # A closing is told as it is, never under the outcome the asking run declared.
    assert reports[-1].note == ""


@pytest.mark.parametrize("lands", list(Lands))
async def test_a_no_with_a_change_gets_the_change_done(
    open_stack: OpenStack, chat: Chat, lands: Lands
) -> None:
    executor = _executor(
        lands,
        [
            call("create_flowchart", CHANGED, call_id="tc_changed"),
            finished(STALE_ASK),
            redeem(),
            DREW_IT,
        ],
    )

    async with open_stack(executor=executor, comms=_comms()):
        await chat.ask_and_decide(executor, Decision.NO_WITH_A_CHANGE, lands)
        first, changed = entries_of(await chat.shown(), ApprovalRequested)
        await chat.answer(changed.approval_id, "approve")
        await drain_background_runs()

    [told] = [
        str(m.content)
        for m in executor.prompts[3]
        if f"DECISION {first.approval_id}=" in str(m.content)
    ]
    assert CHANGE in told
    assert _sent_back(executor) == []
    assert len(executor.prompts) == 7
    refused = await approval_ledger_repository.get_by_approval_id(first.approval_id)
    drawn = await approval_ledger_repository.get_by_approval_id(changed.approval_id)
    assert refused is not None and refused.action is None
    assert drawn is not None and drawn.action is ActionResult.EXECUTED
    assert drawn.args["direction"] == "TB"
    assert await chat.said_after_the_decision() == [DREW_IT]


@pytest.mark.parametrize("lands", list(Lands))
@pytest.mark.parametrize(
    ("decision", "settled"),
    [
        (Decision.EXPIRY, ApprovalOutcome.EXPIRED),
        (Decision.NO_WITH_A_REASON, ApprovalOutcome.DENIED),
    ],
)
async def test_a_reply_to_a_run_that_ends_on_a_question_is_told_what_was_not_done(
    open_stack: OpenStack, chat: Chat, decision: Decision, settled: ApprovalOutcome, lands: Lands
) -> None:
    """A question is the run's whole report, so nothing else tells the reply the call was skipped."""
    executor = _executor(lands, [asked("Connect Notion?")])

    async with open_stack(executor=executor, comms=_comms()) as stack:
        await chat.ask_and_decide(executor, decision, lands)

    told = " ".join(str(m.content) for m in stack.comms_model.prompts[-1])
    assert "Connect Notion?" in told
    assert SETTLED_AS[settled] in told
