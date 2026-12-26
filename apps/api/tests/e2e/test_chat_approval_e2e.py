"""E2E: an approval a chat message's work asks for, from the send to the user's decision, on live infra.

Real: the send route, the step and the comms graph, the executor graph on the Postgres
checkpointer, the HIL gate and ledger, the decision route and the conversation log on
Postgres, the events route's replay. Substituted: both graphs' model (scripted), the tool
store, the memory engine and the WebSocket fan-out (the e2e step stack).

Not exercised: a real LLM, and a device holding the events stream open (the log replay
is what the events route sends a device that connects).
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from httpx import AsyncClient
import pytest

from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.conversation_log import conversation_log_repository
from app.models.conversation_log_models import (
    ApprovalDecided,
    ApprovalRequested,
    Entry,
    UserMessage,
    WorkFinished,
    WorkStarted,
)
from app.models.conversation_screen_models import WorkItem, WorkStatus
from app.models.user_models import AuthenticatedUser
from app.services.conversation.screen import project_screen
from app.utils.artifact_utils import FILE_LINKS
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call
from tests.e2e._harness.step_stack import OpenStack, entries_of, replayed
from tests.e2e.test_tracked_todo_chat_e2e import (
    DRAWN,
    FLOWCHART,
    SKIPPED,
    WAITING,
    ask_before,
    gated_run,
    prompt_reading,
    redeem,
)

pytestmark = pytest.mark.e2e

ASK = "draw the deploy's flowchart"
NARRATED = "Your flowchart is ready."
FEEDBACK = "not this week"
WAITING_AGAIN = "Drew the flowchart. Waiting on your approval to tell you about it."
BOTH_DONE = "Drew the flowchart and told you."
#: Asks before it runs under always_ask by itself: no override of the user's names it.
TELL = {
    "title": "Flowchart",
    "message": "The deploy's flowchart is ready.",
    "channels": ["inapp"],
}
FIND_BOTH = call(
    "retrieve_tools",
    {"exact_tool_names": ["create_flowchart", "send_notification"]},
    call_id="tc_find",
)


async def _send(client: AsyncClient, conversation_id: str, text: str) -> None:
    sent = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages",
        json={"message_id": str(uuid4()), "text": text},
    )
    assert sent.status_code == 202, sent.text
    await drain_background_runs()


def _comms() -> list[Any]:
    return [call("call_executor", {"task": ASK}, call_id="tc_exec"), "On it.", NARRATED, NARRATED]


async def _ledger(approval_id: str) -> tuple[str | None, str | None]:
    row = await approval_ledger_repository.get_by_approval_id(approval_id)
    assert row is not None
    return row.outcome, row.action


async def _ask_and_park(
    client: AsyncClient, owner: AuthenticatedUser, conversation_id: str
) -> tuple[list[Entry], ApprovalRequested]:
    await _send(client, conversation_id, ASK)
    parked = await replayed(conversation_id, owner.user_id)
    (requested,) = entries_of(parked, ApprovalRequested)
    return parked, requested


@pytest.mark.usefixtures("pg_engine")
class TestAnApprovalAChatMessagesWorkAsksFor:
    async def test_the_request_is_logged_on_the_messages_work_and_the_call_waits(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        client: AsyncClient,
    ) -> None:
        """Regression: a chat turn on the step carried no run identity, so the gate let every call through."""
        await ask_before(owner.user_id, "create_flowchart")
        conversation_id = str(uuid4())

        async with open_stack(executor=gated_run([]), comms=_comms()):
            parked, requested = await _ask_and_park(client, owner, conversation_id)

        (message,) = entries_of(parked, UserMessage)
        (work,) = entries_of(parked, WorkStarted)
        (finished,) = entries_of(parked, WorkFinished)
        assert work.answers == (message.id,)
        assert requested.task_id == work.task_id
        assert "flowchart" in requested.description.headline.lower()
        # The gated call did not run: the work ended on the proposal, and the ledger waits.
        assert finished.report == WAITING
        assert await _ledger(requested.approval_id) == (None, None)
        assert entries_of(parked, ApprovalDecided) == []

    async def test_approving_logs_the_decision_and_resumes_the_work(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        client: AsyncClient,
    ) -> None:
        await ask_before(owner.user_id, "create_flowchart")
        conversation_id = str(uuid4())

        async with open_stack(executor=gated_run([redeem(), DRAWN]), comms=_comms()):
            _, requested = await _ask_and_park(client, owner, conversation_id)
            decided = await client.post(
                f"/api/v1/approvals/{requested.approval_id}/decision", json={"decision": "approve"}
            )
            await drain_background_runs()

        assert decided.json()["outcome"] == "approved"
        shown = await replayed(conversation_id, owner.user_id)
        # The decision, then the same decision restated with what its action came to.
        assert [
            (d.approval_id, d.outcome, d.decider, d.action)
            for d in entries_of(shown, ApprovalDecided)
        ] == [
            (requested.approval_id, "approved", "user", None),
            (requested.approval_id, "approved", "user", "executed"),
        ]
        assert [finished.report for finished in entries_of(shown, WorkFinished)] == [WAITING, DRAWN]
        # The same outcome on the ledger row, and the action's result beside it.
        assert await _ledger(requested.approval_id) == ("approved", "executed")

    async def test_denying_logs_the_decision_and_tells_the_model(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        client: AsyncClient,
    ) -> None:
        await ask_before(owner.user_id, "create_flowchart")
        conversation_id = str(uuid4())
        executor = gated_run([SKIPPED])

        async with open_stack(executor=executor, comms=_comms()):
            _, requested = await _ask_and_park(client, owner, conversation_id)
            before = len(executor.prompts)
            decided = await client.post(
                f"/api/v1/approvals/{requested.approval_id}/decision",
                json={"decision": "deny", "feedback": FEEDBACK},
            )
            await drain_background_runs()

        assert decided.json()["outcome"] == "denied"
        shown = await replayed(conversation_id, owner.user_id)
        (decision,) = entries_of(shown, ApprovalDecided)
        assert (decision.outcome, decision.decider) == ("denied", "user")
        assert await _ledger(requested.approval_id) == ("denied", None)
        told = " ".join(str(m.content) for prompt in executor.prompts[before:] for m in prompt)
        assert FEEDBACK in told
        assert entries_of(shown, WorkFinished)[-1].report.startswith(SKIPPED)


async def _decide(client: AsyncClient, approval_id: str) -> None:
    decided = await client.post(
        f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"}
    )
    assert decided.json()["outcome"] == "approved", decided.text
    await drain_background_runs()


async def _work_shown(conversation_id: str, user_id: str) -> tuple[WorkStatus, dict[str, str]]:
    """Read what a reload shows for the request's work: its status, and each approval card's by its tool."""
    entries = await conversation_log_repository.read_log(conversation_id, user_id=user_id)
    (work,) = [
        item
        for item in project_screen(conversation_id, entries or [], FILE_LINKS)
        if isinstance(item, WorkItem)
    ]
    return work.status, {
        card.data.gated_tool_name: str(card.data.action or card.data.status)
        for card in work.approvals
    }


@pytest.mark.usefixtures("pg_engine")
class TestTwoGatedCallsInOneRequest:
    """Issue #908: the first card stayed pending for ever and the second approval never showed."""

    async def test_a_run_that_asks_again_after_an_approval_settles_the_first_card_and_shows_the_second(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        client: AsyncClient,
    ) -> None:
        await ask_before(owner.user_id, "create_flowchart")
        conversation_id = str(uuid4())
        executor = prompt_reading(
            [
                FIND_BOTH,
                call("create_flowchart", FLOWCHART, call_id="tc_flow"),
                WAITING,
                redeem(),
                call("send_notification", TELL, call_id="tc_tell"),
                WAITING_AGAIN,
                {**redeem(), "id": "tc_redeem_second"},
                BOTH_DONE,
            ]
        )

        async with open_stack(executor=executor, comms=[*_comms(), NARRATED], replays=False):
            _, first = await _ask_and_park(client, owner, conversation_id)
            assert await _work_shown(conversation_id, owner.user_id) == (
                WorkStatus.AWAITING_APPROVAL,
                {"create_flowchart": "waiting"},
            )

            await _decide(client, first.approval_id)
            asked_again = await _work_shown(conversation_id, owner.user_id)
            _, second = entries_of(
                await replayed(conversation_id, owner.user_id), ApprovalRequested
            )

            await _decide(client, second.approval_id)
            finished = await _work_shown(conversation_id, owner.user_id)

        assert asked_again == (
            WorkStatus.AWAITING_APPROVAL,
            {"create_flowchart": "executed", "send_notification": "waiting"},
        )
        assert finished == (
            WorkStatus.DONE,
            {"create_flowchart": "executed", "send_notification": "executed"},
        )
        assert await _ledger(first.approval_id) == ("approved", "executed")
        assert await _ledger(second.approval_id) == ("approved", "executed")

    async def test_two_calls_asked_together_each_show_a_card_that_settles_on_its_own(
        self,
        open_stack: OpenStack,
        owner: AuthenticatedUser,
        client: AsyncClient,
    ) -> None:
        await ask_before(owner.user_id, "create_flowchart")
        conversation_id = str(uuid4())
        executor = prompt_reading(
            [
                FIND_BOTH,
                [
                    call("create_flowchart", FLOWCHART, call_id="tc_flow"),
                    call("send_notification", TELL, call_id="tc_tell"),
                ],
                WAITING,
                redeem(),
                DRAWN,
                {**redeem(), "id": "tc_redeem_second"},
                BOTH_DONE,
            ]
        )

        async with open_stack(executor=executor, comms=[*_comms(), NARRATED], replays=False):
            await _send(client, conversation_id, ASK)
            asked = await _work_shown(conversation_id, owner.user_id)
            approvals = {
                request.gated_tool_name: request.approval_id
                for request in entries_of(
                    await replayed(conversation_id, owner.user_id), ApprovalRequested
                )
            }

            await _decide(client, approvals["create_flowchart"])
            one_left = await _work_shown(conversation_id, owner.user_id)
            await _decide(client, approvals["send_notification"])
            finished = await _work_shown(conversation_id, owner.user_id)

        assert asked == (
            WorkStatus.AWAITING_APPROVAL,
            {"create_flowchart": "waiting", "send_notification": "waiting"},
        )
        assert one_left == (
            WorkStatus.AWAITING_APPROVAL,
            {"create_flowchart": "executed", "send_notification": "waiting"},
        )
        assert finished == (
            WorkStatus.DONE,
            {"create_flowchart": "executed", "send_notification": "executed"},
        )
