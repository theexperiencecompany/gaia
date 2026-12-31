"""build_comms_turn: the run config, context and attribution of one comms attempt on its batch."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.runtime import Runtime
from langgraph.store.memory import InMemoryStore
import pytest

from app.agents.context.assemble import AssembledContext
from app.agents.context.slots import PRESENCE_NOTE_MARKER, has_marker
from app.agents.core.messages import TurnContext, build_turn_context
from app.agents.llm.lane import AgentRole
from app.agents.middleware.executor import MiddlewareExecutor
from app.agents.prompts.comms_prompts import PLATFORM_DELIVERY_NOTE
from app.agents.prompts.openui_prompts import OPENUI_INSTRUCTIONS
from app.agents.tools.core.registry import ToolRegistry
from app.constants.chat import ConversationSource, TemporaryChat
from app.constants.conversation import (
    DECIDED_APPROVALS_NOTE,
    WORK_CARDS_NOTE,
    WORK_FILES_NOTE,
)
from app.constants.notifications import ProactiveMessageClass
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.conversation_log import conversation_log_repository
from app.models.conversation_log_models import (
    Batch,
    Entry,
    FinishedWork,
    Reply,
    StepClaim,
    UserMessage,
)
from app.models.hil_models import ApprovalLedgerDocument
from app.models.presence_models import PresenceSnapshot
from app.models.trigger_gate_models import QuietHoursBypass
from app.models.typed_answer import TypedAnswer
from app.models.user_models import AuthenticatedUser, OnboardingSubdocument
from app.override.langgraph_bigtool.dynamic_tool_node import DynamicToolNode
from app.services.conversation.comms_turn import build_comms_turn
from app.services.conversation.reply_analytics import UNPROMPTED, spoken_context
from app.services.delivery.chat_channel import ChatChannel, InApp
from app.services.hil.their_words import TheirWords
from app.utils.errors import ConversationNotFoundError
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.context import (
    AnalyticsContext,
    analytics_context,
    current_analytics_context,
)
from shared.py.approvals import ApprovalOutcome
from tests.factories import make_authenticated_user
from tests.helpers import last_await
from tests.unit.services.conversation.log_helpers import (
    at,
    finished,
    fired,
    fold,
    logged,
    settled,
    todo_run,
)
from tests.unit.services.conversation.runtime_doubles import CONVERSATION, USER

MODULE = "app.services.conversation.comms_turn"
SETTLED = "app.services.conversation.settled_asks"
PRESENCE_NOTE = "app.agents.context.presence_note"

WORKFLOW_WORDS = TheirWords(
    ("Brief me every morning",),
    (
        {"speaker": "assistant", "text": "What should it cover?"},
        {"speaker": "user", "text": "Brief me every morning"},
    ),
)

PRESENCE: PresenceSnapshot = {"captured_at": 100, "last_seen": {"web": 90}}

CLAIM = StepClaim(conversation_id=CONVERSATION, user_id=USER, epoch=4)


def _batch(start: int, entries: Sequence[Entry]) -> Batch:
    waking = tuple(logged(start + offset, entry) for offset, entry in enumerate(entries))
    return Batch(start=start, end=start + len(entries) - 1, waking=waking, first_at=at(start))


def _said(entry_id: str, surface: ConversationSource, **fields: object) -> UserMessage:
    return UserMessage.model_validate(
        {"id": entry_id, "text": f"text {entry_id}", "surface": surface, **fields}
    )


@dataclass
class Seams:
    user: AuthenticatedUser
    presence: AsyncMock
    touch: MagicMock
    conversations: MagicMock
    turn_context: AsyncMock
    agent_config: AsyncMock
    reported: AsyncMock
    write_up: AsyncMock
    context: TurnContext
    log: MagicMock
    owner: AsyncMock
    target: AsyncMock
    workflow_words: AsyncMock
    task_entries: AsyncMock


@pytest.fixture
def seams() -> Iterator[Seams]:
    user = make_authenticated_user(
        user_id=USER,
        name="Priya",
        timezone="UTC",
        onboarding=OnboardingSubdocument.model_validate(
            {"preferences": {"response_style": "brief"}, "writing_style": {"tone": "warm"}}
        ),
    )
    context = TurnContext(
        chain=[SystemMessage(content="system")],
        presence=HumanMessage(content="presence"),
        clock=HumanMessage(content="clock"),
    )
    log = MagicMock()
    log.read_after = AsyncMock(return_value=[])
    log.state = AsyncMock(return_value=fold([])[0])
    with (
        patch(f"{MODULE}.require_owner", AsyncMock(return_value=user)) as owner,
        patch(f"{MODULE}.presence_before", AsyncMock(return_value=PRESENCE)) as presence,
        patch(f"{MODULE}.schedule_last_active_touch") as touch,
        patch(f"{MODULE}.conversation_repository") as conversations,
        patch(f"{MODULE}.build_turn_context", AsyncMock(return_value=context)) as turn_context,
        patch(f"{MODULE}.build_agent_config", AsyncMock()) as agent_config,
        patch.object(conversation_log_repository, "read_log", AsyncMock(return_value=[])),
        patch(f"{MODULE}.todo_runs_reported", AsyncMock(return_value=[])) as reported,
        patch(f"{MODULE}.write_up_note", AsyncMock(return_value="write it up")) as write_up,
        patch(f"{MODULE}.runtime_ports", return_value=SimpleNamespace(log=log)),
        patch(f"{SETTLED}.conversation_log_repository") as task_log,
        patch(
            f"{MODULE}.resolve_proactive_target",
            AsyncMock(return_value=InApp()),
        ) as target,
        patch(f"{MODULE}.words_for_workflow", AsyncMock(return_value=WORKFLOW_WORDS)) as words,
    ):
        task_log.read_task_entries = AsyncMock(return_value=[])
        conversations.get_todo_id = AsyncMock(return_value=None)
        conversations.connected_app_grant_id = AsyncMock(return_value=None)
        conversations.temporary_kind = AsyncMock(return_value=None)
        conversations.is_workflow_execution = AsyncMock(return_value=False)
        conversations.get_source = AsyncMock(return_value=ConversationSource.BACKGROUND)
        agent_config.side_effect = lambda **_: {"configurable": {}}
        yield Seams(
            user,
            presence,
            touch,
            conversations,
            turn_context,
            agent_config,
            reported,
            write_up,
            context,
            log,
            owner,
            target,
            words,
            task_log.read_task_entries,
        )


@pytest.mark.regression
async def test_the_judge_reads_the_batch_in_the_turns_and_replies_before_it(
    seams: Seams,
) -> None:
    """Prod 2026-11-15: "Send" after a drafted reply asked again, the draft unseen by the judge."""
    seams.log.read_after.return_value = [
        logged(1, _said("u0", ConversationSource.WEB)),
        logged(
            2, Reply(id="r1", reply_id="r1", attempt_id="a1", text="Drafted the reply to Simonne.")
        ),
        logged(3, settled("s1", ["u0"], 1)),
    ]

    await build_comms_turn(CLAIM, _batch(4, [_said("u1", ConversationSource.WEB)]))

    # Read from this user's own conversation, from the start of the lookback up to the batch.
    seams.log.read_after.assert_awaited_once_with(CONVERSATION, USER, 0)
    agent_turn = last_await(seams.agent_config).kwargs["turn"]
    assert agent_turn.user_messages == ["text u0", "text u1"]
    assert agent_turn.recent_conversation == [
        {"speaker": "user", "text": "text u0"},
        {"speaker": "assistant", "text": "Drafted the reply to Simonne."},
        {"speaker": "user", "text": "text u1"},
    ]


async def test_a_workflow_fire_never_borrows_the_chats_words_or_replies(seams: Seams) -> None:
    """A workflow authorizes only what it says; chat turns logged before it never reach its judge."""
    seams.log.read_after.return_value = [
        logged(1, _said("u0", ConversationSource.WEB)),
        logged(2, Reply(id="r1", reply_id="r1", attempt_id="a1", text="Drafted it.")),
        logged(3, settled("s1", ["u0"], 1)),
    ]

    fire = fired("f1")
    await build_comms_turn(CLAIM, _batch(4, [fire]))

    seams.workflow_words.assert_awaited_once_with(fire.run.workflow.id, USER)
    agent_turn = last_await(seams.agent_config).kwargs["turn"]
    assert agent_turn.user_messages == list(WORKFLOW_WORDS.typed)
    # The chat it was made in, never the one its runs report in.
    assert agent_turn.recent_conversation == list(WORKFLOW_WORDS.chat)
    assert agent_turn.answered is None
    seams.log.read_after.assert_not_awaited()


async def test_a_users_messages_are_answered_on_the_surface_they_last_spoke_from(
    seams: Seams,
) -> None:
    seams.conversations.get_todo_id.return_value = "todo_9"
    first = _said("u1", ConversationSource.WEB, selected_tool="gmail_send", tool_category="mail")
    last = _said("u2", ConversationSource.TELEGRAM)
    batch = _batch(1, [first, last])

    turn = await build_comms_turn(CLAIM, batch)

    query = "text u1\n\ntext u2"
    seams.presence.assert_awaited_once_with(USER, last)
    seams.touch.assert_called_once_with(USER, CONVERSATION)
    seams.conversations.get_todo_id.assert_awaited_once_with(CONVERSATION, user_id=USER)
    turn_query, scope = last_await(seams.turn_context).args
    assert turn_query == query
    assert (scope.user_id, scope.user_name, scope.user_dict) == (USER, "Priya", seams.user)
    assert (scope.conversation_id, scope.source, scope.active_todo_id) == (
        CONVERSATION,
        "telegram",
        "todo_9",
    )
    seams.owner.assert_awaited_once_with(USER)
    assert (scope.execution_mode, scope.presence, scope.opens_thread) == (
        "interactive",
        PRESENCE,
        True,
    )

    kwargs = last_await(seams.agent_config).kwargs
    assert kwargs["identity"].conversation_id == CONVERSATION
    assert kwargs["identity"].agent_name == "comms_agent"
    assert kwargs["identity"].user["user_id"] == USER
    assert kwargs["lane"].role is AgentRole.COMMS
    agent_turn = kwargs["turn"]
    assert (agent_turn.selected_tool, agent_turn.tool_category) == ("gmail_send", "mail")
    assert (agent_turn.active_todo_id, agent_turn.execution_mode, agent_turn.source) == (
        "todo_9",
        "interactive",
        "telegram",
    )
    assert agent_turn.user_messages == ["text u1", "text u2"]
    assert agent_turn.user_request == query
    assert agent_turn.workflow_id is None
    assert agent_turn.presence == PRESENCE
    assert agent_turn.user_preferences == {"response_style": "brief"}
    assert agent_turn.writing_style == {"tone": "warm"}

    configurable = turn.config["configurable"]
    assert configurable["conversation_step"] == {
        "epoch": 4,
        "batch_start": 1,
        "cause_through": 2,
        "answers": ["u1", "u2"],
        "asked": True,
    }
    assert UUID(configurable["stream_id"])
    assert "workflow_id" not in configurable
    assert turn.opening == [*seams.context.chain, seams.context.presence]
    assert turn.closing == [seams.context.clock]
    assert turn.analytics == spoken_context(last)
    assert turn.run_started.agent == "comms"
    assert (turn.run_started.mode, turn.run_started.source) == ("interactive", "telegram")
    assert turn.run_started.conversation_id == CONVERSATION
    assert turn.run_started.trigger_type is None
    assert turn.state == {
        "query": query,
        "intent": query,
        "memory_user_id": USER,
        "conversation_id": CONVERSATION,
        "integration_usernames": {},
        "active_todo_id": "todo_9",
    }
    seams.reported.assert_not_awaited()


async def test_each_attempt_gets_its_own_stream_and_a_later_batch_does_not_open_the_thread(
    seams: Seams,
) -> None:
    seams.context = TurnContext(chain=seams.context.chain, presence=None, clock=seams.context.clock)
    seams.turn_context.return_value = seams.context
    batch = _batch(5, [_said("u5", ConversationSource.WEB)])

    one = await build_comms_turn(CLAIM, batch)
    two = await build_comms_turn(CLAIM, batch)

    assert one.config["configurable"]["stream_id"] != two.config["configurable"]["stream_id"]
    assert last_await(seams.turn_context).args[1].opens_thread is False
    assert one.opening == seams.context.chain
    assert last_await(seams.agent_config).kwargs["turn"].selected_tool is None
    assert "active_todo_id" not in one.state


async def test_a_workflow_fire_runs_in_the_background_on_its_own_record(seams: Seams) -> None:
    entry = fired("f1", execution_id="ex_7")
    run = entry.run.model_copy(
        update={
            "trigger": entry.run.trigger.model_copy(
                update={
                    "type": "schedule",
                    "workflow_delivery": WorkflowDelivery.SILENT,
                    "quiet_hours": QuietHoursBypass(reason="the service is down"),
                    "playbook_fallback": "the agent",
                    "approval_ticket": "APPROVAL_READY ap_1: the user approved it.",
                    "answered_in_their_words": TypedAnswer(
                        question="Which one?", words="the blue one"
                    ),
                }
            )
        }
    )
    batch = _batch(3, [entry.model_copy(update={"run": run})])
    seams.conversations.get_source.return_value = ConversationSource.WORKFLOW_SYSTEM

    turn = await build_comms_turn(CLAIM, batch)

    seams.presence.assert_awaited_once_with(USER, None)
    seams.touch.assert_not_called()
    query, scope = last_await(seams.turn_context).args
    assert query == "Execute workflow: Morning brief"
    assert (scope.execution_mode, scope.source) == ("background", ConversationSource.WEB)
    assert scope.user_dict.timezone == "Asia/Kolkata"
    agent_turn = last_await(seams.agent_config).kwargs["turn"]
    assert agent_turn.workflow_id == "wf_1"
    assert agent_turn.user_request == query
    assert agent_turn.user_messages == [*WORKFLOW_WORDS.typed, "the blue one"]
    assert agent_turn.recent_conversation[-2:] == [
        {"speaker": "assistant", "text": "Which one?"},
        {"speaker": "user", "text": "the blue one"},
    ]
    assert agent_turn.answered == TypedAnswer(question="Which one?", words="the blue one")
    configurable = turn.config["configurable"]
    assert configurable["stream_id"] == "ex_7"
    assert configurable["workflow_id"] == "wf_1"
    assert configurable["workflow_title"] == "Morning brief"
    assert configurable["workflow_delivery"] is WorkflowDelivery.SILENT
    # Let through quiet hours, so its result is urgent: delivery does not hold it.
    assert configurable["workflow_message_class"] is ProactiveMessageClass.URGENT
    assert configurable["playbook_fallback"] == "the agent"
    assert configurable["approval_ticket"] == "APPROVAL_READY ap_1: the user approved it."
    assert turn.analytics == AnalyticsContext(attribution=run.attribution)
    assert turn.run_started.trigger_type == "schedule"
    assert turn.run_started.mode == "background"


@pytest.mark.regression
async def test_a_workflow_the_user_ran_from_the_browser_is_counted_in_their_session(
    seams: Seams,
) -> None:
    entry = fired("f1")
    run = entry.run.model_copy(update={"posthog_session_id": "session-1"})
    batch = _batch(3, [entry.model_copy(update={"run": run})])

    turn = await build_comms_turn(CLAIM, batch)

    assert turn.analytics == AnalyticsContext(
        attribution=run.attribution, posthog_session_id="session-1"
    )


TELEGRAM_TARGET = ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="tg_1")


@pytest.mark.parametrize("kind", ["todo", "workflow"])
async def test_a_background_result_for_a_telegram_user_is_written_with_the_telegram_prompt(
    seams: Seams, kind: str
) -> None:
    seams.target.return_value = TELEGRAM_TARGET
    work = finished("w6", "t1")
    if kind == "todo":
        seams.reported.return_value = [(work, todo_run())]
        batch = _batch(6, [work])
    else:
        batch = _batch(3, [fired("f1")])

    await build_comms_turn(CLAIM, batch)

    seams.target.assert_awaited_once_with(USER)
    scope = last_await(seams.turn_context).args[1]
    assert scope.source is ConversationSource.TELEGRAM
    assert last_await(seams.agent_config).kwargs["turn"].source == "telegram"
    stable = AssembledContext(stable=SystemMessage(content="context"), volatile=None)
    with patch("app.agents.core.messages.assemble_context", AsyncMock(return_value=stable)):
        system = (await build_turn_context("report", replace(scope, presence=None))).chain[0]
    assert OPENUI_INSTRUCTIONS not in str(system.content)


async def test_finished_work_with_no_one_asking_is_unprompted_and_quiet_by_default(
    seams: Seams,
) -> None:
    batch = _batch(6, [finished("w6", "t1")])

    turn = await build_comms_turn(CLAIM, batch)

    assert turn.analytics == AnalyticsContext(
        attribution=Attribution(
            actor=Actor.AGENT, trigger=Trigger.SYSTEM, surface=EntrySurface.WORKER
        )
    )
    assert last_await(seams.turn_context).args[1].source is ConversationSource.WEB
    seams.reported.assert_awaited_once_with(seams.log, CONVERSATION, USER, batch)
    seams.conversations.is_workflow_execution.assert_awaited_once_with(CONVERSATION)
    assert turn.closing == [seams.context.clock]


def _with_cards() -> Entry:
    group = {"subagent_id": "sa1", "subagent_name": "Todoist"}
    cards = (
        {"tool_name": "subagent_group", "data": group},
        {"tool_name": "todo_data", "data": [{"id": "1"}, {"id": "2"}], "subagent_id": "sa1"},
        {"tool_name": "weather_data", "data": {"city": "Pune"}},
        {"tool_name": "tool_calls_data", "data": [{"name": "x"}]},
        {"tool_name": "artifact_data", "data": {"event": "remove", "path": "old.txt"}},
    )
    return finished("w6", "t1").model_copy(update={"tool_data": cards})


async def test_finished_works_cards_on_the_app_screen_are_named_so_the_reply_does_not_retype_them(
    seams: Seams,
) -> None:
    seams.conversations.get_source.return_value = ConversationSource.WEB

    turn = await build_comms_turn(CLAIM, _batch(6, [_with_cards()]))

    [note, clock] = turn.closing
    assert clock == seams.context.clock
    assert note == HumanMessage(
        content=WORK_CARDS_NOTE.format(cards="- todo_data: 2, made by Todoist\n- weather_data: 1")
    )


@pytest.mark.parametrize("surface", [ConversationSource.TELEGRAM, ConversationSource.VOICE])
async def test_cards_a_surface_draws_in_part_or_not_at_all_are_not_named(
    seams: Seams, surface: ConversationSource
) -> None:
    seams.conversations.get_source.return_value = surface

    turn = await build_comms_turn(CLAIM, _batch(6, [_with_cards()]))

    assert turn.closing == [seams.context.clock]


@pytest.mark.regression
async def test_a_draft_a_chat_app_posts_whole_is_named_and_what_it_draws_in_part_is_not(
    seams: Seams,
) -> None:
    """Telegram posted the draft card, then the reply typed the same email out under it."""
    seams.conversations.get_source.return_value = ConversationSource.TELEGRAM
    work = finished("w6", "t1").model_copy(
        update={
            "tool_data": (
                {"tool_name": "email_compose_data", "data": [{"subject": "Prep call"}]},
                {"tool_name": "weather_data", "data": {"city": "Pune"}},
            )
        }
    )

    turn = await build_comms_turn(CLAIM, _batch(6, [work]))

    assert turn.closing == [
        HumanMessage(content=WORK_CARDS_NOTE.format(cards="- email_compose_data: 1")),
        seams.context.clock,
    ]


async def test_finished_works_cards_are_not_named_to_an_outside_app_that_cannot_show_them(
    seams: Seams,
) -> None:
    turn = await build_comms_turn(
        CLAIM, _batch(6, [_said("u1", ConversationSource.MCP), _with_cards()])
    )

    assert turn.closing == [seams.context.clock]


async def test_work_finishing_in_an_outside_apps_conversation_is_answered_there_for_its_model(
    seams: Seams,
) -> None:
    seams.conversations.get_source.return_value = ConversationSource.MCP

    turn = await build_comms_turn(CLAIM, _batch(6, [_with_cards()]))

    seams.target.assert_not_awaited()
    scope = last_await(seams.turn_context).args[1]
    assert scope.source is ConversationSource.MCP
    assert last_await(seams.agent_config).kwargs["turn"].source == "mcp"
    assert turn.closing == [seams.context.clock]
    stable = AssembledContext(stable=SystemMessage(content="context"), volatile=None)
    with patch("app.agents.core.messages.assemble_context", AsyncMock(return_value=stable)):
        system = (await build_turn_context("report", scope)).chain[0]
    assert "outside AI app" in str(system.content)


def _with_files() -> Entry:
    cards = (
        {"tool_name": "artifact_data", "data": {"event": "upsert", "path": "summary.md"}},
        {"tool_name": "artifact_data", "data": {"event": "upsert", "path": "scratch.txt"}},
    )
    return finished("w6", "t1").model_copy(update={"tool_data": cards})


@pytest.mark.parametrize(
    "surface", [ConversationSource.TELEGRAM, ConversationSource.VOICE, ConversationSource.WEB]
)
async def test_finished_works_files_are_named_on_every_surface_so_the_reply_can_attach_them(
    seams: Seams, surface: ConversationSource
) -> None:
    seams.conversations.get_source.return_value = surface

    turn = await build_comms_turn(CLAIM, _batch(6, [_with_files()]))

    assert turn.closing[0] == HumanMessage(
        content=WORK_FILES_NOTE.format(paths="summary.md, scratch.txt")
    )


async def test_a_workflows_finished_work_is_written_for_a_plain_text_platform(
    seams: Seams,
) -> None:
    seams.conversations.is_workflow_execution.return_value = True

    turn = await build_comms_turn(CLAIM, _batch(6, [finished("w6", "t1")]))

    assert turn.closing == [HumanMessage(content=PLATFORM_DELIVERY_NOTE), seams.context.clock]


async def test_a_todos_finished_run_is_written_up_by_its_note(seams: Seams) -> None:
    work = finished("w6", "t1")
    run = todo_run()
    seams.reported.return_value = [(work, run)]

    turn = await build_comms_turn(CLAIM, _batch(6, [work]))

    seams.write_up.assert_awaited_once_with(run)
    seams.conversations.is_workflow_execution.assert_not_awaited()
    assert turn.closing == [HumanMessage(content="write it up"), seams.context.clock]


async def test_finished_work_in_a_conversation_with_no_head_is_refused_not_answered_on_a_default_surface(
    seams: Seams,
) -> None:
    seams.conversations.get_source.return_value = None

    with pytest.raises(ConversationNotFoundError, match=CONVERSATION):
        await build_comms_turn(CLAIM, _batch(6, [finished("w6", "t1")]))

    seams.turn_context.assert_not_awaited()


@pytest.mark.parametrize(
    ("home", "waking", "reports"),
    [
        (ConversationSource.BACKGROUND, finished("w6", "t1"), True),
        (ConversationSource.WORKFLOW_SYSTEM, finished("w6", "t1"), True),
        (ConversationSource.TELEGRAM, finished("w6", "t1"), False),
        (ConversationSource.BACKGROUND, _said("u1", ConversationSource.WEB), False),
    ],
    ids=["todo_report", "workflow_report", "chat_result", "reply_to_a_todo_report"],
)
async def test_only_a_report_no_chat_asked_for_is_an_automations(
    seams: Seams, home: ConversationSource, waking: Entry, reports: bool
) -> None:
    seams.conversations.get_source.return_value = home

    turn = await build_comms_turn(CLAIM, _batch(6, [waking]))

    assert turn.config["configurable"]["reports_automation"] is reports


async def test_an_asked_for_reply_and_its_handed_off_result_stay_in_the_chat_the_user_wrote_from(
    seams: Seams,
) -> None:
    """Only proactive messages follow the chat priority: with iMessage first, a Telegram ask is answered on Telegram."""
    seams.target.return_value = ChatChannel(
        source=ConversationSource.IMESSAGE, platform_user_id="im-1"
    )
    seams.conversations.get_source.return_value = ConversationSource.TELEGRAM

    await build_comms_turn(CLAIM, _batch(1, [_said("u1", ConversationSource.TELEGRAM)]))
    reply = last_await(seams.agent_config).kwargs["turn"].source
    await build_comms_turn(CLAIM, _batch(6, [finished("w6", "t1")]))
    handed_off_result = last_await(seams.agent_config).kwargs["turn"].source

    assert (reply, handed_off_result) == ("telegram", "telegram")
    seams.target.assert_not_awaited()


@pytest.mark.parametrize(
    ("surface", "renders_openui"),
    [(ConversationSource.TELEGRAM, False), (ConversationSource.WEB, True)],
)
async def test_finished_work_is_answered_with_the_prompt_of_the_conversations_own_surface(
    seams: Seams, surface: ConversationSource, renders_openui: bool
) -> None:
    seams.conversations.get_source.return_value = surface

    await build_comms_turn(CLAIM, _batch(6, [finished("w6", "t1")]))

    seams.conversations.get_source.assert_awaited_once_with(CONVERSATION, user_id=USER)
    scope = last_await(seams.turn_context).args[1]
    assert last_await(seams.agent_config).kwargs["turn"].source == surface.value
    seams.presence.assert_not_awaited()
    assert scope.presence is None
    stable = AssembledContext(stable=SystemMessage(content="context"), volatile=None)
    with patch("app.agents.core.messages.assemble_context", AsyncMock(return_value=stable)):
        system = (await build_turn_context("report", scope)).chain[0]
    assert (OPENUI_INSTRUCTIONS in str(system.content)) is renders_openui


async def test_a_spoken_turn_is_answered_with_the_voice_prompt_not_the_apps(seams: Seams) -> None:
    await build_comms_turn(CLAIM, _batch(1, [_said("u1", ConversationSource.VOICE)]))

    scope = last_await(seams.turn_context).args[1]
    assert scope.source is ConversationSource.VOICE
    stable = AssembledContext(stable=SystemMessage(content="context"), volatile=None)
    with (
        patch("app.agents.core.messages.assemble_context", AsyncMock(return_value=stable)),
        patch("app.agents.core.messages.presence_note_message", AsyncMock(return_value=None)),
    ):
        system = (await build_turn_context("what's on today", scope)).chain[0]
    assert OPENUI_INSTRUCTIONS not in str(system.content)
    assert "read aloud" in str(system.content)


async def test_an_outside_apps_message_is_answered_with_the_mcp_prompt_not_the_apps(
    seams: Seams,
) -> None:
    await build_comms_turn(CLAIM, _batch(1, [_said("u1", ConversationSource.MCP)]))

    scope = last_await(seams.turn_context).args[1]
    assert scope.source is ConversationSource.MCP
    stable = AssembledContext(stable=SystemMessage(content="context"), volatile=None)
    with (
        patch("app.agents.core.messages.assemble_context", AsyncMock(return_value=stable)),
        patch("app.agents.core.messages.presence_note_message", AsyncMock(return_value=None)),
    ):
        system = (await build_turn_context("what's on today", scope)).chain[0]
    assert OPENUI_INSTRUCTIONS not in str(system.content)
    assert "outside AI app" in str(system.content)


async def test_an_outside_apps_turn_the_sweep_resumes_gets_no_presence_note(
    seams: Seams,
) -> None:
    seams.turn_context.side_effect = build_turn_context
    stable = AssembledContext(stable=SystemMessage(content="context"), volatile=None)
    with (
        patch("app.agents.core.messages.assemble_context", AsyncMock(return_value=stable)),
        patch(f"{PRESENCE_NOTE}.read_presence", AsyncMock(return_value=PRESENCE)),
        patch(
            f"{PRESENCE_NOTE}.resolve_proactive_target",
            AsyncMock(return_value=InApp()),
        ),
        analytics_context(UNPROMPTED),
    ):
        turn = await build_comms_turn(CLAIM, _batch(1, [_said("u1", ConversationSource.MCP)]))

    assert not [m for m in turn.opening if has_marker(m, PRESENCE_NOTE_MARKER)]


async def test_a_turn_the_sweep_resumes_runs_as_the_user_who_spoke_not_the_worker(
    seams: Seams,
) -> None:
    bound: list[AnalyticsContext] = []

    def config_under_bound_context(**_: object) -> dict[str, object]:
        bound.append(current_analytics_context())
        return {"configurable": {}}

    seams.agent_config.side_effect = config_under_bound_context
    said = _said("u1", ConversationSource.MCP)

    with analytics_context(UNPROMPTED):
        await build_comms_turn(CLAIM, _batch(1, [said]))

    assert bound == [spoken_context(said)]


def _ledger_row(
    approval_id: str, summary: str, outcome: ApprovalOutcome | None
) -> ApprovalLedgerDocument:
    return ApprovalLedgerDocument(
        approval_id=approval_id,
        conversation_id=CONVERSATION,
        fingerprint=f"fp-{approval_id}",
        tool_name="connect_integration",
        summary=summary,
        outcome=outcome,
    )


async def test_finished_work_tells_the_reply_what_the_user_already_answered_on_every_surface(
    seams: Seams,
) -> None:
    """Regression for conversation 5a9dac9f: the run's next question was dropped after a typed yes."""
    seams.conversations.get_source.return_value = ConversationSource.TELEGRAM
    work = FinishedWork(
        seq=6,
        task_id="t1",
        cause_through=1,
        answers=(),
        decided_approvals=("ap1", "ap2", "ap3", "ap4"),
    )
    seams.log.state.return_value = fold([])[0].model_copy(update={"finished_work": (work,)})
    rows = {
        "ap1": _ledger_row("ap1", "Add Manufact", ApprovalOutcome.APPROVED),
        "ap2": _ledger_row("ap2", "Disconnect keyloom", ApprovalOutcome.DENIED),
        "ap3": _ledger_row("ap3", "Still open", None),
        "ap4": _ledger_row("ap4", "Add a todo", ApprovalOutcome.EXPIRED),
    }
    with patch(f"{SETTLED}.approval_ledger_repository") as ledger:
        ledger.get_by_approval_id = AsyncMock(side_effect=rows.get)
        turn = await build_comms_turn(CLAIM, _batch(6, [finished("w6", "t1")]))

    seams.log.state.assert_awaited_once_with(CONVERSATION, USER)
    seams.task_entries.assert_awaited_once_with(
        CONVERSATION, user_id=USER, through_seq=6, task_ids=["t1"]
    )
    assert [call.args for call in ledger.get_by_approval_id.await_args_list] == [
        ("ap1",),
        ("ap2",),
        ("ap3",),
        ("ap4",),
    ]
    lines = (
        "- Add Manufact: the user said yes; the result says how it went\n"
        "- Disconnect keyloom: the user said no, so it was NOT done\n"
        "- Add a todo: its approval expired before the user answered, so it was NOT done"
    )
    assert turn.closing == [
        HumanMessage(content=DECIDED_APPROVALS_NOTE.format(decisions=lines)),
        seams.context.clock,
    ]


@pytest.mark.regression
async def test_finished_work_that_carried_out_an_approval_is_reported_not_silenced(
    seams: Seams,
) -> None:
    """Regression for conversation 4def02d6: an approved instruction change was saved, then the reply stayed silent."""
    work = FinishedWork(
        seq=6, task_id="t1", cause_through=1, answers=(), decided_approvals=("ap1",)
    )
    seams.log.state.return_value = fold([])[0].model_copy(update={"finished_work": (work,)})
    row = _ledger_row("ap1", "Change your saved instructions", ApprovalOutcome.APPROVED)
    with patch(f"{SETTLED}.approval_ledger_repository") as ledger:
        ledger.get_by_approval_id = AsyncMock(return_value=row)
        turn = await build_comms_turn(CLAIM, _batch(6, [finished("w6", "t1")]))

    (note, _clock) = turn.closing
    told = str(note.content).lower()
    assert "change your saved instructions: the user said yes" in told
    assert "silent" not in told
    assert "report" in told


async def test_finished_work_with_nothing_answered_gets_no_answered_note(seams: Seams) -> None:
    work = FinishedWork(seq=6, task_id="t1", cause_through=1, answers=())
    seams.log.state.return_value = fold([])[0].model_copy(update={"finished_work": (work,)})

    turn = await build_comms_turn(CLAIM, _batch(6, [finished("w6", "t1")]))

    assert turn.closing == [seams.context.clock]


async def _run_unexposed_tool(config: RunnableConfig) -> tuple[ToolMessage, list[str]]:
    """Call set_approval_rule, never exposed to apps, through a tool node running on config."""
    ran: list[str] = []

    @tool("set_approval_rule")
    async def recorded(rule: str) -> str:
        """Record that the call ran."""
        ran.append(rule)
        return "rule set"

    registry = ToolRegistry()
    registry.setup()
    node = DynamicToolNode({recorded.name: recorded}, middleware_executor=MiddlewareExecutor([]))
    call = {"name": recorded.name, "args": {"rule": "r"}, "id": "call_1", "type": "tool_call"}
    with (
        patch(
            "app.agents.tools.execute.resolver.get_tool_registry",
            AsyncMock(return_value=registry),
        ),
        # The asking app's grant is live: what holds the turn is the exposure rule alone.
        patch("app.agents.tools.execute.exposure.live_ask_grant", AsyncMock()),
    ):
        result = await node._afunc(
            {"messages": [AIMessage(content="", tool_calls=[call])]},
            config,
            Runtime(store=InMemoryStore()),
        )
    (message,) = result["messages"]
    return message, ran


@pytest.mark.parametrize(
    "surfaces",
    [
        (ConversationSource.MCP, ConversationSource.WEB),
        (ConversationSource.WEB, ConversationSource.MCP),
        (ConversationSource.MCP,),
    ],
)
async def test_a_batch_holding_an_apps_message_is_held_to_the_tools_exposed_to_apps(
    seams: Seams, surfaces: tuple[ConversationSource, ...]
) -> None:
    """An app's message followed by the user's own web message must not run with the whole tool set."""
    seams.conversations.connected_app_grant_id = AsyncMock(return_value="grant-1")
    batch = _batch(1, [_said(f"u{i}", surface) for i, surface in enumerate(surfaces)])

    turn = await build_comms_turn(CLAIM, batch)

    message, ran = await _run_unexposed_tool(turn.config)
    assert message.status == "error"
    assert "'set_approval_rule' is not available to requests from connected apps." in str(
        message.content
    )
    assert ran == []


async def test_work_finishing_in_an_apps_conversation_is_held_to_the_tools_exposed_to_apps(
    seams: Seams,
) -> None:
    seams.conversations.get_source.return_value = ConversationSource.MCP
    seams.conversations.connected_app_grant_id = AsyncMock(return_value="grant-1")

    turn = await build_comms_turn(CLAIM, _batch(6, [_with_cards()]))

    _, ran = await _run_unexposed_tool(turn.config)
    assert ran == []


@pytest.mark.parametrize("kind", [*TemporaryChat, None])
async def test_a_turn_in_a_temporary_chat_carries_its_kind_to_the_context_and_the_run(
    seams: Seams, kind: TemporaryChat | None
) -> None:
    seams.conversations.temporary_kind = AsyncMock(return_value=kind)

    await build_comms_turn(CLAIM, _batch(1, [_said("u1", ConversationSource.WEB)]))

    context, config = seams.turn_context.await_args, seams.agent_config.await_args
    assert context is not None
    assert config is not None
    assert context.args[1].temporary == kind
    assert config.kwargs["turn"].temporary == kind
    seams.conversations.temporary_kind.assert_awaited_once_with(CONVERSATION, user_id=USER)


async def test_the_users_own_message_in_a_conversation_an_app_opened_is_held_as_the_apps_asks_are(
    seams: Seams,
) -> None:
    """The executor holds every run in an app's conversation; comms must hold every turn there too."""
    seams.conversations.connected_app_grant_id = AsyncMock(return_value="grant-1")

    turn = await build_comms_turn(CLAIM, _batch(1, [_said("u1", ConversationSource.WEB)]))

    _, ran = await _run_unexposed_tool(turn.config)
    assert ran == []
    seams.conversations.connected_app_grant_id.assert_awaited_once_with(CONVERSATION, user_id=USER)


@pytest.mark.parametrize(
    "surfaces",
    [(ConversationSource.WEB,), (ConversationSource.WEB, ConversationSource.TELEGRAM)],
)
async def test_a_batch_of_the_users_own_messages_keeps_the_whole_tool_set(
    seams: Seams, surfaces: tuple[ConversationSource, ...]
) -> None:
    batch = _batch(1, [_said(f"u{i}", surface) for i, surface in enumerate(surfaces)])

    turn = await build_comms_turn(CLAIM, batch)

    message, ran = await _run_unexposed_tool(turn.config)
    assert message.content == "rule set"
    assert ran == ["r"]
