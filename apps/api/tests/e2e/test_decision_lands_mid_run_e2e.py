"""E2E: a no, a no with a change or an expiry reaches the run that asked as that decision, whenever it lands.

Real: the send route, the decision route and the expiry sweep, the comms and executor graphs, the
finish gate, the busy lock, the inbox and the carry run, on real Postgres, Redis and the Postgres
checkpointer. Substituted: both graphs' model (scripted), the tool store, the memory engine and
the WebSocket fan-out (the e2e step stack).

Not exercised: a real LLM, so not whether one makes the change a no asks for.
"""

from __future__ import annotations

import asyncio
from enum import StrEnum
import re
from typing import Any
from uuid import uuid4

from httpx import AsyncClient
from langchain_core.messages import BaseMessage
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.repositories.approval_ledger import approval_ledger_repository
from app.models.conversation_log_models import (
    ApprovalDecided,
    ApprovalRequested,
    Reply,
    WorkFinished,
)
from app.models.user_models import AuthenticatedUser
from app.services.conversation.sweeper import sweep_conversations
from shared.py.approvals import ActionResult
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call, finished, streaming_model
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


async def _decide(
    decision: Decision, client: AsyncClient, engine: AsyncEngine, asked: ApprovalRequested
) -> None:
    if decision is Decision.EXPIRY:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE conversation_entries SET body = jsonb_set(body, '{expires_at}',"
                    " to_jsonb(now() - interval '1 day'))"
                    " WHERE approval_id = :approval_id AND kind = 'approval_requested'"
                ),
                {"approval_id": asked.approval_id},
            )
        await sweep_conversations()
        return
    body = {"decision": "deny"}
    if feedback := FEEDBACK.get(decision):
        body["feedback"] = feedback
    decided = await client.post(f"/api/v1/approvals/{asked.approval_id}/decision", json=body)
    assert decided.status_code == 200, decided.text


async def _ask_and_decide(
    executor: PromptReadingModel,
    decision: Decision,
    lands: Lands,
    conversation_id: str,
    client: AsyncClient,
    engine: AsyncEngine,
    user_id: str,
) -> None:
    """Send the ask and decide its approval while the run that asked is held in its next model call, or once it ended."""
    held = executor.hold_calls_seeing("PENDING ap_")
    sent = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"message_id": str(uuid4()), "text": ASK},
    )
    assert sent.status_code == 202, sent.text
    try:
        async with asyncio.timeout(_WAIT_SECONDS):
            await held.reached.wait()
            if lands is Lands.AFTER_THE_RUN:
                held.released.set()
                await drain_background_runs()
            [asked] = entries_of(await replayed(conversation_id, user_id), ApprovalRequested)
            await _decide(decision, client, engine, asked)
    finally:
        held.released.set()
        await drain_background_runs()


def _sent_back(executor: PromptReadingModel) -> list[str]:
    return [str(m.content) for m in executor.prompts[-1] if _REFUSED in str(m.content)]


async def _said_after_the_decision(conversation_id: str, user_id: str) -> list[str]:
    shown = await replayed(conversation_id, user_id)
    decided = max(n for n, entry in enumerate(shown) if isinstance(entry, ApprovalDecided))
    return [e.text for n, e in enumerate(shown) if isinstance(e, Reply) and n > decided]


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
    open_stack: OpenStack,
    owner: AuthenticatedUser,
    client: AsyncClient,
    pg_engine: AsyncEngine,
    decision: Decision,
    lands: Lands,
) -> None:
    await ask_before(owner.user_id, "create_flowchart")
    conversation_id = str(uuid4())
    executor = _executor(lands, [CLOSING])

    async with open_stack(executor=executor, comms=_comms()):
        await _ask_and_decide(
            executor, decision, lands, conversation_id, client, pg_engine, owner.user_id
        )

    assert _sent_back(executor) == []
    # The two calls that asked, the one the decision met, and the closing.
    assert len(executor.prompts) == 4
    assert await _said_after_the_decision(conversation_id, owner.user_id) == [CLOSING]
    reports = entries_of(await replayed(conversation_id, owner.user_id), WorkFinished)
    assert reports[-1].report == CLOSING
    # A closing is told as it is, never under the outcome the asking run declared.
    assert reports[-1].note == ""


@pytest.mark.parametrize("lands", list(Lands))
async def test_a_no_with_a_change_gets_the_change_done(
    open_stack: OpenStack,
    owner: AuthenticatedUser,
    client: AsyncClient,
    pg_engine: AsyncEngine,
    lands: Lands,
) -> None:
    await ask_before(owner.user_id, "create_flowchart")
    conversation_id = str(uuid4())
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
        await _ask_and_decide(
            executor,
            Decision.NO_WITH_A_CHANGE,
            lands,
            conversation_id,
            client,
            pg_engine,
            owner.user_id,
        )
        first, changed = entries_of(
            await replayed(conversation_id, owner.user_id), ApprovalRequested
        )
        approved = await client.post(
            f"/api/v1/approvals/{changed.approval_id}/decision", json={"decision": "approve"}
        )
        assert approved.status_code == 200, approved.text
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
    assert await _said_after_the_decision(conversation_id, owner.user_id) == [DREW_IT]
