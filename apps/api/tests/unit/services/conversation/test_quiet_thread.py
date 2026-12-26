"""What a comms thread sheds once its prompt cache has expired."""

from datetime import UTC, datetime, timedelta

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolMessage,
)
import pytest

from app.agents.context.slots import (
    APP_GUIDE_MARKER,
    DYNAMIC_CONTEXT_MARKER,
    MEMORY_RECALL_MARKER,
    PRESENCE_NOTE_MARKER,
    SECTION_DEDUPE_MARKER,
    TIME_CONTEXT_MARKER,
    mark,
)
from app.agents.core.subagents.integration_activation import still_active
from app.agents.prompts.comms_prompts import tracked_todo_delivery_note
from app.agents.workspace.offload import mark_offload
from app.constants.agents import AgentTag, wrap_agent_payload
from app.constants.chat import ConversationSource
from app.constants.execute import ACTIVATE_INTEGRATION_TOOL_NAME
from app.constants.llm_ledger import PROMPT_CACHE_LIFETIME_SECONDS
from app.models.conversation_log_models import UserMessage
from app.services.conversation.comms_input import entry_messages
from app.services.conversation.quiet_thread import (
    EXECUTOR_COLD_TOOL_HEAD_CHARS,
    EXECUTOR_COLD_TOOL_MAX_CHARS,
    EXECUTOR_COLD_TRIM_MARKER,
    cache_expired,
    spent_notes,
    stale_executor_history,
)
from tests.unit.services.conversation.log_helpers import logged

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
LIFETIME = timedelta(seconds=PROMPT_CACHE_LIFETIME_SECONDS)


@pytest.mark.parametrize(
    ("written_at", "expired"),
    [
        (None, False),
        ((NOW - LIFETIME).isoformat(), False),
        ((NOW - LIFETIME - timedelta(seconds=1)).isoformat(), True),
    ],
)
def test_a_thread_expires_only_past_the_cache_lifetime(
    written_at: str | None, expired: bool
) -> None:
    assert cache_expired(written_at, NOW) is expired


def _recall(message_id: str | None) -> SystemMessage:
    return mark(SystemMessage(content="KNOWN FACTS", id=message_id), MEMORY_RECALL_MARKER)


def _memory_core(message_id: str | None) -> SystemMessage:
    return mark(SystemMessage(content="CORE MEMORY", id=message_id), SECTION_DEDUPE_MARKER)


def test_only_earlier_recall_notes_go_and_everything_said_stays() -> None:
    thread: list[AnyMessage] = [
        SystemMessage(content="STATIC", id="static"),
        mark(SystemMessage(content="SETTINGS", id="dynamic"), DYNAMIC_CONTEXT_MARKER),
        _recall(None),
        _recall("again"),
        _recall("old"),
        _memory_core("old-core"),
        mark(HumanMessage(content="now on telegram", id="old-presence"), PRESENCE_NOTE_MARKER),
        mark(HumanMessage(content="t1", id="old-time"), TIME_CONTEXT_MARKER),
        mark(HumanMessage(content="t2", id="new-time"), TIME_CONTEXT_MARKER),
        HumanMessage(content="hi", id="log:u1"),
        AIMessage(content="hello", id="reply"),
    ]
    update = spent_notes(thread, [_recall("again")])
    assert update == [
        RemoveMessage(id="old"),
        RemoveMessage(id="old-core"),
        RemoveMessage(id="old-presence"),
        RemoveMessage(id="old-time"),
    ]


def _report(message_id: str) -> HumanMessage:
    instructions = tracked_todo_delivery_note(
        "Water bill", "Tell me every time.", None, runs_once=False, run_history=[]
    )
    return HumanMessage(
        content=f"[Background work finished: The bill is $40.\n\n{instructions}]",
        id=message_id,
        additional_kwargs={"log_seq": 4},
    )


def test_a_reported_result_keeps_its_facts_and_loses_how_to_deliver_them() -> None:
    [cut] = spent_notes([_report("log:w1"), _report("log:w2")], [_report("log:w2")])
    assert cut.id == "log:w1"
    assert cut.content == "[Background work finished: The bill is $40.\n]"
    assert cut.additional_kwargs == {"log_seq": 4}


def test_text_between_two_instruction_blocks_and_other_tags_stay() -> None:
    how = wrap_agent_payload(AgentTag.DELIVERY_INSTRUCTIONS, "one line")
    result = wrap_agent_payload(AgentTag.SUBAGENT_RESULT, "3 mails")
    [cut] = spent_notes([HumanMessage(content=f"A {how}B {result}{how}C", id="m")], [])
    assert cut.content == f"A\nB {result.rstrip()}\nC"


def test_a_tag_the_user_typed_stays_in_their_message() -> None:
    """The log still showed their words whole while the model answered from the cut copy."""
    how = wrap_agent_payload(AgentTag.DELIVERY_INSTRUCTIONS, "one line")
    said = UserMessage(id="u1", text=f"what does {how} mean?", surface=ConversationSource.WEB)
    assert spent_notes(entry_messages(logged(7, said)), []) == []


def test_what_gaia_itself_wrote_is_never_edited() -> None:
    how = wrap_agent_payload(AgentTag.DELIVERY_INSTRUCTIONS, "one line")
    assert spent_notes([AIMessage(content=how, id="reply")], []) == []


def test_executor_cold_wake_drops_recall_and_trims_only_large_settled_tools() -> None:
    big = "x" * (EXECUTOR_COLD_TOOL_MAX_CHARS + 500)
    big_offloaded = "y" * (EXECUTOR_COLD_TOOL_MAX_CHARS + 400)
    offload_kwargs = mark_offload(
        {},
        {
            "path": "/workspace/sessions/c1/tool_outputs/exec.json",
            "bytes": len(big_offloaded),
            "fmt": "json",
            "producer": "execute",
            "records": 20,
        },
    )
    activation = ToolMessage(
        content="a" * (EXECUTOR_COLD_TOOL_MAX_CHARS + 600),
        tool_call_id="c-act",
        name=ACTIVATE_INTEGRATION_TOOL_NAME,
        id="t-act",
        artifact={"activated_integration": "gmail"},
    )
    thread: list[AnyMessage] = [
        SystemMessage(content="STATIC", id="sys"),
        mark(SystemMessage(content="GUIDE", id="guide"), APP_GUIDE_MARKER),
        mark(SystemMessage(content="DYNAMIC", id="dyn"), DYNAMIC_CONTEXT_MARKER),
        _recall("old-recall"),
        _memory_core("old-core"),
        _recall(None),
        HumanMessage(content="find it", id="h1"),
        AIMessage(content="working", id="a1"),
        activation,
        ToolMessage(content=big, tool_call_id="c-ret", name="retrieve_tools", id="t-ret"),
        ToolMessage(content=big, tool_call_id="c-fin", name="finish_task", id="t-fin"),
        ToolMessage(content=big, tool_call_id="c-ask", name="ask_user", id="t-ask"),
        ToolMessage(
            content=big,
            tool_call_id="c-custom-act",
            name="custom_loader",
            id="t-custom-act",
            artifact={"activated_integration": "notion"},
        ),
        ToolMessage(content="short", tool_call_id="c-short", name="read", id="t-short"),
        ToolMessage(
            content=[{"type": "text", "text": big}],
            tool_call_id="c-mm",
            name="read",
            id="t-mm",
        ),
        ToolMessage(content=big, tool_call_id="c-read", name="read", id="t-read"),
        ToolMessage(
            content=big_offloaded,
            tool_call_id="c-exec",
            name="execute",
            id="t-exec",
            additional_kwargs=offload_kwargs,
        ),
        ToolMessage(content=big, tool_call_id="c-noid", name="read", id=None),
    ]

    updates = stale_executor_history(thread)

    assert [u.id for u in updates] == ["old-recall", "old-core", "t-read", "t-exec"]
    assert updates[0] == RemoveMessage(id="old-recall")
    assert updates[1] == RemoveMessage(id="old-core")
    trimmed_read = updates[2]
    assert isinstance(trimmed_read, ToolMessage)
    assert isinstance(trimmed_read.content, str)
    assert trimmed_read.content.startswith("x" * EXECUTOR_COLD_TOOL_HEAD_CHARS)
    assert EXECUTOR_COLD_TRIM_MARKER in trimmed_read.content
    assert "re-run or re-read" in trimmed_read.content
    assert trimmed_read.tool_call_id == "c-read"

    trimmed_exec = updates[3]
    assert isinstance(trimmed_exec, ToolMessage)
    assert isinstance(trimmed_exec.content, str)
    assert "/workspace/sessions/c1/tool_outputs/exec.json" in trimmed_exec.content
    assert trimmed_exec.additional_kwargs == offload_kwargs

    # Preserves still_active() and is idempotent on already-trimmed messages.
    assert still_active([activation], "gmail")
    assert stale_executor_history([trimmed_read, trimmed_exec]) == []
