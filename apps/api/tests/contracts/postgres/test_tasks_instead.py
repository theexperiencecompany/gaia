"""What the user writes in place of a yes or a no: read, carried to the task, and never run as it was shown."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.repositories.approval_ledger import approval_ledger_repository, new_approval_id
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.tasks import task_repository
from app.models.hil_models import ApprovalProposal
from app.models.jev_models import JevDecisionsResponse
from app.models.task_ask_models import AskDraft, KeptAsk
from app.models.task_models import TaskAnswer
from app.schemas.tasks import TaskCreateRequest, TaskRewriteRequest
from app.services.conversation_service import get_or_create_task_conversation
from app.services.tasks import instead, writing
from app.utils.errors import AppError
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context

ME, OTHER = "6812f0b3c9a14e2b7d5a9b01", "6812f0b3c9a14e2b7d5a9b02"


@pytest.fixture(autouse=True)
async def people(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    for user in (ME, OTHER):
        await make_user(user)


@pytest.fixture(autouse=True)
def as_a_user() -> Iterator[None]:
    with analytics_context(worker_context(Trigger.INTERACTIVE)):
        yield


async def _task() -> str:
    request = TaskCreateRequest.model_validate({"title": "Dinner", "assignee": "gaia"})
    return (await writing.create_task(ME, request, "UTC")).id


async def _stopped_at(task: str, summary: str) -> str:
    chat = await get_or_create_task_conversation(ME, task, "Dinner")
    return await approval_ledger_repository.register(
        ApprovalProposal(
            conversation_id=chat,
            user_id=ME,
            fingerprint=summary,
            tool_name="GOOGLECALENDAR_CREATE_EVENT",
            args={"summary": summary},
            summary=summary,
            owner_run_type="task",
            owner_id=task,
        ),
        new_approval_id(),
    )


def _reads(still_wanted: float) -> AsyncMock:
    answer = {"answers": {"still_wanted": {"type": "noul", "noul": still_wanted}}}
    return AsyncMock(return_value=JevDecisionsResponse.model_validate(answer))


async def _outcomes(*approvals: str) -> list[tuple[str | None, str | None]]:
    rows = [await approval_ledger_repository.get_by_approval_id(each) for each in approvals]
    return [(row.outcome, row.feedback) for row in rows if row is not None]


@pytest.mark.parametrize(
    ("still_wanted", "words", "outcome"),
    [(0.9, "yes, but at 8", "approved"), (0.1, "no, ask her for Friday", "denied")],
)
async def test_their_words_are_a_yes_or_a_no_and_go_along_either_way(
    still_wanted: float, words: str, outcome: str
) -> None:
    task = await _task()
    approval = await _stopped_at(task, "Add “Dinner” on Thursday at 7 PM")
    with patch.object(instead, "post_decisions", _reads(still_wanted)) as asked:
        await instead.do_instead(ME, task, [], words)
    assert asked.await_args is not None
    assert asked.await_args.args[0]["user_wrote"] == words
    assert await _outcomes(approval) == [(outcome, words)]


async def test_only_the_one_they_wrote_about_is_decided() -> None:
    task = await _task()
    first, second = await _stopped_at(task, "Email Dana"), await _stopped_at(task, "Email Raj")
    with patch.object(instead, "post_decisions", _reads(0.1)):
        await instead.do_instead(ME, task, [second], "not Raj")
    assert await _outcomes(first, second) == [(None, None), ("denied", "not Raj")]


async def test_words_nobody_could_read_are_never_a_yes() -> None:
    task = await _task()
    approval = await _stopped_at(task, "Email Dana")
    with patch.object(instead, "post_decisions", AsyncMock(side_effect=TimeoutError)):
        await instead.do_instead(ME, task, [], "hmm")
    assert await _outcomes(approval) == [("denied", "hmm")]


async def test_what_no_longer_waits_or_is_not_theirs_is_refused() -> None:
    task = await _task()
    approval = await _stopped_at(task, "Email Dana")
    for user, chosen in ((OTHER, [approval]), (ME, ["gone"])):
        with pytest.raises(AppError, match="isn't waiting"):
            await instead.do_instead(user, task, chosen, "no")
    assert await _outcomes(approval) == [(None, None)]


async def test_a_draft_they_did_not_want_is_dropped_and_their_words_reach_the_task(
    pg_engine: AsyncEngine,
) -> None:
    task_id = await _task()
    draft = AskDraft(
        to_name="Tom Reyes", call_name="Tom", to=["t@x.co"], subject="Re: 214", body="Pay"
    )
    await task_ask_repository.keep(
        KeptAsk(user_id=ME, task_id=task_id, happened="Unpaid.", question="Remind?", draft=draft)
    )
    task = await task_repository.get(task_id, user_id=ME)
    assert task is not None
    words = "No, he told me he pays on Friday"
    await instead.set_aside(ME, task, TaskRewriteRequest(text="Pay", change=words))

    assert await task_ask_repository.get(task_id, user_id=ME) is None
    async with pg_engine.connect() as connection:
        (payload,) = (await connection.execute(text("SELECT payload FROM task_events"))).scalars()
    told = TaskAnswer.model_validate(payload)
    assert words in told.note
    assert "Tom Reyes" in told.note
    assert told.answered is not None
    assert (told.answered.words, "not approved" in told.answered.question) == (words, True)

    with pytest.raises(AppError, match="isn't waiting"):
        await instead.set_aside(ME, task, TaskRewriteRequest(text="Pay", change=words))


async def test_a_text_of_an_approval_they_did_not_want_is_a_no_to_it() -> None:
    task_id = await _task()
    approval = await _stopped_at(task_id, "Email Dana")
    task = await task_repository.get(task_id, user_id=ME)
    assert task is not None
    request = TaskRewriteRequest(text="Hi", change="not this week", approval_ids=[approval])
    await instead.set_aside(ME, task, request)
    assert await _outcomes(approval) == [("denied", "not this week")]
