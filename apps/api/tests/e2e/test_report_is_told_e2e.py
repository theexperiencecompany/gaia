"""E2E: a finished result is told to the user, whatever wordless way the reply's run tries to end.

Real: the send route, the step and its ledger, the comms graph with its real call_executor,
answered, react and stay_silent, the executor graph and its run, on real Postgres, Redis and the
Postgres checkpointer. Substituted: both graphs' model (scripted), the tool store, the memory
engine and the WebSocket fan-out (the e2e step stack).

Not exercised: a real LLM, so not how often one ends a result's turn without a word.
"""

from typing import Any
from uuid import uuid4

from httpx import AsyncClient
import pytest

from app.models.conversation_log_models import Reply, ReplySettled, WorkFinished
from app.models.user_models import AuthenticatedUser
from shared.py.conversation_wire import FailureReason, ReplyOutcome
from tests.e2e._harness.background import drain_background_runs
from tests.e2e._harness.graph_run import call, finished
from tests.e2e._harness.step_stack import OpenStack, Stack, entries_of, replayed

pytestmark = pytest.mark.e2e

ASK = "how many invoices are open?"
ACK = "On it."
TOLD = "Three invoices are open."
NAMES_THE_OLD_MESSAGE = call("answered", {"message_ids": [1]}, call_id="tc_answered")
REACTS_TO_IT = call("react", {"emoji": "👍", "message_id": 1}, call_id="tc_react")
STAYS_SILENT = call("stay_silent", {"reason": "they already have it"}, call_id="tc_silent")


async def _ask(
    open_stack: OpenStack, client: AsyncClient, conversation_id: str, after_the_ack: list[Any]
) -> Stack:
    """Ask for work that hands off, then script how the turn that gets its result goes."""
    executor = [call("read_manual", {"topic": "goals"}, call_id="r1"), finished(TOLD)]
    comms = [call("call_executor", {"task": ASK}, call_id="tc_exec"), ACK, *after_the_ack]
    async with open_stack(executor=executor, comms=comms) as stack:
        sent = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"message_id": str(uuid4()), "text": ASK},
        )
        assert sent.status_code == 202, sent.text
        await drain_background_runs()
    return stack


async def _said(conversation_id: str, owner: AuthenticatedUser) -> list[str]:
    shown = await replayed(conversation_id, owner.user_id)
    return [reply.text for reply in entries_of(shown, Reply) if reply.text]


async def _result_settled(conversation_id: str, owner: AuthenticatedUser) -> ReplySettled:
    shown = await replayed(conversation_id, owner.user_id)
    [work] = entries_of(shown, WorkFinished)
    [settled] = [s for s in entries_of(shown, ReplySettled) if work.task_id in s.narrates]
    return settled


@pytest.mark.parametrize(
    "wordless", [NAMES_THE_OLD_MESSAGE, REACTS_TO_IT], ids=["answered", "react"]
)
async def test_a_result_ended_without_a_word_is_told_once(
    open_stack: OpenStack, owner: AuthenticatedUser, client: AsyncClient, wordless: Any
) -> None:
    """The person heard only "On it." when the reply named the message that asked instead of answering it."""
    conversation_id = str(uuid4())

    await _ask(open_stack, client, conversation_id, [wordless, TOLD])

    assert await _said(conversation_id, owner) == [ACK, TOLD]
    settled = await _result_settled(conversation_id, owner)
    assert settled.outcome is ReplyOutcome.ANSWERED


async def test_a_result_kept_silent_on_purpose_stays_silent_at_once(
    open_stack: OpenStack, owner: AuthenticatedUser, client: AsyncClient
) -> None:
    conversation_id = str(uuid4())

    stack = await _ask(open_stack, client, conversation_id, [STAYS_SILENT])

    assert await _said(conversation_id, owner) == [ACK]
    assert (await _result_settled(conversation_id, owner)).outcome is ReplyOutcome.SILENT
    assert len(stack.comms_model.prompts) == 3


async def test_a_result_they_already_have_is_not_said_again(
    open_stack: OpenStack, owner: AuthenticatedUser, client: AsyncClient
) -> None:
    conversation_id = str(uuid4())

    await _ask(open_stack, client, conversation_id, [NAMES_THE_OLD_MESSAGE, STAYS_SILENT])

    assert await _said(conversation_id, owner) == [ACK]
    assert (await _result_settled(conversation_id, owner)).outcome is ReplyOutcome.SILENT


async def test_a_result_told_in_words_is_told_in_one_model_call(
    open_stack: OpenStack, owner: AuthenticatedUser, client: AsyncClient
) -> None:
    conversation_id = str(uuid4())

    stack = await _ask(open_stack, client, conversation_id, [TOLD])

    assert await _said(conversation_id, owner) == [ACK, TOLD]
    assert len(stack.comms_model.prompts) == 3


async def test_a_result_still_untold_after_the_reminder_fails_where_the_user_sees_it(
    open_stack: OpenStack, owner: AuthenticatedUser, client: AsyncClient
) -> None:
    conversation_id = str(uuid4())

    await _ask(open_stack, client, conversation_id, [NAMES_THE_OLD_MESSAGE, REACTS_TO_IT])

    settled = await _result_settled(conversation_id, owner)
    assert (settled.outcome, settled.failure) == (ReplyOutcome.FAILED, FailureReason.MODEL_ERROR)
