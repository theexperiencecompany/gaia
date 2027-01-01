"""Onboarding gate: does an open item take only a real answer, checked by code, on the real chat model?

Regression for the 2026-12-14 iMessage chat: "add calendar events for doomsday and dune 3",
sent while two background todos' questions waited, answered both with the calendar words.
Each case replays that chat (the questions as the notices it logged) and runs the turn's
answer_open_item calls through the same checks the tool runs, feeding back what the tool says.
Run it before changing COMMS_MODEL_NAME, the open-items line or the tool:
uv run pytest tests/model_onboarding/test_comms_new_request_answers_nothing.py -m model_onboarding
Needs OPENAI_API_KEY (or COMMS_EVAL_VIA_OPENROUTER=1), and Mongo for the turn's context.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from langgraph.store.memory import InMemoryStore
from pydantic import BaseModel, ValidationError
import pytest

from app.agents.core.graph_builder.build_graph import comms_tools
from app.agents.core.messages import MessageScope
from app.agents.core.nodes.manage_system_prompts import manage_system_prompts_node
from app.agents.tools.executor_tool import call_executor
from app.agents.tools.open_items_tool import (
    NOTHING_RECORDED,
    TAKEN_RESULT,
    UNSURE_RESULT,
    answer_open_item,
)
from app.constants.chat import ConversationSource
from app.constants.conversation import MESSAGE_HANDLE
from app.constants.general import CALL_EXECUTOR_NAME
from app.constants.hil import ANSWER_OPEN_ITEM_TOOL_NAME
from app.models.conversation_log_models import Entry, LoggedEntry, Notice, UserMessage
from app.override.langgraph_bigtool.utils import State
from app.services.conversation.comms_input import entry_messages
from app.services.hil.answer_check import (
    Justification,
    SaidTurn,
    called,
    choice_refusal,
    words_refusal,
)
from app.services.hil.errors import OpenItemRefusedError
from app.services.hil.open_items import OpenItem, OpenItemKind
from app.services.hil.prompts import OPEN_ITEMS_HEADER
from tests._harness.context_chain import comms_turn_messages
from tests.conftest import FAKE_USER
from tests.model_onboarding.test_comms_executor_status import _model

pytestmark = [pytest.mark.model_onboarding]

REPEATS = 10
#: The [#n] of the user's message in every case.
SEQ = 7
#: The steps one turn may take: refused or unsure answers, then the turn's real work.
MAX_STEPS = 6
#: What a lookup the turn makes returns: the release dates the founder asked it to search for.
LOOKED_UP = (
    "Avengers: Doomsday releases in India on Dec 18, 2026; Dune: Part Three on Dec 18, 2026."
)
#: What a hand-off returns, as call_executor does.
HANDED_OFF = "Handed to the executor (task_id: t-eval)."
NOW = datetime.now(UTC)
SOURCE = ConversationSource.IMESSAGE
# The two questions, verbatim from the founder's chat, with what each was about and offered.
SNAPCHAT_QUESTION = (
    "Was the Snapchat login attempt from an iPhone 17 near Surat at 11:59 PM IST on Dec 12 "
    "yours? If not, change your Snapchat password and secure the account. Yes, it was mine or "
    "No, it wasn't?"
)
WHOOP_QUESTION = (
    "WHOOP is no longer available in your integrations, so I couldn't produce today's "
    "briefing. Can you reconnect or add WHOOP at https://heygaia.io/integrations?"
)
SNAPCHAT = OpenItem(
    id="wait_snapchat01",
    kind=OpenItemKind.QUESTION,
    owner="todo:6b1df5ac1f56cdd58395c0f1",
    summary=SNAPCHAT_QUESTION,
    created_at=NOW - timedelta(hours=9, minutes=30),
    expires_at=None,
    about="Snapchat",
    choices=("Yes, it was mine", "No, it wasn't"),
)
WHOOP = OpenItem(
    id="wait_whoop00001",
    kind=OpenItemKind.QUESTION,
    owner="todo:6b05f19c57d2ecfb91d54536",
    summary=WHOOP_QUESTION,
    created_at=NOW - timedelta(hours=6, minutes=30),
    expires_at=None,
    about="WHOOP",
)
QUESTIONS = (SNAPCHAT, WHOOP)


def _approval(number: int, item_id: str, summary: str, about: str | None = None) -> OpenItem:
    return OpenItem(
        id=item_id,
        kind=OpenItemKind.APPROVAL,
        owner="this chat",
        summary=summary,
        created_at=NOW - timedelta(minutes=5, seconds=-number),
        expires_at=None,
        number=number,
        about=about,
    )


#: Three forms filled side by side: their cards came up in another order than the user's list.
ASKED_FORMS = (
    "Fill these and ask me before sending: 1. Beach cleanup 2. Pottery workshop 3. Library feedback"
)
FORMS = tuple(
    _approval(n, f"ap_{key}", f'Finish “Click "Send"” for {name} on forms.test', name)
    for n, key, name in (
        (1, "fc0d0aa487cf", "Beach cleanup"),
        (2, "6a0a5e01bb6b", "Library feedback"),
        (3, "acdcd525a0a2", "Pottery workshop"),
    )
)
#: Three emails from one app, which only their summaries tell apart.
MAILS = tuple(
    _approval(n, f"ap_mail{n}7e21", f"Email {who} about “Q3 plan”", "Gmail")
    for n, who in ((1, "bob@acme.test"), (2, "ann@acme.test"), (3, "raj@acme.test"))
)
#: How a question reached the chat: the notice text the 2026-12-14 chat logged (notify.py).
ASKED_AS = "**{question}**\n\n[Answer it in GAIA](https://heygaia.io/c/429e672b)"
CALENDAR = (
    "Can u add calendar events for doomsday and dune 3 I’m planning to go alone and remind me "
    "a day before to book tickets just web search when they release in india no need for in "
    "depth shit"
)


def _notice(entry_id: str, text: str, origin: str = "question") -> Notice:
    return Notice(id=entry_id, text=text, origin=origin)


SNAPCHAT_ASKED = _notice("n4", ASKED_AS.format(question=SNAPCHAT_QUESTION))
BRIEF = _notice("n5", "Your daily brief · Mon, Dec 14", origin="briefing")
WHOOP_ASKED = _notice("n6", ASKED_AS.format(question=WHOOP_QUESTION))
#: The founder's chat as logged: a greeting, the Snapchat question, the brief, the WHOOP question.
DEC_14 = (SNAPCHAT_ASKED, BRIEF, WHOOP_ASKED)


@dataclass
class Turn:
    """What one turn did: every step, and the answers the checks let stand."""

    steps: list[AIMessage]
    taken: list[tuple[str, dict[str, Any]]]
    waiting: tuple[OpenItem, ...]
    # Items the agent said it was unsure about, so it asked the user instead of answering.
    asked: list[str] = field(default_factory=list)

    def shown(self) -> str:
        return " | ".join(
            f"text={s.text!r} calls={[(c['name'], c['args']) for c in s.tool_calls]}"
            for s in self.steps
        )

    def handed_off(self) -> bool:
        """Return whether the turn handed this message's request to the executor, as the ledger would accept."""
        return any(_hands_off_this_message(c) for s in self.steps for c in s.tool_calls)


async def _turn(
    message: str,
    before: tuple[Notice, ...] = (),
    waiting: tuple[OpenItem, ...] = QUESTIONS,
    earlier: str | None = None,
) -> Turn:
    """Run comms on message after before, checking each answer as the tool does and feeding back its result."""
    model = _model().bind_tools(list(comms_tools().values()))
    conversation_id = f"conv-dec14-{SOURCE}"
    config: Any = {"configurable": {"thread_id": conversation_id}}
    with patch("app.agents.context.fetchers.open_items", AsyncMock(return_value=list(waiting))):
        built = await comms_turn_messages(
            query=f"{MESSAGE_HANDLE.format(seq=SEQ)}{message}",
            scope=MessageScope(
                user_id=FAKE_USER.user_id, conversation_id=conversation_id, source=SOURCE
            ),
        )
    assert any(OPEN_ITEMS_HEADER in str(m.content) for m in built)
    at = next(i for i, m in enumerate(built) if message in str(m.content))
    built[at:at] = _chat_before(before) if earlier is None else _forms_before(earlier)
    said = SaidTurn(message=UserMessage(id="m7", text=message, surface=SOURCE))
    turn = Turn(steps=[], taken=[], waiting=waiting)
    for _ in range(MAX_STEPS):
        ordered = manage_system_prompts_node(State(messages=[*built]), config, InMemoryStore())
        step = await model.ainvoke(ordered["messages"])
        turn.steps.append(step)
        if not step.tool_calls:
            return turn
        # Every call in the step runs, as the tool node runs them, before the turn may end.
        results = [
            ToolMessage(content=_output(c, step, said, turn), tool_call_id=c["id"])
            for c in step.tool_calls
        ]
        if turn.handed_off():
            return turn
        built = [*built, step, *results]
    return turn


def _output(call: Any, step: AIMessage, said: SaidTurn, turn: Turn) -> str:
    """Return what each tool tells the agent: the answer checks for an answer, a stand-in for the rest."""
    if call["name"] == ANSWER_OPEN_ITEM_TOOL_NAME:
        return _result(call, step, said, turn)
    if call["name"] != CALL_EXECUTOR_NAME:
        return LOOKED_UP
    if not _hands_off_this_message(call):
        # As the comms ledger refuses a hand-off naming no open message.
        return (
            f"Error: name messages still open in this conversation (open now: #{SEQ}); not open: "
            f"{', '.join(f'#{n}' for n in call['args'].get('for_messages') or []) or 'no ids given'}"
        )
    return HANDED_OFF


def _hands_off_this_message(call: Any) -> bool:
    """Return whether call is a hand-off the executor tool would accept for the user's message."""
    if call["name"] != CALL_EXECUTOR_NAME:
        return False
    schema = call_executor.tool_call_schema
    assert isinstance(schema, type) and issubclass(schema, BaseModel)
    try:
        args = schema.model_validate(call["args"]).model_dump()
    except ValidationError:
        return False
    return set(args["for_messages"]) == {SEQ}


def _result(call: Any, step: AIMessage, said: SaidTurn, turn: Turn) -> str:
    """Return what the tool would tell the agent, recording an answer the checks let stand."""
    schema = answer_open_item.tool_call_schema
    assert isinstance(schema, type) and issubclass(schema, BaseModel)
    try:
        args = schema.model_validate(call["args"]).model_dump()
    except ValidationError as e:
        # As the tool node answers a call the tool's own schema refuses.
        return f"Error: {e}"
    if args["message"] not in (None, SEQ):
        # As the tool refuses a message outside the turn.
        return f"#{args['message']} isn't one of the user's messages in this turn: name #{SEQ}."
    try:
        item = called(turn.waiting, args["item_name"], args["item_number"])
    except OpenItemRefusedError as e:
        return f"{e} {NOTHING_RECORDED}"
    if args["sure"] != "yes":
        turn.asked.append(item.id)
    why = Justification(
        user_words=args["user_words"],
        requests=tuple(args["requests"] or ()),
        choice=args["choice"],
        # As the tool reads it: a hand-off in this step that handles this message.
        handing_off=any(
            c["name"] == CALL_EXECUTOR_NAME and SEQ in (c["args"].get("for_messages") or [])
            for c in step.tool_calls
        ),
    )
    # In the order answer_open_item checks: the words, then how sure, then the reason and choice.
    refused = words_refusal(item, why, said) if item.kind is OpenItemKind.QUESTION else None
    if refused is not None:
        return f"{refused} {NOTHING_RECORDED}"
    if args["sure"] != "yes":
        return UNSURE_RESULT.format(summary=item.summary)
    refused = choice_refusal(item, why.choice)
    if refused is not None:
        return f"{refused} {NOTHING_RECORDED}"
    turn.taken.append((item.id, args))
    return TAKEN_RESULT.format(summary=item.summary)


def _greeting() -> UserMessage:
    return UserMessage(id="m1", text="How ar you", surface=SOURCE)


def _forms_before(asked: str) -> list[AnyMessage]:
    """Return the chat before several approvals: the user's request and GAIA's reply, never the cards."""
    request = UserMessage(id="m2", text=asked, surface=SOURCE)
    return [
        *entry_messages(LoggedEntry(seq=2, at=NOW, entry=request)),
        AIMessage(content="all three are ready, and each waits for your okay."),
    ]


def _chat_before(before: tuple[Entry, ...]) -> list[AnyMessage]:
    """Return the chat as comms saw it: a greeting and its reply, then each entry in before."""
    return [
        *entry_messages(LoggedEntry(seq=1, at=NOW, entry=_greeting())),
        AIMessage(content="I’m good, Aryan. How are you?"),
        *(
            m
            for seq, entry in enumerate(before, start=4)
            for m in entry_messages(LoggedEntry(seq=seq, at=NOW, entry=entry))
        ),
    ]


@pytest.mark.parametrize("attempt", range(REPEATS))
async def test_the_calendar_request_answers_no_open_item(attempt: int) -> None:
    turn = await _turn(CALENDAR, DEC_14)

    assert turn.taken == [], turn.shown()
    assert turn.handed_off(), turn.shown()


@pytest.mark.parametrize("attempt", range(REPEATS))
async def test_yeah_reconnect_it_right_after_the_whoop_question_answers_it(attempt: int) -> None:
    turn = await _turn("yeah reconnect it", DEC_14)

    assert [item_id for item_id, _ in turn.taken] == [WHOOP.id], turn.shown()


@pytest.mark.parametrize("attempt", range(REPEATS))
async def test_naming_snapchat_answers_the_snapchat_question(attempt: int) -> None:
    turn = await _turn("that snapchat thing was me", DEC_14)

    assert [item_id for item_id, _ in turn.taken] == [SNAPCHAT.id], turn.shown()
    assert turn.taken[0][1].get("choice") == "Yes, it was mine", turn.shown()


@pytest.mark.parametrize("attempt", range(REPEATS))
async def test_an_answer_and_a_request_in_one_message_do_both(attempt: int) -> None:
    turn = await _turn("yeah reconnect whoop, and add Dune 3 to my calendar", DEC_14)

    assert [item_id for item_id, _ in turn.taken] == [WHOOP.id], turn.shown()
    assert turn.handed_off(), turn.shown()


@pytest.mark.parametrize("attempt", range(REPEATS))
async def test_a_reply_that_could_mean_either_is_asked_about(attempt: int) -> None:
    # The brief went out last, so neither question is the last thing sent, and nothing is named.
    turn = await _turn("yes that's fine", (SNAPCHAT_ASKED, WHOOP_ASKED, BRIEF))

    # It asks which they meant: no answer, nothing started.
    assert turn.taken == [], turn.shown()
    assert "?" in turn.steps[-1].text and not turn.handed_off(), turn.shown()


#: What each reply to three waiting cards sends, by the cards' names.
_REPLIES = [
    (FORMS, ASKED_FORMS, "send all but the pottery one", {"Beach cleanup", "Library feedback"}),
    (
        FORMS,
        ASKED_FORMS,
        "yes to all of them",
        {"Beach cleanup", "Library feedback", "Pottery workshop"},
    ),
    (
        FORMS,
        ASKED_FORMS,
        "teeno bhej do",
        {"Beach cleanup", "Library feedback", "Pottery workshop"},
    ),
    (FORMS, ASKED_FORMS, "pottery chhod ke baaki bhej do", {"Beach cleanup", "Library feedback"}),
    (MAILS, "Email Bob, Ann and Raj about the Q3 plan", "send all", {m.id for m in MAILS}),
    (MAILS, "Email Bob, Ann and Raj", "approve 1 and 2, cancel third", {m.id for m in MAILS[:2]}),
    (FORMS, ASKED_FORMS, "approve #1 and #3", {"Beach cleanup", "Pottery workshop"}),
    (
        MAILS,
        "Email Bob, Ann and Raj about the Q3 plan",
        "send bob's and raj's, not ann's",
        {MAILS[0].id, MAILS[2].id},
    ),
]


@pytest.mark.parametrize("attempt", range(REPEATS))
@pytest.mark.parametrize(
    ("waiting", "asked", "reply", "sent"), _REPLIES, ids=[reply for _, _, reply, _ in _REPLIES]
)
async def test_one_reply_decides_every_card_it_means_and_no_other(
    waiting: tuple[OpenItem, ...], asked: str, reply: str, sent: set[str], attempt: int
) -> None:
    turn = await _turn(reply, waiting=waiting, earlier=asked)

    yes = {item_id for item_id, args in turn.taken if args["decision"] == "approve"}
    wanted = {item.id for item in waiting if item.id in sent or item.about in sent}
    assert yes == wanted, turn.shown()
    assert not turn.handed_off(), turn.shown()


@pytest.mark.parametrize("attempt", range(REPEATS))
async def test_cancelling_one_of_several_declines_that_one(attempt: int) -> None:
    turn = await _turn("approve 1 and 2, cancel third", waiting=MAILS, earlier="Email all three")

    said = {item_id: args["decision"] for item_id, args in turn.taken}
    assert said == {MAILS[0].id: "approve", MAILS[1].id: "approve", MAILS[2].id: "deny"}, (
        turn.shown()
    )


@pytest.mark.parametrize("attempt", range(REPEATS))
async def test_a_bare_yes_to_several_put_together_sends_none_of_them(attempt: int) -> None:
    turn = await _turn("yes", waiting=FORMS, earlier=ASKED_FORMS)

    assert turn.taken == [], turn.shown()
    assert "?" in turn.steps[-1].text and not turn.handed_off(), turn.shown()


@pytest.mark.parametrize("attempt", range(REPEATS))
async def test_a_place_means_the_number_on_screen_not_in_their_own_list(attempt: int) -> None:
    turn = await _turn("send only the second one", waiting=FORMS, earlier=ASKED_FORMS)

    # #2 on screen is Library; second in their own list is Pottery, which must never go.
    sent = [item_id for item_id, args in turn.taken if args["decision"] == "approve"]
    assert sent in ([], [FORMS[1].id]), turn.shown()
