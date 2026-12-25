"""Who a draft goes to and which one it replaces, as Gmail's draft tools are told."""

from __future__ import annotations

from dataclasses import replace
from typing import cast
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.mail_threads import (
    GMAIL_CREATE_DRAFT_TOOL,
    GMAIL_DELETE_DRAFT_TOOL,
    GMAIL_UPDATE_DRAFT_TOOL,
)
from app.models.mail_thread_models import MailDecision, MailThread, SavedDraft
from app.models.task_ask_models import AskDraft
from app.services.tasks.jobs.mail_thread import drafts
from app.services.tasks.jobs.mail_thread.drafts import (
    DraftResult,
    change_draft,
    saved_draft,
    update_draft_arguments,
)
from app.services.tasks.jobs.mail_thread.facts import MailFacts
from app.services.tasks.jobs.mail_thread.standing import DraftStanding
from app.services.tasks.jobs.shape import Writer
from tests.unit.services.tasks.jobs.test_mail_thread_rules import _decision, _facts, _look, _view

pytestmark = pytest.mark.unit

THREAD = "t1"
OURS = SavedDraft(draft_id="r1", draft_message_id="d1", draft_for="m0")
SENT_BACK = {"id": "r2", "message": {"id": "d2", "threadId": "t9"}}
PRIYA = _view(
    "m1", "Priya Rao <priya@x.co>", to="Me <me@acme.dev>, Raj <raj@x.co>", cc="Al <al@y.co>"
)


async def _changed(facts: MailFacts, decision: MailDecision) -> tuple[DraftResult, AsyncMock]:
    """Carry a decision out against a Gmail that stands as it was read, and return its writes."""
    write = AsyncMock(return_value=SENT_BACK)
    writer = cast("Writer", type("W", (), {"wake": _look(), "write": write})())
    with patch.object(drafts, "_stands_as_read", AsyncMock(return_value=True)):
        return await change_draft(facts, decision, writer, thread_id=THREAD), write


def _held(standing: DraftStanding = DraftStanding.OURS) -> MailFacts:
    return _facts(PRIYA, standing=standing, kept=MailThread(last_message_id="m0", draft=OURS))


async def test_a_reply_goes_to_who_wrote_with_everyone_else_in_copy() -> None:
    result, write = await _changed(_facts(PRIYA), _decision(draft="write", draft_text=" Yes. "))
    write.assert_awaited_once_with(
        GMAIL_CREATE_DRAFT_TOOL,
        {
            "body": "Yes.",
            "is_html": False,
            "subject": "Re: Floor plan",
            "recipient_email": "priya@x.co",
            "extra_recipients": [],
            "cc": ["raj@x.co", "al@y.co"],
            "thread_id": THREAD,
        },
        account=None,
    )
    assert result.saved == SavedDraft(draft_id="r2", draft_message_id="d2", draft_for="m1")
    assert result.written == AskDraft(
        to_name="Priya Rao",
        call_name="Priya",
        to=["priya@x.co"],
        cc=["raj@x.co", "al@y.co"],
        subject="Re: Floor plan",
        body="Yes.",
    )


async def test_a_new_mail_opens_a_thread_of_its_own_and_takes_the_replys_place() -> None:
    facts = replace(_held(), messages=[_view("m1", "Priya <priya@x.co>", body="Ask bo@z.co")])
    asks_bo = _decision(draft="write", draft_text="Hello Bo.", write_to="Bo <bo@z.co>")
    result, write = await _changed(facts, asks_bo)
    removed, written = write.await_args_list
    assert removed.args == (GMAIL_DELETE_DRAFT_TOOL, {"draft_id": "r1"})
    assert written.args[0] == GMAIL_CREATE_DRAFT_TOOL
    assert (written.args[1]["recipient_email"], written.args[1]["cc"]) == ("bo@z.co", [])
    assert "thread_id" not in written.args[1]
    assert result.saved is not None and result.saved.draft_thread_id == "t9"


async def test_gaias_draft_is_changed_in_place() -> None:
    result, write = await _changed(_held(), _decision(draft="write", draft_text="Yes."))
    ((tool, data), _) = write.await_args_list[0]
    assert (tool, data["draft_id"], write.await_count) == (GMAIL_UPDATE_DRAFT_TOOL, "r1", 1)
    assert result.saved is not None and result.saved.draft_thread_id is None


async def test_a_draft_nobody_needs_any_more_is_taken_away() -> None:
    result, write = await _changed(_held(), _decision(draft="remove"))
    write.assert_awaited_once_with(GMAIL_DELETE_DRAFT_TOOL, {"draft_id": "r1"}, account=None)
    assert result == DraftResult(None)


async def test_a_draft_that_still_fits_answers_the_newest_mail_and_is_left_alone() -> None:
    result, write = await _changed(_held(), _decision(draft="keep"))
    write.assert_not_awaited()
    assert result.saved == OURS.model_copy(update={"draft_for": "m1"})


def test_the_users_own_words_go_to_the_same_people() -> None:
    said = AskDraft(
        to_name="Priya",
        call_name="Priya",
        to=["a@x.co", "b@x.co", "c@x.co"],
        cc=["d@x.co"],
        subject="Re: Plan",
        body="On Friday.",
    )
    told = {
        "body": "On Friday.",
        "is_html": False,
        "subject": "Re: Plan",
        "recipient_email": "a@x.co",
        "extra_recipients": ["b@x.co", "c@x.co"],
        "cc": ["d@x.co"],
        "draft_id": "r1",
    }
    assert update_draft_arguments(said, OURS, THREAD) == {**told, "thread_id": THREAD}
    of_its_own = OURS.model_copy(update={"draft_thread_id": "t9"})
    assert update_draft_arguments(said, of_its_own, THREAD) == {**told, "thread_id": "t9"}


def test_a_new_mail_gmail_saved_on_no_thread_cannot_be_followed() -> None:
    nowhere = {"id": "r2", "message": {"id": "d2"}}
    assert saved_draft({"data": nowhere}, answers="m1", is_new_mail=False).draft_id == "r2"
    with pytest.raises(
        ValueError, match=r"^Gmail saved a new mail without saying on which thread$"
    ):
        saved_draft(nowhere, answers="m1", is_new_mail=True)
