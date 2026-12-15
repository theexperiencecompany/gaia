"""Asks from background runs reach the user as one message, or as lines in the brief."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from arq import Retry
from arq.connections import ArqRedis
from fakeredis.aioredis import FakeRedis
import pytest

from app.constants.briefing import BriefItemSource
from app.constants.chat import ConversationSource
from app.constants.notifications import (
    ASK_BATCH_MAX_TRIES,
    ASK_BATCH_RETRY_DELAY,
    ASK_BATCH_STATE_KEY_PREFIX,
    ASK_BATCH_STATE_TTL_SECONDS,
    ProactiveMessageClass,
)
from app.constants.waits import AskAnnouncement, WaitCondition, WaiterKind
from app.constants.workflows import WorkflowDelivery
from app.models.notification.notification_models import NotificationStatus, notification_id
from app.models.wait_models import WaitDocument
from app.services.delivery.chat_channel import ChatChannel, InApp
from app.services.hil.notify import PendingHandoffAsk, clear_ask_batch_mark, schedule_ask_batch
from app.utils.artifact_utils import FILE_LINKS
from app.workers.task_envelope import ArqJobContext
from app.workers.tasks.ask_batch_tasks import AskBatchUndeliveredError, deliver_ask_batch
from tests.factories import stable_object_id

USER = "6812f0b3c9a14e2b7d5a91cc"
MODULE = "app.workers.tasks.ask_batch_tasks"


def wid(n: int) -> str:
    return stable_object_id(f"wait-{n}")


def sid(n: int) -> str:
    return stable_object_id(f"signed-out-{n}")


CTX: ArqJobContext = {"job_id": "batch-1"}
LAST_TRY: ArqJobContext = {"job_id": "batch-1", "job_try": ASK_BATCH_MAX_TRIES}
CHAT = ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="tg-1", basis="priority")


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


def _delivered(status: NotificationStatus) -> SimpleNamespace:
    channel = SimpleNamespace(channel_type="telegram", status=status, skipped=False)
    return SimpleNamespace(record=SimpleNamespace(channels=[channel]))


@dataclass
class World:
    """What the batch reads and what it did: the user's open asks, their todos' delivery, and what left."""

    asks: list[WaitDocument] = field(default_factory=list)
    handoffs: dict[str, PendingHandoffAsk] = field(default_factory=dict)
    delivery: dict[str, WorkflowDelivery] = field(default_factory=dict)
    notify: AsyncMock = field(
        default_factory=lambda: AsyncMock(return_value=_delivered(NotificationStatus.DELIVERED))
    )
    hold: AsyncMock = field(default_factory=AsyncMock)
    claimed: list[str] = field(default_factory=list)
    announced: list[str] = field(default_factory=list)
    finished_handoffs: set[str] = field(default_factory=set)
    released: list[str] = field(default_factory=list)
    batch_id: str = "batch-1"
    open_waits: list[WaitDocument] = field(default_factory=list)
    marks_cleared: int = 0
    expired: set[str] = field(default_factory=lambda: {"posthog", "notion"})
    address: AsyncMock = field(default_factory=AsyncMock)
    target: ChatChannel | InApp = CHAT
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

    async def mark_announced(wait_ids: list[str], batch_id: str) -> None:
        assert batch_id == state.batch_id
        state.announced.extend(wait_ids)

    async def release_announcements(user_id: str, batch_id: str) -> None:
        assert (user_id, batch_id) == (USER, state.batch_id)
        state.released.extend(state.claimed)
        state.claimed.clear()

    async def record_of(conversation_id: str) -> SimpleNamespace | None:
        for handoff_id, handoff in state.handoffs.items():
            if (
                handoff.conversation_id == conversation_id
                and handoff_id not in state.finished_handoffs
            ):
                return SimpleNamespace(handoff=SimpleNamespace(handoff_id=handoff_id))
        return None

    async def find_open(user_id: str, condition: WaitCondition) -> list[WaitDocument]:
        assert (user_id, condition) == (USER, WaitCondition.INTEGRATION_CONNECTED)
        return [
            *(ask for ask in state.asks if ask.condition is condition),
            *state.open_waits,
        ]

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

    async def handoffs(user_id: str) -> dict[str, PendingHandoffAsk]:
        assert user_id == USER
        return dict(state.handoffs)

    async def clear_handoffs(user_id: str, handoff_ids: list[str]) -> None:
        assert user_id == USER
        for handoff_id in handoff_ids:
            state.handoffs.pop(handoff_id, None)

    async def reaches(user_id: str) -> ChatChannel | InApp:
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
        patch(f"{MODULE}.workflow_repository.get_for_user", new=get_workflow),
        patch(f"{MODULE}.pending_handoff_asks", new=handoffs),
        patch(f"{MODULE}.clear_handoff_asks", new=clear_handoffs),
        patch(f"{MODULE}.brief_carries_today", new=state.carries),
        patch(f"{MODULE}.hold_for_brief", new=state.hold),
        patch(f"{MODULE}.resolve_proactive_target", new=reaches),
        patch(f"{MODULE}.notification_service.notify", new=state.notify),
    ):
        yield state


def _sent(world: World) -> str:
    world.notify.assert_awaited_once()
    return world.notify.await_args.args[0].message


async def test_five_asks_inside_one_window_are_one_notification(world: World) -> None:
    world.asks = [_ask(n) for n in range(1, 6)]
    world.delivery = {f"todo-{n}": WorkflowDelivery.NOW for n in range(1, 6)}

    await deliver_ask_batch(CTX, USER)

    message = _sent(world)
    for n in range(1, 6):
        assert f"{n}. Question {n}?" in message
    assert "5 things need you" in message
    assert "http" not in message
    assert sorted(world.announced) == sorted(wid(n) for n in range(1, 6))


async def test_an_ask_of_a_brief_delivery_todo_is_held_for_the_brief_and_sends_nothing(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF}

    result = await deliver_ask_batch(CTX, USER)

    world.notify.assert_not_awaited()
    assert world.hold.await_args.args[0] == USER
    source = world.hold.await_args.args[1]
    assert (source.kind, source.id, source.title, source.conversation_id) == (
        BriefItemSource.ASK,
        "todo-1",
        "Todo todo-1",
        "chat-1",
    )
    assert result == f"ask batch {USER}: sent 0, held 1"
    assert list(world.hold.await_args.args[2]) == ["Question 1?"]
    assert world.announced == [wid(1)]


async def test_an_ask_of_a_brief_delivery_workflow_is_held_under_the_workflows_name(
    world: World,
) -> None:
    world.asks = [_ask(1, waiter=WaiterKind.WORKFLOW)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF}

    await deliver_ask_batch(CTX, USER)

    world.notify.assert_not_awaited()
    assert world.hold.await_args.args[1].title == "Workflow todo-1"


async def test_a_brief_ask_goes_now_when_no_brief_runs_today_to_carry_it(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF}

    with patch(f"{MODULE}.brief_carries_today", new=AsyncMock(return_value=False)):
        await deliver_ask_batch(CTX, USER)

    world.hold.assert_not_awaited()
    assert "Question 1?" in _sent(world)


async def test_the_same_ask_is_sent_once_however_often_the_batch_runs(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)
    await deliver_ask_batch(CTX, USER)

    world.notify.assert_awaited_once()


async def test_a_sign_in_and_the_question_about_it_are_one_item(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.handoffs = {
        "h1": PendingHandoffAsk(
            conversation_id="chat-1",
            text="Sign in to Notion in the browser",
            link_label="Open the browser",
            link_url="https://app.example/live/abc",
        )
    }

    await deliver_ask_batch(CTX, USER)

    message = _sent(world)
    assert "One thing needs you" in message
    assert "Sign in to Notion in the browser" in message
    assert "https://app.example/live/abc" in message
    assert "Question 1?" not in message
    assert world.announced == [wid(1)]
    assert world.handoffs == {}


async def test_a_sign_in_with_no_question_is_still_sent(world: World) -> None:
    world.handoffs = {
        "h1": PendingHandoffAsk(
            conversation_id="chat-9",
            text="Solve the captcha",
            link_label="Open the browser",
            link_url="https://app.example/live/x",
        )
    }

    await deliver_ask_batch(CTX, USER)

    assert "Solve the captcha" in _sent(world)
    assert world.handoffs == {}


async def test_nothing_waiting_sends_nothing(world: World) -> None:
    await deliver_ask_batch(CTX, USER)

    world.notify.assert_not_awaited()


async def test_the_one_message_is_addressed_to_the_users_chat_app_and_each_question_to_that_chat(
    world: World,
) -> None:
    world.asks = [_ask(1), _ask(2)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW, "todo-2": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    request = world.notify.await_args.args[0]
    assert request.id == notification_id(USER, "ask_batch", "batch-1", "1")
    assert request.user_id == USER
    assert [c.channel_type for c in request.channels] == ["inapp", "telegram"]
    assert request.content.title == "2 things need you"
    assert request.content.body == "Question 1?\nQuestion 2?"
    assert request.message_class is ProactiveMessageClass.ROUTINE
    reply_to = f"telegram:{USER}"
    assert [call.args for call in world.address.await_args_list] == [(wid(1),), (wid(2),)]
    assert {call.kwargs["reply_to"] for call in world.address.await_args_list} == {reply_to}


async def test_a_chat_that_can_be_replied_in_gets_the_numbered_questions_and_no_link(
    world: World,
) -> None:
    world.asks = [_ask(1), _ask(2)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW, "todo-2": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    assert _sent(world) == "2 things need you:\n\n1. Question 1?\n\n2. Question 2?"


async def test_one_question_is_not_numbered(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    assert _sent(world) == "One thing needs you:\n\nQuestion 1?"


async def test_a_notice_with_no_chat_to_reply_in_links_the_chat_each_question_was_asked_in(
    world: World,
) -> None:
    world.asks = [_ask(1), _ask(2)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW, "todo-2": WorkflowDelivery.NOW}
    world.target = InApp(reason="no_chat_app")

    await deliver_ask_batch(CTX, USER)

    page = FILE_LINKS.conversation_page
    assert _sent(world) == (
        "2 things need you:\n\n"
        f"1. Question 1?\n[Open the chat]({page('chat-1')})\n\n"
        f"2. Question 2?\n[Open the chat]({page('chat-2')})"
    )
    world.address.assert_not_awaited()


async def test_a_sign_in_and_a_browser_step_keep_their_links_among_the_questions(
    world: World,
) -> None:
    world.asks = [_ask(1), _signed_out(2)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.handoffs = {
        "h1": PendingHandoffAsk(
            conversation_id="c",
            text="Solve it",
            link_label="Open the browser",
            link_url="https://live.test/u",
        )
    }

    await deliver_ask_batch(CTX, USER)

    message = _sent(world)
    assert (
        "1. Question 1?\n\n2. Solve it\n[Open the browser](https://live.test/u)\n\n3. PostHog has signed out"
        in message
    )
    assert "[Sign in again](" in message
    assert "[Open the chat]" not in message


async def test_a_browser_step_is_sent_past_quiet_hours_because_it_lapses(world: World) -> None:
    world.handoffs = {
        "h1": PendingHandoffAsk(
            conversation_id="c",
            text="Solve it",
            link_label="Open the browser",
            link_url="https://live.test/u",
        )
    }

    await deliver_ask_batch(CTX, USER)

    assert world.notify.await_args.args[0].message_class is ProactiveMessageClass.EXPIRING


async def test_a_chat_waiters_question_is_sent_now_whatever_the_brief_does(world: World) -> None:
    world.asks = [_ask(1, waiter=WaiterKind.CHAT)]

    await deliver_ask_batch(CTX, USER)

    assert "Question 1?" in _sent(world)
    world.hold.assert_not_awaited()
    world.carries.assert_not_awaited()


async def test_the_brief_is_asked_about_only_when_an_ask_reports_there(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    world.carries.assert_not_awaited()


async def test_a_batch_with_a_brief_ask_and_a_now_ask_holds_one_and_sends_the_other(
    world: World,
) -> None:
    world.asks = [_ask(1), _ask(2)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF, "todo-2": WorkflowDelivery.NOW}

    result = await deliver_ask_batch(CTX, USER)

    message = _sent(world)
    assert "Question 2?" in message and "Question 1?" not in message
    assert "One thing needs you" in message
    assert result == f"ask batch {USER}: sent 1, held 1"
    world.carries.assert_awaited_once_with(USER)


async def test_every_brief_ask_is_held_and_counted(world: World) -> None:
    world.asks = [_ask(1), _ask(2)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF, "todo-2": WorkflowDelivery.BRIEF}

    result = await deliver_ask_batch(CTX, USER)

    assert result == f"ask batch {USER}: sent 0, held 2"


def _signed_out(n: int) -> WaitDocument:
    return _ask(n).model_copy(
        update={
            "id": sid(n),
            "condition": WaitCondition.INTEGRATION_CONNECTED,
            "subject_id": "posthog",
            "subject_name": "PostHog",
        }
    )


async def test_three_runs_hitting_the_same_signed_out_integration_are_one_item_and_one_line(
    world: World,
) -> None:
    world.asks = [_signed_out(n) for n in (1, 2, 3)]
    world.delivery = {f"todo-{n}": WorkflowDelivery.NOW for n in (1, 2, 3)}

    await deliver_ask_batch(CTX, USER)

    message = _sent(world)
    assert message.count("PostHog has signed out") == 1
    assert "One thing needs you" in message
    assert "/integrations?connect=posthog" in message
    assert sorted(world.announced) == sorted([sid(1), sid(2), sid(3)])


async def test_a_signed_out_integration_already_told_and_still_open_is_not_told_again(
    world: World,
) -> None:
    told = _signed_out(1).model_copy(update={"announcement": AskAnnouncement.SENT})
    world.asks = [told, _signed_out(2)]

    await deliver_ask_batch(CTX, USER)

    world.notify.assert_not_awaited()


async def test_a_question_about_a_runs_own_sign_in_is_not_a_second_item(world: World) -> None:
    world.asks = [_ask(1), _signed_out(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    message = _sent(world)
    assert "PostHog has signed out" in message
    assert "Question 1?" not in message
    assert "One thing needs you" in message


async def test_an_ask_queued_while_the_batch_sends_is_left_for_the_next_batch(
    world: World, fake_redis: FakeRedis, arq_queue: ArqRedis
) -> None:
    """The batch took its asks before sending; one queued during the send was not marked told and schedules a job."""
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW, "todo-2": WorkflowDelivery.NOW}
    late = _ask(2)
    await schedule_ask_batch(USER)

    async def a_late_ask_arrives(_request: object) -> SimpleNamespace:
        world.asks.append(late)
        await schedule_ask_batch(USER)
        return _delivered(NotificationStatus.DELIVERED)

    world.notify.side_effect = a_late_ask_arrives
    with patch(f"{MODULE}.clear_ask_batch_mark", new=clear_ask_batch_mark):
        await deliver_ask_batch(CTX, USER)

    assert world.announced == [wid(1)]
    assert len(await arq_queue.queued_jobs()) == 2

    world.notify.side_effect = None
    world.batch_id = "batch-2"
    await deliver_ask_batch({"job_id": "batch-2"}, USER)
    assert "Question 2?" in world.notify.await_args.args[0].message
    assert world.announced == [wid(1), wid(2)]


async def test_a_batch_that_fails_to_send_keeps_what_it_took_and_retries(
    world: World,
) -> None:
    world.asks = [_ask(1), _ask(2)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW, "todo-2": WorkflowDelivery.NOW}
    world.notify.side_effect = RuntimeError("delivery down")

    with pytest.raises(Retry) as retried:
        await deliver_ask_batch(CTX, USER)

    # Its claim stays: the rerun of the same job takes back exactly these asks.
    assert world.released == []
    assert world.announced == []
    assert retried.value.defer_score == ASK_BATCH_RETRY_DELAY.total_seconds() * 1000


async def test_each_retry_of_a_failing_batch_waits_twice_as_long(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.notify.side_effect = RuntimeError("delivery down")
    second_try: ArqJobContext = {"job_id": "batch-1", "job_try": 2}

    with pytest.raises(Retry) as retried:
        await deliver_ask_batch(second_try, USER)

    assert retried.value.defer_score == ASK_BATCH_RETRY_DELAY.total_seconds() * 2000


async def test_the_last_try_of_a_failing_batch_lets_the_failure_surface(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.notify.side_effect = RuntimeError("delivery down")

    with pytest.raises(RuntimeError, match="delivery down"):
        await deliver_ask_batch(LAST_TRY, USER)

    assert world.released == [wid(1)]


async def test_a_channel_that_failed_to_deliver_keeps_the_asks_and_the_browser_step(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.handoffs = {
        "h1": PendingHandoffAsk(
            conversation_id="c",
            text="Solve it",
            link_label="Open the browser",
            link_url="https://live.test/u",
        )
    }
    world.notify.return_value = _delivered(NotificationStatus.FAILED)

    with pytest.raises(AskBatchUndeliveredError, match="telegram failed to deliver 2 asks"):
        await deliver_ask_batch(LAST_TRY, USER)

    assert world.released == [wid(1)]
    assert world.announced == []
    assert "h1" in world.handoffs


async def test_no_channel_to_try_is_not_a_failure_to_retry(world: World) -> None:
    """A user with no chat app and no phone has only the in-app notification: nothing errored."""
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.notify.return_value = SimpleNamespace(record=SimpleNamespace(channels=[]))

    await deliver_ask_batch(CTX, USER)

    assert world.announced == [wid(1)]


async def test_a_browser_step_that_ended_before_the_batch_is_not_sent(world: World) -> None:
    world.handoffs = {
        "h1": PendingHandoffAsk(
            conversation_id="c",
            text="Solve it",
            link_label="Open the browser",
            link_url="https://live.test/u",
        )
    }
    world.finished_handoffs = {"h1"}

    await deliver_ask_batch(CTX, USER)

    world.notify.assert_not_awaited()
    assert world.handoffs == {}


async def test_a_browser_step_with_its_question_is_never_held_for_the_brief(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF}
    world.handoffs = {
        "h1": PendingHandoffAsk(
            conversation_id="chat-1",
            text="Sign in",
            link_label="Open the browser",
            link_url="https://live.test/u",
        )
    }

    await deliver_ask_batch(CTX, USER)

    world.hold.assert_not_awaited()
    assert "Sign in" in _sent(world)
    assert world.notify.await_args.args[0].message_class is ProactiveMessageClass.EXPIRING


async def test_a_question_about_connecting_stays_when_the_integration_does_not_read_signed_out(
    world: World,
) -> None:
    """ask_user(resume_when_connected) made a wait nobody queued: dropping the question would tell no one."""
    world.asks = [_ask(1), _signed_out(1).model_copy(update={"announcement": None})]
    world.expired = set()
    world.delivery = {"todo-1": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    assert "Question 1?" in _sent(world)


async def test_a_held_question_remembers_its_wait_so_answering_it_removes_it_from_the_brief(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF}

    await deliver_ask_batch(CTX, USER)

    assert world.hold.await_args.args[1].ask_wait_id == wid(1)


async def test_the_batch_says_no_job_is_waiting_before_it_takes_anything(world: World) -> None:
    await deliver_ask_batch(CTX, USER)

    assert world.marks_cleared == 1


async def test_two_signed_out_integrations_are_two_items(world: World) -> None:
    other = _signed_out(2).model_copy(update={"subject_id": "notion", "subject_name": "Notion"})
    world.asks = [_signed_out(1), other]

    await deliver_ask_batch(CTX, USER)

    message = _sent(world)
    assert "2 things need you" in message
    assert "PostHog has signed out" in message and "Notion has signed out" in message


async def test_the_question_a_browser_step_stands_for_is_addressed_to_the_chat_app(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.handoffs = {
        "h1": PendingHandoffAsk(
            conversation_id="chat-1",
            text="Sign in",
            link_label="Open the browser",
            link_url="https://live.test/u",
        )
    }

    await deliver_ask_batch(CTX, USER)

    world.address.assert_awaited_once_with(wid(1), reply_to=f"telegram:{USER}")


async def test_runs_hitting_an_integration_that_does_not_read_signed_out_tell_nothing(
    world: World,
) -> None:
    """A run met a gap, but the integration is not signed out now (reconnected, or never connected): no sign-in line."""
    world.asks = [_signed_out(1), _signed_out(2)]
    world.expired = set()

    await deliver_ask_batch(CTX, USER)

    world.notify.assert_not_awaited()


async def test_every_failed_channel_is_named_when_the_batch_gives_up(world: World) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    channels = [
        SimpleNamespace(channel_type=name, status=NotificationStatus.FAILED, skipped=False)
        for name in ("inapp", "telegram")
    ]
    world.notify.return_value = SimpleNamespace(record=SimpleNamespace(channels=channels))

    with pytest.raises(AskBatchUndeliveredError, match="inapp, telegram failed to deliver 1 asks"):
        await deliver_ask_batch(LAST_TRY, USER)


async def test_a_retry_after_a_failed_channel_sends_to_that_channel_only_and_under_a_new_id(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    failed = SimpleNamespace(
        channel_type="telegram", status=NotificationStatus.FAILED, skipped=False
    )
    inapp = SimpleNamespace(
        channel_type="inapp", status=NotificationStatus.DELIVERED, skipped=False
    )
    world.notify.return_value = SimpleNamespace(record=SimpleNamespace(channels=[inapp, failed]))
    with pytest.raises(Retry):
        await deliver_ask_batch(CTX, USER)
    first = world.notify.await_args.args[0]

    world.notify.return_value = _delivered(NotificationStatus.DELIVERED)
    await deliver_ask_batch({**CTX, "job_try": 2}, USER)

    second = world.notify.await_args.args[0]
    assert [str(c.channel_type) for c in first.channels] == ["inapp", "telegram"]
    assert [str(c.channel_type) for c in second.channels] == ["telegram"]
    assert second.id != first.id
    assert world.announced == [wid(1)]


async def test_a_message_that_went_out_is_never_sent_again_when_recording_it_failed(
    world: World,
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    with patch(f"{MODULE}._record_told", new=AsyncMock(side_effect=ConnectionError("db down"))):
        with pytest.raises(Retry):
            await deliver_ask_batch(CTX, USER)

    await deliver_ask_batch({**CTX, "job_try": 2}, USER)

    world.notify.assert_awaited_once()
    assert world.announced == [wid(1)]


async def test_a_claim_that_fails_is_retried_like_any_other_failure(world: World) -> None:
    with patch(
        f"{MODULE}.wait_repository.claim_announcements",
        new=AsyncMock(side_effect=ConnectionError("db down")),
    ):
        with pytest.raises(Retry):
            await deliver_ask_batch(CTX, USER)


async def test_a_sign_in_and_a_browser_step_come_with_buttons_to_their_pages(
    world: World,
) -> None:
    world.asks = [_signed_out(1)]
    world.handoffs = {
        "h1": PendingHandoffAsk(
            conversation_id="c",
            text="Solve it",
            link_label="Open the browser",
            link_url="https://live.test/u",
        )
    }

    await deliver_ask_batch(CTX, USER)

    actions = world.notify.await_args.args[0].content.actions
    assert [(a.label, a.config.redirect.url.split("?")[0].rsplit("/", 1)[-1]) for a in actions] == [
        ("Open the browser", "u"),
        ("Sign in again", "integrations"),
    ]


async def test_a_connection_wait_nobody_queued_does_not_count_as_a_sign_in_already_told(
    world: World,
) -> None:
    """ask_user(resume_when_connected) made it; it is not SENT, so the batch tells the sign-in itself."""
    unqueued = _signed_out(1).model_copy(update={"announcement": None})
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    world.open_waits = [unqueued]

    await deliver_ask_batch(CTX, USER)

    assert _sent(world) == "One thing needs you:\n\nQuestion 1?"


async def test_a_job_acts_under_its_own_id_for_the_claim_the_record_and_the_release(
    world: World,
) -> None:
    """The fake refuses any batch id but the job's, so a call made under another id fails the batch."""
    world.batch_id = "job-77"
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}

    await deliver_ask_batch({"job_id": "job-77"}, USER)
    assert world.announced == [wid(1)]

    world.batch_id = "job-78"
    world.asks = [_ask(2)]
    world.delivery = {"todo-2": WorkflowDelivery.NOW}
    world.notify.side_effect = RuntimeError("down")
    with pytest.raises(RuntimeError):
        await deliver_ask_batch({"job_id": "job-78", "job_try": ASK_BATCH_MAX_TRIES}, USER)
    assert world.released == [wid(2)]


async def test_a_held_ask_is_released_by_the_kind_of_run_that_asked(world: World) -> None:
    world.asks = [_ask(1, waiter=WaiterKind.WORKFLOW)]
    world.delivery = {"todo-1": WorkflowDelivery.BRIEF}

    await deliver_ask_batch(CTX, USER)

    assert world.hold.await_args.args[1].asked_by is WaiterKind.WORKFLOW


async def test_a_sent_message_is_remembered_for_the_batch_for_a_limited_time(
    world: World, fake_redis: FakeRedis
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}

    await deliver_ask_batch(CTX, USER)

    key = f"{ASK_BATCH_STATE_KEY_PREFIX}sent:batch-1"
    assert await fake_redis.get(key) == "1"
    assert 0 < await fake_redis.ttl(key) <= ASK_BATCH_STATE_TTL_SECONDS


async def test_the_channels_that_failed_are_remembered_for_the_batch_for_a_limited_time(
    world: World, fake_redis: FakeRedis
) -> None:
    world.asks = [_ask(1)]
    world.delivery = {"todo-1": WorkflowDelivery.NOW}
    failed = SimpleNamespace(
        channel_type="telegram", status=NotificationStatus.FAILED, skipped=False
    )
    world.notify.return_value = SimpleNamespace(record=SimpleNamespace(channels=[failed]))

    with pytest.raises(Retry):
        await deliver_ask_batch(CTX, USER)

    key = f"{ASK_BATCH_STATE_KEY_PREFIX}failed:batch-1"
    remembered = set(await fake_redis.execute_command("SMEMBERS", key))
    assert remembered == {"telegram"}
    assert 0 < await fake_redis.ttl(key) <= ASK_BATCH_STATE_TTL_SECONDS
