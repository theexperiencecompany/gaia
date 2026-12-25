"""What a task is told once the user answers its approval, kept for the run that goes on with it."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME, World

from app.models.conversation_log_models import ApprovalDecided
from app.models.hil_models import ApprovalLedgerDocument
from app.models.task_models import TaskAnswer
from app.models.typed_answer import TypedAnswer
from app.services.hil import resume
from app.services.hil.errors import UnknownResumeOwnerError
from app.services.hil.prompts import TASK_DENIED_NOTE, TASK_EXPIRED_NOTE
from app.services.hil.resume import resume_task_after_approval, tell_task_no
from app.services.hil.ticket import approval_ticket
from shared.py.analytics import UserId
from shared.py.analytics.catalog.hil import HilResumed
from shared.py.approvals import ApprovalDecider, ApprovalOutcome

CHAT = "8f2a1c4e-0b3d-4a71-9c62-5d8e1f0a7b34"
YES = ApprovalDecided(
    id="approval:ap_1:decided",
    approval_id="ap_1",
    outcome=ApprovalOutcome.APPROVED,
    decider=ApprovalDecider.USER,
)
DENIED, EXPIRED = ApprovalOutcome.DENIED, ApprovalOutcome.EXPIRED
DAILY = {"kind": "schedule", "cron": "0 9 * * *"}


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, datetime.now(UTC))


@pytest.fixture(autouse=True)
def counted() -> Iterator[MagicMock]:
    with patch.object(resume, "capture") as capture:
        yield capture


def _card(task: str, **fields: object) -> ApprovalLedgerDocument:
    return ApprovalLedgerDocument.model_validate(
        {
            "approval_id": "ap_1",
            "conversation_id": CHAT,
            "user_id": ME,
            "fingerprint": "fp",
            "tool_name": "GMAIL_SEND_EMAIL",
            "args": {"to": "sam@acme.com"},
            "summary": "Send Sam the quote",
            "owner_run_type": "task",
            "owner_id": task,
            **fields,
        }
    )


async def _kept(world: World, task: str) -> list[tuple[str, dict[str, object]]]:
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text("SELECT event_key, payload FROM task_events WHERE task_id = :id"), {"id": task}
        )
        return [(str(key), dict(payload)) for key, payload in rows]


async def test_a_yes_is_kept_once_with_its_ticket_for_the_chat_that_asked(
    world: World, counted: MagicMock
) -> None:
    task = await world.make()
    card = _card(task, answered=TypedAnswer(question="Which seat?", words="Aisle please"))

    for _ in range(2):
        await resume_task_after_approval(card, YES)

    said = TaskAnswer(
        note=approval_ticket(card, YES),
        conversation_id=CHAT,
        approved="Send Sam the quote",
        answered=TypedAnswer(question="Which seat?", words="Aisle please"),
    )
    assert await _kept(world, task) == [("approval:ap_1", said.model_dump())]
    counted.assert_called_once_with(
        UserId(ME), HilResumed(approval_id="ap_1", owner_run_type="task")
    )


@pytest.mark.parametrize(
    ("outcome", "feedback", "note"),
    [
        (DENIED, None, TASK_DENIED_NOTE.format(action="Send Sam the quote", said="")),
        (
            DENIED,
            "10% cheaper first",
            TASK_DENIED_NOTE.format(
                action="Send Sam the quote", said=' They said: "10% cheaper first".'
            ),
        ),
        (EXPIRED, None, TASK_EXPIRED_NOTE.format(action="Send Sam the quote", said="")),
    ],
    ids=["a plain no", "a no with words", "no answer in time"],
)
async def test_a_no_is_kept_in_the_users_words_for_the_chat_that_asked(
    world: World, outcome: ApprovalOutcome, feedback: str | None, note: str
) -> None:
    task = await world.make()

    await tell_task_no(_card(task, feedback=feedback), outcome)

    # The words stand after the ask they were a no to, never on their own.
    asked = "May I do this: Send Sam the quote? It was not approved, and they wrote:"
    typed = None if feedback is None else TypedAnswer(question=asked, words=feedback)
    said = TaskAnswer(note=note, conversation_id=CHAT, answered=typed)
    assert await _kept(world, task) == [("approval:ap_1", said.model_dump())]


@pytest.mark.parametrize(
    ("outcome", "feedback", "is_told"),
    [(DENIED, None, False), (DENIED, "10% cheaper first", True), (EXPIRED, None, True)],
)
async def test_a_task_that_comes_round_by_itself_needs_no_run_for_a_plain_no(
    world: World, outcome: ApprovalOutcome, feedback: str | None, is_told: bool
) -> None:
    task = await world.make(DAILY)

    await tell_task_no(_card(task, feedback=feedback), outcome)

    assert bool(await _kept(world, task)) is is_told


@pytest.mark.parametrize("owner", [("chat", "conv-1"), (None, None)])
async def test_an_answer_to_no_task_fails_by_its_id(
    world: World, owner: tuple[str | None, str | None]
) -> None:
    kind, owner_id = owner
    card = _card("unused").model_copy(update={"owner_run_type": kind, "owner_id": owner_id})

    for answered in (resume_task_after_approval(card, YES), tell_task_no(card, DENIED)):
        with pytest.raises(UnknownResumeOwnerError, match="ap_1"):
            await answered
