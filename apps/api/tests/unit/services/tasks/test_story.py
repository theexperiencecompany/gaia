"""What led to an ask, told from what is stored: who began it, what GAIA did, what the user answered."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.constants.tasks import RunCause, TaskAssignee, TaskNeed, TaskOrigin
from app.models.hil_models import ApprovalLedgerDocument
from app.models.task_ask_models import AskDraft, AskMail
from app.models.task_models import TaskAsk, TaskDocument, TaskPast, TaskRunDocument
from app.services.tasks.story import STEPS_BEFORE, story_of
from shared.py.approvals import ApprovalOutcome
from tests.factories import make_ask_replies

pytestmark = pytest.mark.unit

USER, TASK = "6812f0b3c9a14e2b7d5a9b01", "6a86d47d4d42eebf6a5670b3"
NOW = datetime(2027, 1, 6, 10, 0, tzinfo=UTC)
HOUR, MINUTE = timedelta(hours=1), timedelta(minutes=1)


def _task(origin: TaskOrigin | None = TaskOrigin.CHAT, body: str | None = "Email the investors"):
    return TaskDocument(
        id=TASK,
        user_id=USER,
        assignee=TaskAssignee.GAIA,
        title="Seed round",
        body=body,
        origin=origin,
        created_at=NOW - 90 * HOUR,
    )


def _ask(mail: AskMail | None = None) -> TaskAsk:
    return TaskAsk(
        task_id=TASK, kind=TaskNeed.APPROVAL, id="a", prompt="Check them?", asked_at=NOW, mail=mail
    )


def _run(hours_ago: int, summary: str | None = "Done", status: str = "success") -> TaskRunDocument:
    at = NOW - hours_ago * HOUR
    return TaskRunDocument.model_validate(
        {
            "id": f"6a86d47d4d42eebf6a56{hours_ago:04d}",
            "user_id": USER,
            "task_id": TASK,
            "cause": RunCause.SCHEDULE,
            "status": status,
            "started_at": at - MINUTE,
            "completed_at": at,
            "summary": summary,
            "end_reason": {"failed": "agent_error", "stopped": "stopped_by_user"}.get(status),
        }
    )


def _answered(
    at: datetime, *, yes: bool = True, tool: str = "GMAIL_SEND_DRAFT", n: int = 0
) -> ApprovalLedgerDocument:
    return ApprovalLedgerDocument.model_validate(
        {
            "approval_id": f"ap_{at:%H%M%S}{n}{yes}",
            "conversation_id": "c",
            "user_id": USER,
            "fingerprint": "f",
            "tool_name": tool,
            "args": {},
            "summary": f"Email person {n}",
            "outcome": ApprovalOutcome.APPROVED if yes else ApprovalOutcome.DENIED,
            "decided_at": at,
            "created_at": at - HOUR,
        }
    )


def _told(task: TaskDocument, ask: TaskAsk, past: TaskPast) -> list[tuple[str, str]]:
    return [(step.by.value, step.did) for step in story_of(task, ask, past)]


def test_a_task_asked_for_in_a_chat_begins_with_the_users_own_words() -> None:
    (began,) = story_of(_task(), _ask(), TaskPast())
    assert (began.by.value, began.did, began.text) == ("you", "asked GAIA", "Email the investors")
    (untitled,) = story_of(_task(body=None), _ask(), TaskPast())
    assert untitled.text == "Seed round"
    assert story_of(_task(origin=None), _ask(), TaskPast()) == []


@pytest.mark.parametrize(
    ("app", "did"), [("gmail", "emailed you"), ("slack", "messaged you on Slack")]
)
def test_what_somebody_wrote_begins_it_whoever_made_the_task(app: str, did: str) -> None:
    mail = AskMail(app=app, from_name="Priya", said="Which one?", body="Hi. Which one?", at=NOW)
    (began,) = story_of(_task(), _ask(mail), TaskPast())
    assert (began.name, began.app, began.did) == ("Priya", app, did)
    assert (began.said, began.text) == ("Which one?", "Hi. Which one?")


@pytest.mark.parametrize(
    ("count", "did"),
    [(2, "and 1 other emailed you"), (36, "and 35 others emailed you"), (1, "emailed you")],
)
def test_one_mail_of_many_says_how_many_wrote(count: int, did: str) -> None:
    mail = AskMail(from_name="Ada", said="Is it broken?", body="Is it broken?", at=NOW)
    draft = AskDraft(
        to_name="",
        call_name="",
        to=[],
        subject="Export",
        body="Fixed",
        replies=make_ask_replies(count),
    )
    ask = _ask(mail).model_copy(update={"draft": draft})
    (began,) = story_of(_task(), ask, TaskPast())
    assert (began.name, began.did) == ("Ada", did)


def test_runs_and_answers_follow_in_the_order_they_happened() -> None:
    sent = [_answered(NOW - 40 * HOUR + n * timedelta(seconds=2), n=n) for n in range(20)]
    past = TaskPast(
        runs=[_run(5, "5 answered\n\n| | |\n|---|---|"), _run(60, "214 are a good fit")],
        decided=sent,
    )
    assert _told(_task(), _ask(), past) == [
        ("you", "asked GAIA"),
        ("gaia", "214 are a good fit"),
        ("you", "said yes to 20 emails"),
        ("gaia", "5 answered"),
    ]
    *_, last = story_of(_task(), _ask(), past)
    assert last.text == "5 answered\n\n| | |\n|---|---|"


def test_each_press_is_a_step_and_a_no_is_never_counted_as_a_yes() -> None:
    past = TaskPast(
        decided=[
            _answered(NOW - 9 * HOUR, n=1),
            _answered(NOW - 5 * HOUR, n=2),
            _answered(NOW - 5 * HOUR, n=3, tool="SLACK_SEND_MESSAGE"),
            _answered(NOW - 5 * HOUR, n=4, yes=False),
        ]
    )
    assert _told(_task(origin=None), _ask(), past) == [
        ("you", "said yes to Email person 1"),
        ("you", "said yes to 2 things"),
        ("you", "said no to Email person 4"),
    ]


def test_a_run_that_broke_says_so_and_the_one_that_asks_now_is_not_told_twice() -> None:
    past = TaskPast(runs=[_run(-1, "I ask you"), _run(3, None, "failed"), _run(4, None, "stopped")])
    assert _told(_task(origin=None), _ask(), past) == [
        ("gaia", "stopped by you"),
        ("gaia", "couldn't finish"),
    ]


def test_only_the_last_few_steps_are_told_after_the_beginning() -> None:
    past = TaskPast(runs=[_run(n, f"Run {n}") for n in range(1, 8)])
    told = _told(_task(), _ask(), past)
    assert told == [("you", "asked GAIA"), *(("gaia", f"Run {n}") for n in (3, 2, 1))]
    assert len(told) == STEPS_BEFORE + 1
