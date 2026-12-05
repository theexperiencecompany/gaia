"""Every writer of a chat message appends a log entry, and what a client then reads, on real Postgres."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from bson import ObjectId
from httpx import AsyncClient
import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agents.core.background.folded_stream import close_folded_stream, open_folded_stream
from app.agents.core.background.run_stop import stop_requested
from app.agents.core.background.running_registry import RunningSubagents
from app.agents.core.background.work_cancel import cancel_named_work
from app.agents.tools.core.registry import ToolRegistry
from app.api.v1.endpoints.bot_links import _persist_first_contact
from app.constants.briefing import BriefingKind
from app.constants.chat import ConversationSource
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversations import conversation_repository
from app.models.agent_models import RunningSubagent
from app.models.bot_models import RedeemLinkCodeRequest
from app.models.brief_document_models import EditionImage
from app.models.brief_view_models import BriefCard
from app.models.chat_models import SystemPurpose
from app.models.conversation_log_models import (
    ApprovalDecided,
    Entry,
    Reply,
    ReplySettled,
    UserMessage,
    WorkFinished,
    WorkOutcome,
)
from app.models.conversation_models import ConversationDocument
from app.models.conversation_screen_models import NoticeItem, ScreenItem, WorkItem, WorkStatus
from app.models.integration_card_models import ConnectOption
from app.models.playbook_models import PlaybookDocument, ToolStep
from app.models.user_models import AuthenticatedUser
from app.models.workflow_models import TriggerConfig, TriggerType, Workflow, WorkflowStep
from app.services.briefing.conversation import post_brief_message
from app.services.conversation.log_store import ConversationLogStore
from app.services.conversation.ports import RuntimePorts
from app.services.conversation.runtime import install_runtime_ports, runtime_ports
from app.services.conversation.screen import project_screen
from app.services.conversation.sweeper import sweep_conversations
from app.services.conversation.work_deltas import WorkDeltas
from app.services.conversation.work_log import record_user_stop
from app.services.onboarding.first_conversation import FirstConversation
from app.services.workflow.playbook.runner import PlaybookRunResult
from app.services.workflow.playbook.workflow_hash import workflow_hash
from app.utils.artifact_utils import FILE_LINKS
from app.utils.seeding_utils import seed_first_conversation
from app.workers.tasks.workflow_tasks import execute_workflow_as_playbook
from shared.py.approvals import ApprovalDecider, ApprovalOutcome
from shared.py.conversation_wire import ReplyItem, ReplyOutcome, ToolDataEntry
from shared.py.ids import new_object_id
from tests.conftest import FAKE_USER
from tests.helpers import item_cards, item_text, shown_items
from tests.integration.real.conftest import ConversationOwners
from tests.unit.services.conversation.log_helpers import asked, finished, started
from tests.unit.services.conversation.runtime_doubles import (
    RecordingAnalytics,
    RecordingEffects,
    RecordingFrames,
    ScriptedApprovals,
    ScriptedRunner,
    TickGate,
)

pytestmark = pytest.mark.service


async def _no_tick() -> None:
    return None


@pytest.fixture
def log(
    conversations_collection: ConversationOwners, real_redis: Redis
) -> Iterator[ConversationLogStore]:
    log = ConversationLogStore(conversation_log_repository, lambda: datetime.now(UTC))
    install_runtime_ports(
        RuntimePorts(
            log=log,
            runner=ScriptedRunner(TickGate()),
            frames=RecordingFrames(),
            effects=RecordingEffects(),
            approvals=ScriptedApprovals(),
            analytics=RecordingAnalytics(),
            clock=lambda: datetime.now(UTC),
            tick=_no_tick,
            links=FILE_LINKS,
        )
    )
    with patch("app.services.conversation_service.capture"):
        yield log


async def _chat(user_id: str, entries: list[Entry]) -> str:
    conversation_id = f"c-{uuid4().hex}"
    await conversation_repository.create(
        ConversationDocument.model_validate(
            {"user_id": user_id, "conversation_id": conversation_id, "source": "web"}
        )
    )
    for entry in entries:
        await runtime_ports().log.append(conversation_id, user_id, entry)
    return conversation_id


def _turn(text: str, *, cards: tuple[ToolDataEntry, ...] = ()) -> list[Entry]:
    return [
        UserMessage(id="u1", text=text, surface=ConversationSource.WEB),
        Reply(id="o1", reply_id="r1", attempt_id="a1", text="done", tool_data=cards),
        ReplySettled(
            id="s1",
            reply_id="r1",
            outcome=ReplyOutcome.ANSWERED,
            answers=("u1",),
            through=1,
            quote_target=None,
        ),
    ]


async def _messages(user_id: str, conversation_id: str) -> list[tuple[object, ...]]:
    doc = await conversation_repository.get(conversation_id, user_id=user_id)
    assert doc is not None
    return [(item.kind, item.id, item_text(item)) for item in shown_items(conversation_id, doc)]


async def test_a_seeded_first_conversation_is_gaias_notices_with_their_cards_and_chips(
    conversations_collection: ConversationOwners,
    log: ConversationLogStore,
) -> None:
    user_id = await conversations_collection.own(str(ObjectId()))
    composed = FirstConversation(
        opening=["Hi", "I keep your day"],
        question="What first?",
        follow_ups=["Plan my day"],
        connect_options=[
            ConnectOption(
                integration_id="gmail", label="Connect Gmail", href="/integrations?connect=gmail"
            )
        ],
    )

    conversation_id = await seed_first_conversation(user_id, composed)

    assert conversation_id is not None
    doc = await conversation_repository.get(conversation_id, user_id=user_id)
    assert doc is not None
    items = shown_items(conversation_id, doc)
    assert [(bool(item_cards(item)), _follow_ups(item)) for item in items] == [
        (False, ()),
        (True, ()),
        (False, ("Plan my day",)),
    ]
    assert item_text(items[2]) == "What first?"
    state = await log.state(conversation_id, user_id)
    assert state.unsettled_waking == ()


async def test_a_delivered_brief_is_a_notice_with_its_edition_card_in_the_briefings_conversation(
    conversations_collection: ConversationOwners,
    log: ConversationLogStore,
) -> None:
    user_id = await conversations_collection.own(str(ObjectId()))
    card = BriefCard(
        briefing_id="brief_1",
        date="2026-10-23",
        kind=BriefingKind.DAILY,
        headline="Three decisions are waiting",
        edition=EditionImage(image_url="https://cdn.test/brief_1.png", fold=0.3),
        edition_name="Air Mail",
        stamp_city_name="Bogota",
        needs_you_count=3,
    )

    await post_brief_message(user_id, "brief_1", "Good morning, Ada.", card)
    await post_brief_message(user_id, "brief_1", "Good morning, Ada.", card)
    await post_brief_message(user_id, "brief_2", "A quiet day.", None)

    found = await conversation_repository.find_system_conversation(user_id, SystemPurpose.BRIEFING)
    assert found is not None
    conversation_id = found.conversation_id
    doc = await conversation_repository.get(conversation_id, user_id=user_id)
    assert doc is not None
    items = shown_items(conversation_id, doc)
    assert [(item.kind, item.id, item_text(item)) for item in items] == [
        ("notice", "brief:brief_1", "Good morning, Ada."),
        ("notice", "brief:brief_2", "A quiet day."),
    ]
    assert [(entry["tool_name"], entry["data"]) for entry in item_cards(items[0])] == [
        ("briefing_data", card.model_dump())
    ]
    assert item_cards(items[1]) == ()
    state = await log.state(conversation_id, user_id)
    assert state.unsettled_waking == ()


async def test_the_first_contact_exchange_is_logged_and_wakes_no_reply(
    conversations_collection: ConversationOwners,
    log: ConversationLogStore,
) -> None:
    user_id = await conversations_collection.own(str(ObjectId()))
    conversation_id = await _chat(user_id, [])
    body = RedeemLinkCodeRequest(
        platform="telegram", platform_user_id="42", code="c", first_message="hey gaia"
    )

    with patch(
        "app.api.v1.endpoints.bot_links.BotService.get_or_create_session",
        new=AsyncMock(return_value=conversation_id),
    ):
        await _persist_first_contact(user_id, body, ["Hi!", "I'm GAIA"])

    assert await _messages(user_id, conversation_id) == [
        ("user", f"first-contact:{conversation_id}:user", "hey gaia"),
        ("notice", f"first-contact:{conversation_id}:intro", "Hi!<NEW_MESSAGE_BREAK>I'm GAIA"),
    ]
    state = await log.state(conversation_id, user_id)
    assert (state.unsettled_waking, state.head) == ((), 2)


async def test_put_messages_is_gone(client: AsyncClient, log: ConversationLogStore) -> None:
    response = await client.put("/api/v1/conversations/c1/messages", json={"messages": []})
    assert response.status_code == 405


async def test_a_pin_survives_reload_and_lists_until_unpinned(
    client: AsyncClient, log: ConversationLogStore
) -> None:
    conversation_id = await _chat(FAKE_USER.user_id, _turn("book it"))
    pin = f"/api/v1/conversations/{conversation_id}/messages/r1/pin"

    assert (await client.put(pin, json={"pinned": True})).status_code == 200
    doc = await conversation_repository.get(conversation_id, user_id=FAKE_USER.user_id)
    assert doc is not None
    [_, reply] = shown_items(conversation_id, doc)
    assert isinstance(reply, ReplyItem) and (reply.id, reply.pinned) == ("r1", True)
    listed = await conversation_repository.list_pinned_messages(FAKE_USER.user_id)
    assert [(hit.conversation_id, hit.item) for hit in listed] == [(conversation_id, reply)]
    assert (await client.put(pin, json={"pinned": False})).status_code == 200
    assert await conversation_repository.list_pinned_messages(FAKE_USER.user_id) == []
    missing = f"/api/v1/conversations/{conversation_id}/messages/nope/pin"
    assert (await client.put(missing, json={"pinned": True})).status_code == 404


async def test_a_detached_runs_cards_sit_where_it_started_until_a_reply_answers_that_work(
    conversations_collection: ConversationOwners,
    log: ConversationLogStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = await conversations_collection.own(str(ObjectId()))
    conversation_id = await _chat(user_id, _turn("look it up"))
    cards: list[ToolDataEntry] = [{"tool_name": "browser", "data": {"step": 1}}]
    assert await open_folded_stream("job-1", conversation_id=conversation_id, user_id=user_id)
    deltas = WorkDeltas(conversation_id, "job-1")
    deltas({"tool_data": cards[0]})
    await deltas.drain()
    await log.append(
        conversation_id, user_id, UserMessage(id="u2", text="later", surface=ConversationSource.WEB)
    )
    await close_folded_stream("job-1", conversation_id=conversation_id, user_id=user_id)

    doc = await conversation_repository.get(conversation_id, user_id=user_id)
    assert doc is not None
    assert [(item.id, item_cards(item)) for item in shown_items(conversation_id, doc)[2:]] == [
        ("work:job-1", tuple(cards)),
        ("u2", ()),
    ]
    state = await log.state(conversation_id, user_id)
    assert (state.work, state.finished_work) == ((), ())


async def test_a_detached_run_that_outlives_its_turn_is_not_reported_lost_while_it_runs(
    conversations_collection: ConversationOwners,
    log: ConversationLogStore,
) -> None:
    """Regression: a background browser run's work was logged lost by the first sweep after its turn ended."""
    user_id = await conversations_collection.own(str(ObjectId()))
    conversation_id = await _chat(user_id, _turn("look it up"))
    assert await open_folded_stream("job-1", conversation_id=conversation_id, user_id=user_id)
    try:
        report = await sweep_conversations()
        state = await log.state(conversation_id, user_id)
    finally:
        await close_folded_stream("job-1", conversation_id=conversation_id, user_id=user_id)

    assert report.lost_work == 0
    assert [work.task_id for work in state.work] == ["job-1"]
    entries = await conversation_log_repository.read_log(conversation_id, user_id=user_id)
    assert [e.entry.outcome for e in entries or () if isinstance(e.entry, WorkFinished)] == [
        WorkOutcome.DONE
    ]


async def test_a_stop_cancels_a_background_subagent_that_outlived_its_run(
    conversations_collection: ConversationOwners,
    log: ConversationLogStore,
) -> None:
    user_id = await conversations_collection.own(str(ObjectId()))
    conversation_id = await _chat(user_id, _turn("research it"))
    stream_id = f"subagent_{uuid4().hex}"
    subagent = RunningSubagent(
        subagent_id="sa-1",
        subagent_thread_id=f"thread-{uuid4().hex}",
        integration_id="notion",
        agent_name="notion",
        task_summary="research it",
        started_at=datetime.now(UTC).isoformat(),
        stream_id=stream_id,
        dispatched_by="executor-stream-that-ended",
    )
    assert await RunningSubagents(conversation_id).claim(subagent)
    assert await open_folded_stream(stream_id, conversation_id=conversation_id, user_id=user_id)

    await record_user_stop(conversation_id, user_id, "stop-1")
    effects = runtime_ports().effects
    assert isinstance(effects, RecordingEffects)
    [cancel] = [call.argument for call in effects.calls if call.name == "cancel_work"]
    assert isinstance(cancel, tuple)
    cancelled = await cancel_named_work(conversation_id, user_id, cancel, approval_ids=())

    assert cancelled.subagent_ids == ["sa-1"]
    assert await stop_requested(stream_id)


async def test_a_stop_mid_work_stops_the_running_work_and_the_screen_shows_it_cancelled(
    conversations_collection: ConversationOwners,
    log: ConversationLogStore,
) -> None:
    user_id = await conversations_collection.own(str(ObjectId()))
    conversation_id = await _chat(user_id, _turn("research it"))
    stream_id = f"subagent_{uuid4().hex}"
    assert await RunningSubagents(conversation_id).claim(
        RunningSubagent(
            subagent_id="sa-1",
            subagent_thread_id=f"thread-{uuid4().hex}",
            integration_id="notion",
            agent_name="notion",
            task_summary="research it",
            started_at=datetime.now(UTC).isoformat(),
            stream_id=stream_id,
        )
    )
    assert await open_folded_stream(stream_id, conversation_id=conversation_id, user_id=user_id)
    steps = 0

    async def run() -> None:
        nonlocal steps
        while not await stop_requested(stream_id):
            steps += 1
            await asyncio.sleep(0.01)
        await close_folded_stream(stream_id, conversation_id=conversation_id, user_id=user_id)

    running = asyncio.create_task(run())
    await asyncio.sleep(0.05)
    await record_user_stop(conversation_id, user_id, "stop-1")
    effects = runtime_ports().effects
    assert isinstance(effects, RecordingEffects)
    [cancel] = [call.argument for call in effects.calls if call.name == "cancel_work"]
    assert isinstance(cancel, tuple)
    await cancel_named_work(conversation_id, user_id, cancel, approval_ids=())
    async with asyncio.timeout(2):
        await running

    assert steps > 0
    entries = await conversation_log_repository.read_log(conversation_id, user_id=user_id)
    [work] = [
        item
        for item in project_screen(conversation_id, entries or [], FILE_LINKS)
        if isinstance(item, WorkItem)
    ]
    assert work.status is WorkStatus.CANCELLED


@pytest.mark.regression
async def test_a_playbook_replay_in_a_brand_new_workflow_conversation_runs_and_shows_done(
    conversations_collection: ConversationOwners,
    pg_engine: AsyncEngine,
    log: ConversationLogStore,
) -> None:
    """Regression for Sentry GAIA-BACKEND-49K: the replay's WorkStarted failed validation in an empty log."""
    user_id = await conversations_collection.own(str(ObjectId()))
    workflow_id = new_object_id()
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO workflows (id, user_id, title, trigger_type, delivery, created_at)"
                " VALUES (:id, :u, 'Daily agenda', 'manual', 'now', now())"
            ),
            {"id": workflow_id, "u": user_id},
        )
    workflow = Workflow(
        delivery=WorkflowDelivery.NOW,
        id=workflow_id,
        user_id=user_id,
        title="Daily agenda",
        description="Mail the agenda",
        prompt="Mail me today's agenda",
        steps=[WorkflowStep(id="s1", title="Read", description="Read it", category="calendar")],
        trigger_config=TriggerConfig(type=TriggerType.MANUAL, enabled=True),
    )
    playbook = PlaybookDocument(
        playbook_id="pb_1",
        workflow_id=workflow.id or "",
        user_id=user_id,
        workflow_hash=workflow_hash(workflow.prompt, workflow.steps),
        description="Mail the day's agenda",
        steps=[ToolStep(id="events", tool="list_events", args={})],
        result_brief="Say what happened.",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    replayed = PlaybookRunResult(ok=True, text="Agenda sent.")
    registry = ToolRegistry()
    registry.setup()
    with (
        patch("app.workers.tasks.workflow_tasks.run_playbook", AsyncMock(return_value=replayed)),
        patch("app.utils.agent_utils.get_tool_registry", AsyncMock(return_value=registry)),
    ):
        conversation_id, result = await execute_workflow_as_playbook(
            workflow,
            AuthenticatedUser(user_id=user_id, timezone="UTC"),
            {},
            playbook,
            execution_id="exec_1",
        )

    assert result is replayed
    entries = await conversation_log_repository.read_log(conversation_id, user_id=user_id)
    [work] = [
        item
        for item in project_screen(conversation_id, entries or [], FILE_LINKS)
        if isinstance(item, WorkItem)
    ]
    assert work.status is WorkStatus.DONE
    assert (await log.state(conversation_id, user_id)).work == ()


async def _card_status(user_id: str, conversation_id: str) -> object:
    """Read the approval card the screen draws for t1 from the stored log: its status and who decided."""
    entries = await conversation_log_repository.read_log(conversation_id, user_id=user_id)
    [work] = [
        item
        for item in project_screen(conversation_id, entries or [], FILE_LINKS)
        if isinstance(item, WorkItem)
    ]
    [card] = work.approvals
    return card.data.status, card.data.decider


def _ended(outcome: ApprovalOutcome, decider: ApprovalDecider | None = None) -> ApprovalDecided:
    return ApprovalDecided(
        id="approval:ap1:decided", approval_id="ap1", outcome=outcome, decider=decider
    )


@pytest.mark.parametrize(
    ("ending", "label"),
    [
        (_ended(ApprovalOutcome.APPROVED, ApprovalDecider.USER), ("approved", "user")),
        (_ended(ApprovalOutcome.APPROVED, ApprovalDecider.AUTO), ("approved", "auto")),
        (_ended(ApprovalOutcome.DENIED, ApprovalDecider.USER), ("denied", "user")),
        (_ended(ApprovalOutcome.EXPIRED), ("expired", None)),
        (_ended(ApprovalOutcome.CANCELLED), ("cancelled", None)),
        (_ended(ApprovalOutcome.WITHDRAWN), ("withdrawn", None)),
        (finished("work:t1:finished", "t1", WorkOutcome.CANCELLED), ("cancelled", None)),
    ],
)
async def test_an_approval_cards_outcome_follows_the_log(
    conversations_collection: ConversationOwners,
    log: ConversationLogStore,
    ending: Entry,
    label: tuple[str, str | None],
) -> None:
    user_id = await conversations_collection.own(str(ObjectId()))
    work: list[Entry] = [started("work:t1", "t1", 1), asked("approval:ap1", "t1", "ap1")]
    turn = _turn("send the mail")
    conversation_id = await _chat(user_id, [turn[0], *work, *turn[1:]])

    assert await _card_status(user_id, conversation_id) == ("waiting", None)
    await log.append(conversation_id, user_id, ending)
    assert await _card_status(user_id, conversation_id) == label


def _follow_ups(item: ScreenItem) -> tuple[str, ...]:
    return item.follow_up_actions if isinstance(item, ReplyItem | NoticeItem) else ()
