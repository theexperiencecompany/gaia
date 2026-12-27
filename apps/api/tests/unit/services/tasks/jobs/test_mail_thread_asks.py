"""What a look at a thread leaves for the user: kept while it waits for them, dropped once nothing does."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from app.models.mail_thread_models import MailDecision, MailThread, SavedDraft
from app.models.task_ask_models import AskDraft, KeptAsk
from app.services.tasks.jobs.mail_thread import acting
from app.services.tasks.jobs.mail_thread.drafts import DraftResult
from app.services.tasks.jobs.mail_thread.facts import MailFacts
from app.services.tasks.jobs.mail_thread.standing import DraftStanding
from tests.helpers import last_await
from tests.unit.services.tasks.jobs.test_mail_thread_rules import _decision, _facts, _look, _view

pytestmark = pytest.mark.unit

TASK = _look().task
DANA = _view("m1", "Dana Whitlock <dana@northwind.io>", body="Can you do $500?")
OLD = AskDraft(to_name="Dana", call_name="Dana", to=["dana@northwind.io"], subject="Hi", body="Old")
NEW = OLD.model_copy(update={"body": "We can do $500."})
SAVED = SavedDraft(draft_id="r1", draft_message_id="d1", draft_for="m1")
SOON = datetime(2027, 1, 7, tzinfo=UTC)
LATER = datetime(2027, 1, 9, tzinfo=UTC)
ASKED = "Is Thursday fine?"
SILENT = {"happened": "", "send_question": "", "question": ""}


def _before(**fields: object) -> KeptAsk:
    said = {"user_id": "u1", "task_id": TASK.id, "happened": "Before.", "question": "Then?"}
    return KeptAsk.model_validate({**said, **fields})


async def _kept(
    decision: MailDecision,
    draft: DraftResult,
    *,
    before: KeptAsk | None = None,
    asked: str = "",
    facts: MailFacts | None = None,
    put_off: AsyncMock | None = None,
) -> tuple[KeptAsk | None, bool]:
    """Keep what a look leaves; return what was kept, and whether what was there was dropped first."""
    look = acting._Look(facts or _facts(DANA), decision, draft, is_brief_near=False)
    with (
        patch.object(acting, "task_ask_repository") as asks,
        patch.object(acting, "put_off_ask_repository", put_off or AsyncMock()),
    ):
        asks.get = AsyncMock(return_value=before)
        asks.delete, asks.keep = AsyncMock(), AsyncMock()
        await acting._keep_ask(TASK, look, asked)
    asks.get.assert_awaited_once_with(TASK.id, user_id="u1")
    if was_dropped := asks.delete.await_count == 1:
        asks.delete.assert_awaited_once_with(TASK.id, user_id="u1")
    return last_await(asks.keep).args[0] if asks.keep.await_count else None, was_dropped


WRITES = _decision(
    draft="write",
    draft_text=NEW.body,
    happened="Dana asks for $500.",
    send_question="Say yes?",
    because="It is what you agreed.",
    their_words="Can you do $500?",
    commits=True,
    facts=[{"text": "$500", "said": "Can you do $500?"}],
)
WRITTEN = DraftResult(SAVED, written=NEW)
ASKS = _decision(
    draft="keep", reply_needs="their_answer", question=ASKED, happened="Dana.", send_question=""
)


async def test_a_mail_just_written_waits_with_its_words() -> None:
    kept, was_dropped = await _kept(WRITES, WRITTEN)
    assert kept is not None and not was_dropped
    assert (kept.happened, kept.question, kept.because) == (
        "Dana asks for $500.",
        "Say yes?",
        "It is what you agreed.",
    )
    assert (kept.draft, kept.commits, kept.problem) == (NEW, True, None)
    assert kept.mail is not None and kept.mail.said == "Can you do $500?"
    assert [fact.text for fact in kept.facts] == ["$500"]


async def test_a_mail_that_still_fits_keeps_the_words_it_was_shown_in() -> None:
    facts = _facts(
        DANA, standing=DraftStanding.OURS, kept=MailThread(last_message_id="m1", draft=SAVED)
    )
    fits = _decision(draft="keep", happened="Dana asks.", send_question="Say yes?")
    kept, was_dropped = await _kept(
        fits, DraftResult(SAVED), before=_before(draft=OLD), facts=facts
    )
    assert kept is not None and (kept.draft, was_dropped) == (OLD, False)


@pytest.mark.parametrize(
    ("before", "was_dropped"),
    [(None, False), (_before(), False), (_before(draft=OLD), True)],
    ids=["nothing before", "a question before", "a mail before"],
)
async def test_a_question_takes_a_mails_place(before: KeptAsk | None, was_dropped: bool) -> None:
    kept, dropped = await _kept(ASKS, DraftResult(None), before=before, asked=ASKED)
    assert kept is not None and (kept.question, kept.draft, kept.commits) == (ASKED, None, False)
    assert dropped is was_dropped


@pytest.mark.parametrize("state", ["done", "waiting_for_reply"])
async def test_nothing_is_kept_once_nobody_waits(state: str) -> None:
    over = _decision(state=state, draft="keep", **{**SILENT, "happened": "Dana.", "question": "?"})
    still_open = replace(_facts(DANA), open_question=ASKED)
    assert await _kept(over, DraftResult(None), before=_before(), facts=still_open) == (None, True)


async def test_an_open_question_not_put_again_keeps_the_words_it_had() -> None:
    quiet = _decision(draft="keep", reply_needs="their_answer", **SILENT)
    still_open = replace(_facts(DANA), open_question=ASKED)
    assert await _kept(quiet, DraftResult(None), before=_before(), facts=still_open) == (
        None,
        False,
    )
    half = quiet.model_copy(update={"happened": "Dana."})
    assert await _kept(half, DraftResult(None), before=_before(), facts=still_open) == (None, False)
    again = half.model_copy(update={"question": ASKED})
    kept, was_dropped = await _kept(again, DraftResult(None), before=_before(), facts=still_open)
    assert kept is not None and (kept.question, was_dropped) == (ASKED, False)


async def test_with_no_question_open_a_look_that_asks_nothing_leaves_nothing() -> None:
    quiet = _decision(draft="keep", **{**SILENT, "happened": "Dana.", "question": "?"})
    assert await _kept(quiet, DraftResult(None), before=_before()) == (None, True)


@pytest.mark.parametrize("is_news", [True, False])
async def test_what_was_put_off_comes_back_with_news_alone(is_news: bool) -> None:
    put_off = AsyncMock()
    facts = replace(_facts(DANA), is_news=is_news)
    await _kept(WRITES, WRITTEN, before=_before(draft=OLD), facts=facts, put_off=put_off)
    said = [((TASK.id,), {"user_id": "u1"})] if is_news else []
    assert [(call.args, call.kwargs) for call in put_off.delete.await_args_list] == said


async def test_a_yes_to_the_draft_a_look_replaced_asks_to_read_it_again() -> None:
    held = _before(draft=OLD, send_at=SOON)
    kept, was_dropped = await _kept(WRITES, WRITTEN, before=held)
    assert kept is not None and was_dropped
    assert (kept.draft, kept.problem, kept.send_at) == (
        NEW,
        "GAIA rewrote this before it went out. Read it again first.",
        None,
    )
    asks_now, _ = await _kept(ASKS, DraftResult(None), before=held, asked=ASKED)
    assert asks_now is not None and asks_now.problem is None


@pytest.mark.parametrize("is_told_now", [True, False])
async def test_a_question_goes_out_with_the_message_or_waits(is_told_now: bool) -> None:
    picks = ASKS.model_copy(update={"choices": ["Yes", "No"]})
    look = acting._Look(_facts(DANA), picks, DraftResult(None), is_brief_near=False)
    with (
        patch.object(acting, "open_question_of", AsyncMock(return_value=None)),
        patch.object(acting, "ask", AsyncMock()) as ask,
    ):
        assert await acting._ask(TASK, look, datetime.now(UTC), is_told_now=is_told_now) == ASKED
    ask.assert_awaited_once_with(TASK, ASKED, is_told_now=is_told_now, choices=["Yes", "No"])


def test_only_another_message_in_gmail_is_a_changed_draft() -> None:
    kept = MailThread(last_message_id="m1", draft=SAVED)
    for facts, draft, changed in (
        (_facts(DANA, kept=kept), SAVED.model_copy(update={"draft_for": "m9"}), False),
        (_facts(DANA, kept=kept), SAVED.model_copy(update={"draft_message_id": "d9"}), True),
        (_facts(DANA, kept=kept), None, True),
        (_facts(DANA), SAVED, True),
        (_facts(DANA), None, False),
    ):
        look = acting._Look(facts, WRITES, DraftResult(draft), is_brief_near=False)
        assert look.changed_the_draft is changed
