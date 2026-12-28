"""Asks from background runs reach the user as one message GAIA writes, or as lines in the brief."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from arq import Retry
from arq.connections import ArqRedis
from fakeredis.aioredis import FakeRedis
import pytest

from app.constants.briefing import BriefItemSource
from app.constants.browser import HandoffMode
from app.constants.chat import ConversationSource
from app.constants.notifications import (
    ASK_BATCH_MAX_TRIES,
    ASK_BATCH_RETRY_DELAY,
    LinkPurpose,
    NotificationChannel,
    NotificationKind,
    ProactiveMessageClass,
)
from app.constants.timeline import Why
from app.constants.waits import AskAnnouncement, WaitCondition, WaiterKind
from app.constants.workflows import WorkflowDelivery
from app.models.notification.details_models import (
    AsksNotification,
    BrowserStepNotification,
    QuestionNotification,
)
from app.models.notification.notification_models import notification_id
from app.models.tell_models import (
    AccountSignedOut,
    AskedWhere,
    BrowserAsk,
    QuestionAsk,
    Tell,
    TellLink,
)
from app.models.timeline_models import done, nothing
from app.models.wait_models import WaitDocument
from app.services.delivery.chat_channel import ChatChannel, InApp, Phone, ProactiveTarget
from app.services.hil.notify import PendingHandoffAsk, clear_ask_batch_mark, schedule_ask_batch
from app.utils.artifact_utils import FILE_LINKS
from app.workers.task_envelope import ArqJobContext
from app.workers.tasks.ask_batch_tasks import deliver_ask_batch
from tests.factories import stable_object_id
from tests.helpers import last_await

USER = "6812f0b3c9a14e2b7d5a91cc"
MODULE = "app.workers.tasks.ask_batch_tasks"
CTX: ArqJobContext = {"job_id": "batch-1"}
LAST_TRY: ArqJobContext = {"job_id": "batch-1", "job_try": ASK_BATCH_MAX_TRIES}
CHAT = ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="tg-1")
BROWSER_LINK = TellLink(purpose=LinkPurpose.LIVE_BROWSER, url="https://live.test/u")
CHAT_LINK = TellLink(purpose=LinkPurpose.OPEN_CHAT, url="https://gaia.test/c/chat-1")


def wid(n: int) -> str:
    return stable_object_id(f"wait-{n}")


def sid(n: int) -> str:
    return stable_object_id(f"signed-out-{n}")


def _ask(n: int, *, waiter: WaiterKind = WaiterKind.TODO) -> WaitDocument:
    return WaitDocument(
        id=wid(n),
        user_id=USER,
        condition=WaitCondition.QUESTION_ANSWERED,
        subject_id=f"chat-{n}",
        subject_name=f"Question {n}?",
        waiter=waiter,
        waiter_id=f"todo-{n}",
        created_at=datetime(2026, 12, 10, 8, 0, tzinfo=UTC),
        announcement=AskAnnouncement.PENDING,
    )


def _signed_out(n: int) -> WaitDocument:
    return _ask(n).model_copy(
        update={
            "id": sid(n),
            "condition": WaitCondition.INTEGRATION_CONNECTED,
            "subject_id": "posthog",
            "subject_name": "PostHog",
        }
    )


def _step(text: str = "Solve it", conversation: str = "c") -> PendingHandoffAsk:
    return PendingHandoffAsk(
        conversation_id=conversation,
        ask=BrowserAsk(step=text, mode=HandoffMode.TAKE_OVER, answered=AskedWhere.IN_GAIA),
        link=BROWSER_LINK,
    )


@dataclass
class World:
    """What the batch reads and what it did: the user's open asks, their todos' delivery, and what left."""

    asks: list[WaitDocument] = field(default_factory=list)
    handoffs: dict[str, PendingHandoffAsk] = field(default_factory=dict)
    delivery: dict[str, WorkflowDelivery] = field(default_factory=dict)
    told: AsyncMock = field(default_factory=AsyncMock)
    hold: AsyncMock = field(default_factory=AsyncMock)
    claimed: list[str] = field(default_factory=list)
    announced: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    finished_handoffs: set[str] = field(default_factory=set)
    #: The batch ids that took and released a browser-step lease.
    leases_taken: list[str] = field(default_factory=list)
    leases_finished: list[str] = field(default_factory=list)
    leases_released: list[str] = field(default_factory=list)
    #: The browser steps a batch took out of the queue, which their live records still describe.
    taken_handoffs: dict[str, PendingHandoffAsk] = field(default_factory=dict)
    released: list[str] = field(default_factory=list)
    batch_id: str = "batch-1"
    open_waits: list[WaitDocument] = field(default_factory=list)
    marks_cleared: int = 0
    expired: set[str] = field(default_factory=lambda: {"posthog", "notion"})
    address: AsyncMock = field(default_factory=AsyncMock)
    target: ProactiveTarget = CHAT
    carries: AsyncMock = field(default_factory=lambda: AsyncMock(return_value=True))


@pytest.fixture
def world(fake_redis: FakeRedis) -> Iterator[World]:
    state = World()

    async def claim_announcements(user_id: str, batch_id: str) -> list[WaitDocument]:
        assert (user_id, batch_id) == (USER, state.batch_id)
        taken = [
            ask
            for ask in state.asks
            if ask.id not in state.announced and ask.announcement is not AskAnnouncement.SENT
        ]
        state.claimed[:] = [ask.id for ask in taken]
        return taken

    async def mark_announced(
        wait_ids: list[str], batch_id: str, outcome: AskAnnouncement = AskAnnouncement.SENT
    ) -> None:
        assert batch_id == state.batch_id
        (state.skipped if outcome is AskAnnouncement.SKIPPED else state.announced).extend(wait_ids)

    async def release_announcements(user_id: str, batch_id: str) -> None:
        assert (user_id, batch_id) == (USER, state.batch_id)
        state.released.extend(state.claimed)
        state.claimed.clear()

    async def record_of(conversation_id: str) -> SimpleNamespace | None:
        for handoff_id, handoff in {**state.handoffs, **state.taken_handoffs}.items():
            if (
                handoff.conversation_id == conversation_id
                and handoff_id not in state.finished_handoffs
            ):
                return SimpleNamespace(handoff=SimpleNamespace(handoff_id=handoff_id))
        return None

    async def find_open(user_id: str, condition: WaitCondition) -> list[WaitDocument]:
        assert (user_id, condition) == (USER, WaitCondition.INTEGRATION_CONNECTED)
        return [*(ask for ask in state.asks if ask.condition is condition), *state.open_waits]

    async def is_expired(user_id: str, integration_id: str) -> bool:
        assert user_id == USER
        return integration_id in state.expired

    async def clear_mark(user_id: str) -> None:
        assert user_id == USER
        state.marks_cleared += 1

    async def get_todo(todo_id: str, *, user_id: str) -> SimpleNamespace:
        assert user_id == USER
        return SimpleNamespace(title=f"Todo {todo_id}", delivery=state.delivery[todo_id])

    async def get_workflow(workflow_id: str, user_id: str) -> SimpleNamespace:
        assert user_id == USER
        return SimpleNamespace(
            title=f"Workflow {workflow_id}", delivery=state.delivery[workflow_id]
        )

    async def todo_chat(user_id: str, owner_id: str) -> str:
        assert user_id == USER
        return f"run-chat-of-{owner_id}"

    async def take_handoffs(user_id: str, batch_id: str) -> dict[str, PendingHandoffAsk]:
        assert user_id == USER
        state.leases_taken.append(batch_id)
        if not state.taken_handoffs:
            state.taken_handoffs, state.handoffs = dict(state.handoffs), {}
        return dict(state.taken_handoffs)

    async def finish_handoffs(user_id: str, batch_id: str) -> None:
        assert user_id == USER
        state.leases_finished.append(batch_id)
        state.taken_handoffs = {}

    async def release_handoffs(user_id: str, batch_id: str) -> None:
        assert user_id == USER
        state.leases_released.append(batch_id)
        state.handoffs.update(state.taken_handoffs)
        state.taken_handoffs = {}

    async def reaches(user_id: str) -> ProactiveTarget:
        assert user_id == USER
        return state.target

    with (
        patch(f"{MODULE}.wait_repository.claim_announcements", new=claim_announcements),
        patch(f"{MODULE}.wait_repository.mark_announced", new=mark_announced),
        patch(f"{MODULE}.wait_repository.release_announcements", new=release_announcements),
        patch(f"{MODULE}.load_record", new=record_of),
        patch(f"{MODULE}.wait_repository.find_open", new=find_open),
        patch(f"{MODULE}.user_integration_repository.is_expired", new=is_expired),
        patch(f"{MODULE}.clear_ask_batch_mark", new=clear_mark),
        patch(f"{MODULE}.wait_repository.address", new=state.address),
        patch(f"{MODULE}.todo_repository.get", new=get_todo),
        patch(f"{MODULE}.conversation_repository.find_todo_conversation_id", new=todo_chat),
        patch(f"{MODULE}.conversation_repository.find_workflow_conversation_id", new=todo_chat),
        patch(f"{MODULE}.workflow_repository.get_for_user", new=get_workflow),
        patch(f"{MODULE}.take_handoff_asks", new=take_handoffs),
        patch(f"{MODULE}.finish_handoff_asks", new=finish_handoffs),
        patch(f"{MODULE}.release_handoff_asks", new=release_handoffs),
        patch(f"{MODULE}.brief_carries_today", new=state.carries),
        patch(f"{MODULE}.hold_for_brief", new=state.hold),
        patch(f"{MODULE}.resolve_proactive_target", new=reaches),
        patch(f"{MODULE}.tell_user", new=state.told),
    ):
        yield state


def _tell(world: World) -> Tell:
    world.told.assert_awaited_once()
    return last_await(world.told).args[0]


async def test_five_asks_inside_one_window_are_one_tell_with_every_question_in_order(
    world: World,
) -> None:
    world.asks = [_ask(n) for n in range(1, 6)]
    world.delivery = {f"todo-{n}": WorkflowDelivery.NOW for n in range(1, 6)}

    await deliver_ask_batch(CTX, USER)

    tell = _tell(world)
    assert [f.question for f in tell.facts if isinstance(f, QuestionAsk)] == [
        f"Question {n}?" for n in range(1, 6)
    ]
    assert {f.answered for f in tell.facts if isinstance(f, QuestionAsk)} == {AskedWhere.REPLY_HERE}
    assert tell.links == ()
    assert sorted(world.announced) == sorted(wid(n) for n in range(1, 6))


async def test_a_tell_is_sent_to_the_inbox_and_the_chat_app(
    world: World,
) -> None:
    world.asks = [_ask(1), _ask(2)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW, "todo-2": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    tell = _tell(world)
    assert tell.user_id == USER
    assert tell.conversation_id == "chat-1"
    assert [c.channel_type for c in tell.channels] == [
        NotificationChannel.INAPP,
        NotificationChannel.TELEGRAM,
    ]
    assert tell.message_class is ProactiveMessageClass.ROUTINE
    assert [call.args for call in world.address.await_args_list] == [
        (wid(1),),
        (wid(2),),
    ]
    assert {call.kwargs["reply_to"] for call in world.address.await_args_list} == {
        f"telegram:{USER}"
    }


async def test_a_question_is_addressed_to_the_chat_before_its_message_goes(world: World) -> None:
    """A reply sent the moment the message lands must already find the question addressed to that chat."""
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    order: list[str] = []
    world.address.side_effect = lambda *args, **kwargs: order.append("address")
    world.told.side_effect = lambda *args, **kwargs: order.append("told")

    await deliver_ask_batch(CTX, USER)

    assert order == ["address", "told"]


async def test_with_no_chat_app_the_questions_are_answered_in_gaia_and_nothing_is_addressed(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.target = InApp()

    await deliver_ask_batch(CTX, USER)

    tell = _tell(world)
    assert tell.facts == (QuestionAsk(question="Question 1?", answered=AskedWhere.IN_GAIA),)
    # Answered in GAIA, so the chat it was asked in rides as the button to answer it.
    assert tell.links == (
        TellLink(
            purpose=LinkPurpose.OPEN_CHAT,
            url=FILE_LINKS.conversation_page(world.asks[0].subject_id),
        ),
    )
    assert [c.channel_type for c in tell.channels] == [NotificationChannel.INAPP]
    world.address.assert_not_awaited()


async def test_a_question_told_on_the_phone_opens_the_chat_that_asked_and_is_answered_there(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.target = Phone()

    await deliver_ask_batch(CTX, USER)

    tell = _tell(world)
    assert [c.channel_type for c in tell.channels] == [
        NotificationChannel.INAPP,
        NotificationChannel.MOBILE,
    ]
    assert tell.facts == (QuestionAsk(question="Question 1?", answered=AskedWhere.IN_GAIA),)
    assert tell.details == QuestionNotification(
        kind=NotificationKind.QUESTION, conversation_id=world.asks[0].subject_id
    )
    # Only a chat app's reply is matched to a question by address.
    world.address.assert_not_awaited()


async def test_several_questions_are_told_as_asks_not_as_one_question(world: World) -> None:
    world.asks = [_ask(1), _ask(2)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW, "todo-2": WorkflowDelivery.NOW}

    assert await deliver_ask_batch(CTX, USER) == done(told=2, held_for_brief=0)

    assert _tell(world).details == AsksNotification(kind=NotificationKind.ASKS)


async def test_an_ask_of_a_brief_delivery_todo_is_held_for_the_brief_and_tells_nothing(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF}

    result = await deliver_ask_batch(CTX, USER)

    world.told.assert_not_awaited()
    assert last_await(world.hold).args[0] == USER
    source = last_await(world.hold).args[1]
    assert (source.kind, source.id, source.title, source.conversation_id) == (
        BriefItemSource.ASK,
        "todo-1",
        "Todo todo-1",
        "chat-1",
    )
    assert source.ask_wait_id == wid(1)
    assert source.asked_by is WaiterKind.TODO
    assert last_await(world.hold).args[2] == ["Question 1?"]
    assert world.announced == [wid(1)]
    assert result == done(told=0, held_for_brief=1)


async def test_an_ask_of_a_brief_delivery_workflow_is_held_under_the_workflows_name(
    world: World,
) -> None:
    world.asks = [_ask(1, waiter=WaiterKind.WORKFLOW)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF}

    await deliver_ask_batch(CTX, USER)

    assert last_await(world.hold).args[1].title == "Workflow todo-1"
    assert last_await(world.hold).args[1].asked_by is WaiterKind.WORKFLOW


async def test_a_brief_ask_is_told_now_when_no_brief_runs_today_to_carry_it(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF}
    world.carries.return_value = False

    await deliver_ask_batch(CTX, USER)

    world.hold.assert_not_awaited()
    assert [f.question for f in _tell(world).facts if isinstance(f, QuestionAsk)] == ["Question 1?"]


async def test_the_brief_is_asked_about_only_when_an_ask_reports_there(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    world.carries.assert_not_awaited()


async def test_a_batch_with_a_brief_ask_and_a_now_ask_holds_one_and_tells_the_other(
    world: World,
) -> None:
    world.asks = [_ask(1), _ask(2)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF, "todo-2": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    assert [f.question for f in _tell(world).facts if isinstance(f, QuestionAsk)] == ["Question 2?"]
    world.carries.assert_awaited_once_with(USER)


async def test_a_chat_waiters_question_is_told_now_whatever_the_brief_does(
    world: World,
) -> None:
    world.asks = [_ask(1, waiter=WaiterKind.CHAT)]

    await deliver_ask_batch(CTX, USER)

    assert len(_tell(world).facts) == 1
    world.hold.assert_not_awaited()
    world.carries.assert_not_awaited()


async def test_a_browser_step_comes_with_its_link_and_is_sent_past_quiet_hours(
    world: World,
) -> None:
    world.handoffs = {"h1": _step()}

    await deliver_ask_batch(CTX, USER)

    tell = _tell(world)
    assert [f.kind for f in tell.facts] == ["browser"]
    assert tell.links == (BROWSER_LINK,)
    assert tell.message_class is ProactiveMessageClass.EXPIRING


async def test_an_unrelated_question_does_not_ride_a_browser_steps_quiet_hours_exemption(
    world: World,
) -> None:
    world.handoffs = {"h1": _step()}
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    steps, questions = (call.args[0] for call in world.told.await_args_list)
    assert [(f.kind, steps.message_class) for f in steps.facts] == [
        ("browser", ProactiveMessageClass.EXPIRING)
    ]
    assert [(f.kind, questions.message_class) for f in questions.facts] == [
        ("question", ProactiveMessageClass.ROUTINE)
    ]


async def test_a_sign_in_and_the_question_about_it_are_one_item(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.handoffs = {"h1": _step("Sign in to Notion in the browser", "chat-1")}

    await deliver_ask_batch(CTX, USER)

    tell = _tell(world)
    assert [f.kind for f in tell.facts] == ["browser"]
    assert tell.details == BrowserStepNotification(
        kind=NotificationKind.BROWSER_STEP, conversation_id="chat-1"
    )
    assert world.announced == [wid(1)]
    assert world.handoffs == {}


async def test_a_browser_step_answered_in_words_opens_its_chat(world: World) -> None:
    """It has no live browser, so a tap must not open one on the chat's own page."""
    world.handoffs = {"h1": _step(conversation="chat-1").model_copy(update={"link": CHAT_LINK})}

    await deliver_ask_batch(CTX, USER)

    tell = _tell(world)
    assert tell.details == QuestionNotification(
        kind=NotificationKind.QUESTION, conversation_id="chat-1"
    )
    assert tell.message_class is ProactiveMessageClass.EXPIRING


async def test_a_live_browser_is_the_first_link_whatever_was_asked_first(world: World) -> None:
    world.handoffs = {
        "h1": _step(conversation="chat-1").model_copy(update={"link": CHAT_LINK}),
        "h2": _step(conversation="chat-2"),
    }

    await deliver_ask_batch(CTX, USER)

    tell = _tell(world)
    assert tell.links == (BROWSER_LINK, CHAT_LINK)
    assert isinstance(tell.details, BrowserStepNotification)


async def test_a_browser_step_with_no_question_is_still_told(world: World) -> None:
    world.handoffs = {"h1": _step("Solve the captcha", "chat-9")}
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    told = [fact.kind for call in world.told.await_args_list for fact in call.args[0].facts]
    assert sorted(told) == ["browser", "question"]


async def test_a_browser_step_is_never_held_for_the_brief_even_with_its_question(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF}
    world.handoffs = {"h1": _step("Sign in", "chat-1")}

    await deliver_ask_batch(CTX, USER)

    world.hold.assert_not_awaited()
    assert _tell(world).message_class is ProactiveMessageClass.EXPIRING


async def test_a_browser_step_that_ended_before_the_batch_is_not_told(world: World) -> None:
    world.handoffs = {"h1": _step()}
    world.finished_handoffs = {"h1"}

    await deliver_ask_batch(CTX, USER)

    world.told.assert_not_awaited()
    assert world.handoffs == {}


async def test_a_retried_batch_tells_the_browser_steps_it_held_and_leaves_newer_ones_to_their_own_batch(
    world: World,
) -> None:
    """A retry that took a step queued meanwhile built a second Tell, so the first step was told twice."""
    world.handoffs = {"h1": _step("Solve the captcha", "chat-9")}
    world.told.side_effect = ConnectionError("queue down")

    with pytest.raises(Retry):
        await deliver_ask_batch(CTX, USER)
    world.handoffs["h2"] = _step("Enter the code", "chat-8")
    world.told.side_effect = None
    await deliver_ask_batch({**CTX, "job_try": 2}, USER)

    told = last_await(world.told).args[0]
    assert [f.step for f in told.facts if isinstance(f, BrowserAsk)] == ["Solve the captcha"]
    assert list(world.handoffs) == ["h2"]
    assert (world.leases_taken, world.leases_finished) == (["batch-1", "batch-1"], ["batch-1"])


async def test_three_runs_hitting_the_same_signed_out_integration_are_one_sign_in_fact(
    world: World,
) -> None:
    world.asks = [_signed_out(n) for n in (1, 2, 3)]
    world.delivery = {f"todo-{n}": WorkflowDelivery.NOW for n in (1, 2, 3)}

    await deliver_ask_batch(CTX, USER)

    tell = _tell(world)
    assert tell.facts == (AccountSignedOut(integration="PostHog"),)
    assert tell.links == (
        TellLink(
            purpose=LinkPurpose.RECONNECT, url="/integrations?connect=posthog", name="PostHog"
        ),
    )
    assert sorted(world.announced) == sorted(sid(n) for n in (1, 2, 3))


async def test_two_signed_out_integrations_are_two_facts(world: World) -> None:
    other = _signed_out(2).model_copy(update={"subject_id": "notion", "subject_name": "Notion"})
    world.asks = [_signed_out(1), other]

    await deliver_ask_batch(CTX, USER)

    assert [f.integration for f in _tell(world).facts if isinstance(f, AccountSignedOut)] == [
        "PostHog",
        "Notion",
    ]


async def test_a_signed_out_integration_already_told_and_still_open_is_not_told_again(
    world: World,
) -> None:
    told = _signed_out(1).model_copy(update={"announcement": AskAnnouncement.SENT})
    world.asks = [told, _signed_out(2)]

    await deliver_ask_batch(CTX, USER)

    world.told.assert_not_awaited()


async def test_runs_hitting_an_integration_that_does_not_read_signed_out_tell_nothing(
    world: World,
) -> None:
    world.asks = [_signed_out(1), _signed_out(2)]
    world.expired = set()

    await deliver_ask_batch(CTX, USER)

    world.told.assert_not_awaited()
    assert (world.announced, world.skipped) == ([], [sid(1), sid(2)])


async def test_a_question_about_a_runs_own_sign_in_is_not_a_second_item(world: World) -> None:
    paired = _ask(1).model_copy(update={"connects_integration": "posthog"})
    world.asks = [paired, _signed_out(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    assert [f.kind for f in _tell(world).facts] == ["account_signed_out"]
    assert sorted(world.announced) == sorted([wid(1), sid(1)])


async def test_an_unrelated_question_of_the_same_run_is_still_told_beside_its_sign_in(
    world: World,
) -> None:
    """The run asked "Which city?" with no connection to wait on: the sign-in does not answer it."""
    world.asks = [_ask(1), _signed_out(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    assert sorted(f.kind for f in _tell(world).facts) == ["account_signed_out", "question"]


async def test_a_question_about_connecting_stays_when_the_integration_does_not_read_signed_out(
    world: World,
) -> None:
    unqueued = _signed_out(1).model_copy(update={"announcement": None})
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.open_waits = [unqueued]

    await deliver_ask_batch(CTX, USER)

    assert [f.kind for f in _tell(world).facts] == ["question"]


async def test_a_connection_wait_not_yet_queued_is_not_a_sign_in_already_told(world: World) -> None:
    """Only a connection wait already told (SENT) stands for a told sign-in; an unqueued one does not."""
    paired = _ask(1).model_copy(update={"connects_integration": "posthog"})
    world.asks = [paired]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.open_waits = [_signed_out(1).model_copy(update={"announcement": None})]
    world.expired = {"posthog"}

    await deliver_ask_batch(CTX, USER)

    assert [f.kind for f in _tell(world).facts] == ["question"]


async def test_nothing_waiting_tells_nothing(world: World) -> None:
    assert await deliver_ask_batch(CTX, USER) == nothing(Why.NOTHING_NEW)

    world.told.assert_not_awaited()


async def test_the_batch_says_no_job_is_waiting_before_it_takes_anything(world: World) -> None:
    await deliver_ask_batch(CTX, USER)

    assert world.marks_cleared == 1


async def test_an_ask_queued_while_the_batch_hands_over_is_left_for_the_next_batch(
    world: World, fake_redis: FakeRedis, arq_queue: ArqRedis
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW, "todo-2": WorkflowDelivery.NOW}
    late = _ask(2)
    await schedule_ask_batch(USER)

    async def a_late_ask_arrives(_tell: Tell) -> None:
        world.asks.append(late)
        await schedule_ask_batch(USER)

    world.told.side_effect = a_late_ask_arrives
    with patch(f"{MODULE}.clear_ask_batch_mark", new=clear_ask_batch_mark):
        await deliver_ask_batch(CTX, USER)

    assert world.announced == [wid(1)]
    assert len(await arq_queue.queued_jobs()) == 2

    world.told.side_effect = None
    world.batch_id = "batch-2"
    await deliver_ask_batch({"job_id": "batch-2"}, USER)
    assert [f.question for f in last_await(world.told).args[0].facts] == ["Question 2?"]
    assert world.announced == [wid(1), wid(2)]


async def test_a_batch_that_fails_to_hand_over_keeps_what_it_took_and_retries(
    world: World,
) -> None:
    world.asks = [_ask(1), _ask(2)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW, "todo-2": WorkflowDelivery.NOW}
    world.told.side_effect = RuntimeError("queue down")

    with pytest.raises(Retry) as retried:
        await deliver_ask_batch(CTX, USER)

    assert world.released == []
    assert world.announced == []
    assert retried.value.defer_score == ASK_BATCH_RETRY_DELAY.total_seconds() * 1000


async def test_each_retry_of_a_failing_batch_waits_twice_as_long(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.told.side_effect = RuntimeError("queue down")
    second_try: ArqJobContext = {"job_id": "batch-1", "job_try": 2}

    with pytest.raises(Retry) as retried:
        await deliver_ask_batch(second_try, USER)

    assert retried.value.defer_score == ASK_BATCH_RETRY_DELAY.total_seconds() * 2000


async def test_the_last_try_of_a_failing_batch_gives_its_asks_back_and_lets_the_failure_surface(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.told.side_effect = RuntimeError("queue down")

    with pytest.raises(RuntimeError, match="queue down"):
        await deliver_ask_batch(LAST_TRY, USER)

    assert world.released == [wid(1)]


async def test_the_last_try_of_a_batch_that_failed_before_handover_queues_its_browser_steps_again(
    world: World,
) -> None:
    world.handoffs = {"h1": _step()}
    world.told.side_effect = RuntimeError("queue down")

    with pytest.raises(RuntimeError, match="queue down"):
        await deliver_ask_batch(LAST_TRY, USER)

    assert world.leases_released == ["batch-1"]
    assert set(world.handoffs) == {"h1"}


async def test_a_batch_that_handed_over_keeps_its_browser_steps_leased_when_recording_fails(
    world: World,
) -> None:
    world.handoffs = {"h1": _step()}
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    with patch(
        f"{MODULE}.wait_repository.mark_announced", AsyncMock(side_effect=RuntimeError("db"))
    ):
        with pytest.raises(RuntimeError):
            await deliver_ask_batch(LAST_TRY, USER)

    assert world.leases_released == []


async def test_a_retry_hands_over_the_same_tell_so_it_is_told_once(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.told.side_effect = RuntimeError("queue down")
    with pytest.raises(Retry):
        await deliver_ask_batch(CTX, USER)
    first = last_await(world.told).args[0]

    world.told.side_effect = None
    await deliver_ask_batch({**CTX, "job_try": 2}, USER)

    assert last_await(world.told).args[0].id == first.id
    assert world.announced == [wid(1)]


async def test_the_same_asks_in_a_later_batch_are_the_same_tell(world: World) -> None:
    world.asks = [_ask(1), _ask(2)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW, "todo-2": WorkflowDelivery.NOW}
    await deliver_ask_batch(CTX, USER)

    world.announced.clear()
    world.batch_id = "batch-2"
    await deliver_ask_batch({"job_id": "batch-2"}, USER)
    first, again = (call.args[0].id for call in world.told.await_args_list)

    world.announced.clear()
    world.asks = [_ask(1), _ask(3)]
    world.delivery["todo-3"] = WorkflowDelivery.NOW
    await deliver_ask_batch({"job_id": "batch-2"}, USER)

    assert first == again
    assert last_await(world.told).args[0].id != first


async def test_a_batch_that_handed_over_but_could_not_record_it_keeps_its_asks(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    with (
        patch(
            f"{MODULE}.wait_repository.mark_announced",
            new=AsyncMock(side_effect=ConnectionError("db down")),
        ),
        pytest.raises(RuntimeError, match="db down"),
    ):
        await deliver_ask_batch({**CTX, "job_try": ASK_BATCH_MAX_TRIES}, USER)

    world.told.assert_awaited_once()
    assert world.released == []


async def test_a_reply_ask_with_its_question_is_answered_by_a_reply_in_the_chat_app(
    world: World,
) -> None:
    reply_step = PendingHandoffAsk(
        conversation_id="chat-1",
        ask=BrowserAsk(step="Which size?", mode=HandoffMode.REPLY, answered=AskedWhere.IN_GAIA),
        link=None,
    )
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.handoffs = {"h1": reply_step}

    await deliver_ask_batch(CTX, USER)

    tell = _tell(world)
    [step] = tell.facts
    assert isinstance(step, BrowserAsk)
    assert step.answered is AskedWhere.REPLY_HERE
    assert tell.links == ()


def _reply_step(mode: HandoffMode = HandoffMode.REPLY) -> PendingHandoffAsk:
    return PendingHandoffAsk(
        conversation_id="chat-1",
        ask=BrowserAsk(step="Which size?", mode=mode, answered=AskedWhere.IN_GAIA),
        link=None,
    )


def _browser_fact(world: World) -> BrowserAsk:
    [fact] = _tell(world).facts
    assert isinstance(fact, BrowserAsk)
    return fact


async def test_a_reply_ask_with_no_chat_app_is_answered_in_gaia(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.handoffs = {"h1": _reply_step()}
    world.target = InApp()

    await deliver_ask_batch(CTX, USER)

    assert _browser_fact(world).answered is AskedWhere.IN_GAIA


async def test_a_take_over_step_is_not_answered_by_a_reply_even_with_its_question(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.handoffs = {"h1": _reply_step(HandoffMode.TAKE_OVER)}

    await deliver_ask_batch(CTX, USER)

    assert _browser_fact(world).answered is AskedWhere.IN_GAIA


async def test_a_reply_ask_with_no_question_of_its_own_is_not_answered_by_a_reply(
    world: World,
) -> None:
    world.handoffs = {"h1": _reply_step()}

    await deliver_ask_batch(CTX, USER)

    assert _browser_fact(world).answered is AskedWhere.IN_GAIA


async def test_a_tell_is_keyed_by_the_asks_it_carries(world: World) -> None:
    world.asks = [_ask(2), _ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW, "todo-2": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    key = hashlib.sha256(f"{wid(1)}\n{wid(2)}".encode()).hexdigest()
    assert _tell(world).id == notification_id(USER, "ask_batch", key)


async def test_a_claim_that_fails_is_retried_like_any_other_failure(world: World) -> None:
    with (
        patch(
            f"{MODULE}.wait_repository.claim_announcements",
            new=AsyncMock(side_effect=ConnectionError("db down")),
        ),
        pytest.raises(Retry),
    ):
        await deliver_ask_batch(CTX, USER)


async def test_a_job_acts_under_its_own_id_for_the_claim_the_record_and_the_release(
    world: World,
) -> None:
    world.batch_id = "job-77"
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}

    await deliver_ask_batch({"job_id": "job-77"}, USER)
    assert world.announced == [wid(1)]

    world.batch_id = "job-78"
    world.asks = [_ask(2)]
    world.delivery = {"todo-2": WorkflowDelivery.NOW}
    world.told.side_effect = RuntimeError("down")
    with pytest.raises(RuntimeError):
        await deliver_ask_batch({"job_id": "job-78", "job_try": ASK_BATCH_MAX_TRIES}, USER)
    assert world.released == [wid(2)]


async def test_a_held_question_remembers_its_wait_so_answering_it_removes_it_from_the_brief(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF}

    await deliver_ask_batch(CTX, USER)

    assert last_await(world.hold).args[1].ask_wait_id == wid(1)


async def test_every_brief_ask_is_held_and_counted(world: World) -> None:
    world.asks = [_ask(1), _ask(2)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF, "todo-2": WorkflowDelivery.BRIEF}

    result = await deliver_ask_batch(CTX, USER)

    assert result == done(told=0, held_for_brief=2)


async def test_a_batch_of_only_a_sign_in_names_the_chat_of_the_run_that_waits(
    world: World,
) -> None:
    world.asks = [_signed_out(1)]

    await deliver_ask_batch(CTX, USER)

    assert _tell(world).conversation_id == "run-chat-of-todo-1"


async def test_a_batch_of_only_a_browser_step_names_the_chat_it_was_asked_in(
    world: World,
) -> None:
    world.handoffs = {"h1": _step("Solve it", "chat-9")}

    await deliver_ask_batch(CTX, USER)

    assert _tell(world).conversation_id == "chat-9"


async def test_a_workflows_sign_in_names_the_workflows_chat(world: World) -> None:
    world.asks = [_signed_out(1).model_copy(update={"waiter": WaiterKind.WORKFLOW})]

    await deliver_ask_batch(CTX, USER)

    assert _tell(world).conversation_id == "run-chat-of-todo-1"


async def test_a_question_folded_into_its_browser_step_is_still_addressed_to_the_chat(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.handoffs = {"h1": _step("Sign in", "chat-1")}

    await deliver_ask_batch(CTX, USER)

    world.address.assert_awaited_once_with(wid(1), reply_to=f"telegram:{USER}")


async def test_a_browser_step_with_no_question_is_cleared_once_it_is_told(world: World) -> None:
    world.handoffs = {"h1": _step("Solve it", "chat-9")}

    await deliver_ask_batch(CTX, USER)

    assert world.handoffs == {}


async def test_a_chat_waiters_sign_in_names_its_own_chat(world: World) -> None:
    world.asks = [
        _signed_out(1).model_copy(update={"waiter": WaiterKind.CHAT, "waiter_id": "chat-7"})
    ]

    await deliver_ask_batch(CTX, USER)

    assert _tell(world).conversation_id == "chat-7"


async def test_a_sign_in_whose_run_has_no_chat_is_still_told_without_a_conversation(
    world: World,
) -> None:
    world.asks = [_signed_out(1)]
    with patch(
        f"{MODULE}.conversation_repository.find_todo_conversation_id", AsyncMock(return_value=None)
    ):
        await deliver_ask_batch(CTX, USER)

    tell = _tell(world)
    assert tell.conversation_id is None
    assert [f.kind for f in tell.facts] == ["account_signed_out"]
