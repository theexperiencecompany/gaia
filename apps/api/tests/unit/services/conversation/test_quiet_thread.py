"""What a comms thread sheds once its prompt cache has expired."""

from datetime import UTC, datetime, timedelta

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
)
import pytest

from app.agents.context.slots import DYNAMIC_CONTEXT_MARKER, MEMORY_RECALL_MARKER, mark
from app.agents.prompts.comms_prompts import tracked_todo_delivery_note
from app.constants.agents import AgentTag, wrap_agent_payload
from app.constants.chat import ConversationSource
from app.constants.llm_ledger import PROMPT_CACHE_LIFETIME_SECONDS
from app.models.conversation_log_models import UserMessage
from app.services.conversation.comms_input import entry_messages
from app.services.conversation.quiet_thread import cache_expired, spent_notes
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


def test_only_earlier_recall_notes_go_and_everything_said_stays() -> None:
    thread: list[AnyMessage] = [
        SystemMessage(content="STATIC", id="static"),
        mark(SystemMessage(content="SETTINGS", id="dynamic"), DYNAMIC_CONTEXT_MARKER),
        _recall(None),
        _recall("again"),
        _recall("old"),
        HumanMessage(content="hi", id="log:u1"),
        AIMessage(content="hello", id="reply"),
    ]
    update = spent_notes(thread, [_recall("again")])
    assert update == [RemoveMessage(id="old")]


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
