"""What the user is told of a task that can't go on until they put something right."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.tasks import AskGroup, TaskNeed
from app.models.conversation_log_models import ApprovalRequested
from app.models.hil_models import ApprovalDescription, ApprovalDetail, ApprovalLedgerDocument
from app.models.task_ask_models import AskAction, AskCost, AskDraft, AskFact, AskMail, KeptAsk
from app.models.task_models import TaskApp, TaskAsk, TaskDocument, TaskTriggerDocument
from app.models.wait_models import WaitDocument
from app.services.tasks import asks
from app.services.tasks.asks import shown_ask, shown_fix
from tests.factories import make_ask_replies

pytestmark = pytest.mark.unit

NOW = datetime(2027, 1, 4, 12, tzinfo=UTC)
WAIT = "6812f0b3c9a14e2b7d5a9c01"
TASK = TaskDocument.model_validate(
    {"id": "t", "user_id": "u", "title": "Camera", "assignee": "gaia"}
)


def _watch(label: str, **blind: object) -> TaskTriggerDocument:
    watch = {
        "sentence": "Tell me",
        "template": "state",
        "source": {"rung": "page", "label": label},
        "condition": {},
        "every_minutes": 60,
        **blind,
    }
    return TaskTriggerDocument.model_validate(
        {
            "id": label,
            "user_id": "u",
            "task_id": "t",
            "kind": "watch",
            "set_by": "user",
            "watch": watch,
        }
    )


def _blind(label: str, hours: int, why: str | None = None) -> TaskTriggerDocument:
    since = NOW - timedelta(hours=hours)
    return _watch(label, blind_reason="blocked", blind_since=since, blind_why=why)


_AT = TaskTriggerDocument.model_validate(
    {"id": "at", "user_id": "u", "task_id": "t", "kind": "at", "set_by": "user", "run_at": NOW}
)


@pytest.mark.parametrize(
    ("triggers", "because"),
    [
        (
            [_blind("Camera House", 5, "the shop turns GAIA away.")],
            "The shop turns GAIA away. GAIA keeps trying.",
        ),
        ([_blind("Camera House", 5)], None),
        (
            [_AT, _watch("Photo Hut"), _blind("Lens World", 2), _blind("Camera House", 5)],
            None,
        ),
    ],
    ids=["with why", "why unknown", "the longest of several"],
)
def test_a_watch_out_of_sight_says_what_and_why(
    triggers: list[TaskTriggerDocument], because: str | None
) -> None:
    ask = shown_fix(TASK, TaskNeed.BLIND, [], triggers)
    assert (ask.group, ask.happened, ask.because, ask.prompt) == (
        AskGroup.FIX,
        "GAIA can't see Camera House right now.",
        because,
        "Where should I look?",
    )


def test_an_app_that_signed_gaia_out_is_named_and_can_be_signed_in_to() -> None:
    apps = [
        TaskApp(integration_id="gmail", name="Gmail", is_connected=True, is_expired=False),
        TaskApp(integration_id="notion", name="Notion", is_connected=False, is_expired=False),
        TaskApp(integration_id="slack", name="Slack", is_connected=False, is_expired=True),
    ]
    ask = shown_fix(TASK, TaskNeed.RECONNECT, apps, [])
    assert (ask.happened, ask.prompt, ask.connects) == (
        "GAIA was signed out of Slack.",
        "Sign in to Slack again?",
        "slack",
    )


def test_an_app_never_connected_is_asked_for_by_the_task_that_needs_it() -> None:
    """Regression: the list said "This needs Gmail" and nothing on the page said what "this" was."""
    gmail = TaskApp(integration_id="gmail", name="Gmail", is_connected=False, is_expired=False)
    ask = shown_fix(TASK, TaskNeed.CONNECT, [gmail], [])
    assert ask.happened == f"“{TASK.title}” needs Gmail, which isn't connected."


def _wait(**fields: object) -> WaitDocument:
    said = {
        "id": WAIT,
        "user_id": "u",
        "condition": "question_answered",
        "subject_id": "c1",
        "subject_name": "Dana can only do Thursday. Is Thursday fine?",
        "waiter": "task",
        "waiter_id": "t",
        "created_at": NOW,
        "choices": ["Yes", "No"],
    }
    return WaitDocument.model_validate({**said, **fields})


IN_SHORT = KeptAsk(
    user_id="u",
    task_id="t",
    happened="Dana can only do Thursday.",
    question="Is Thursday fine?",
    because="You are free then.",
    mail=AskMail(from_name="Dana", said="only Thursday", body="I can do only Thursday."),
    facts=[AskFact(text="Thursday", said="only Thursday", said_by="Dana")],
)


def test_a_question_a_sign_in_answers_is_asked_as_that_sign_in() -> None:
    assert asks._of_question(_wait(connects_integration="gmail"), IN_SHORT, NOW) == TaskAsk(
        task_id="t",
        kind=TaskNeed.CONNECT,
        id=WAIT,
        happened="This needs Gmail, which isn't connected.",
        prompt="Connect Gmail?",
        asked_at=NOW,
        connects="gmail",
    )


def test_a_question_is_shown_in_the_short_words_kept_for_it() -> None:
    assert asks._of_question(_wait(), IN_SHORT, NOW) == TaskAsk(
        task_id="t",
        kind=TaskNeed.QUESTION,
        id=WAIT,
        prompt="Is Thursday fine?",
        choices=["Yes", "No"],
        asked_at=NOW,
        happened="Dana can only do Thursday.",
        because="You are free then.",
        mail=IN_SHORT.mail,
        app="gmail",
        facts=IN_SHORT.facts,
    )


@pytest.mark.parametrize(
    "kept", [None, IN_SHORT.model_copy(update={"question": "Is Friday fine?"})]
)
def test_words_kept_for_another_question_are_not_used(kept: KeptAsk | None) -> None:
    whole = asks._of_question(_wait(), kept, NOW)
    assert (whole.prompt, whole.happened, whole.mail, whole.facts) == (
        "Dana can only do Thursday. Is Thursday fine?",
        None,
        None,
        [],
    )


async def test_calls_stopped_in_two_chats_each_keep_their_own_details() -> None:
    def _stopped(id_: str, chat: str) -> ApprovalLedgerDocument:
        return ApprovalLedgerDocument(
            approval_id=id_,
            conversation_id=chat,
            user_id="u",
            fingerprint=id_,
            tool_name="GMAIL_SEND_DRAFT",
            summary=f"Do {id_}",
            created_at=NOW,
        )

    def _requested(id_: str) -> ApprovalRequested:
        said = ApprovalDescription(
            action="Do", headline="Do", details=[ApprovalDetail(label="To", value=id_)]
        )
        return ApprovalRequested(
            id=f"approval:{id_}", task_id="t", approval_id=id_, description=said
        )

    logged = AsyncMock(side_effect=lambda _chat, _user, ids: {id_: _requested(id_) for id_ in ids})
    with patch.object(asks, "logged_requests", logged):
        ask = await asks._of_approvals("t", [_stopped("a1", "c1"), _stopped("a2", "c2")])
    assert ask.actions == [
        AskAction(
            id=id_,
            headline=f"Do {id_}",
            app="gmail",
            details=[ApprovalDetail(label="To", value=id_)],
        )
        for id_ in ("a1", "a2")
    ]
    assert [call.args for call in logged.await_args_list] == [
        ("c1", "u", ["a1"]),
        ("c2", "u", ["a2"]),
    ]


@pytest.mark.parametrize("actions", [[], ["a1"], ["a1", "a2"]])
def test_why_it_is_asked_is_said_however_many_actions_there_are(actions: list[str]) -> None:
    ask = TaskAsk(
        task_id="t",
        kind=TaskNeed.APPROVAL,
        id="a1",
        prompt="Check them?",
        because="It is late.",
        asked_at=NOW,
        actions=[AskAction(id=id_, headline="Do it") for id_ in actions],
    )
    assert shown_ask(TASK, ask, UTC, NOW).because == "It is late."


def test_a_mail_says_when_the_user_hears_of_it_again() -> None:
    mail = AskDraft(to_name="Dana W", call_name="Dana", to=["d@x.co"], subject="Hi", body="Yes")
    ask = TaskAsk(
        task_id="t", kind=TaskNeed.DRAFT, id="t", prompt="Say yes?", asked_at=NOW, draft=mail
    )
    # A Monday noon and three working days.
    assert shown_ask(TASK, ask, UTC, NOW).after == (
        "If Dana hasn't answered by Thursday, I'll remind you."
    )
    to_many = ask.model_copy(
        update={"draft": mail.model_copy(update={"replies": make_ask_replies(2)})}
    )
    assert shown_ask(TASK, to_many, UTC, NOW).after is None


@pytest.mark.parametrize(
    ("body", "past"),
    [
        ("Something for Nina's party.\nNot more than $20.", "$3.40"),
        # Nobody said that limit, so nothing is past it.
        ("Something for Nina's party.", None),
        (None, None),
    ],
)
def test_a_price_is_past_a_limit_only_when_the_user_set_one(
    body: str | None, past: str | None
) -> None:
    cost = AskCost(total="$23.40", limit="$20")
    ask = TaskAsk(
        task_id="t",
        kind=TaskNeed.APPROVAL,
        id="a",
        prompt="Buy it?",
        asked_at=NOW,
        actions=[AskAction(id="a", headline="Buy it", cost=cost)],
    )
    shown = shown_ask(TASK.model_copy(update={"body": body}), ask, UTC, NOW)
    [action] = shown.actions
    assert action.cost is not None and action.cost.over == past
