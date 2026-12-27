from collections.abc import Iterator

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolCall, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, ToolException
import pytest

from app.agents.core.comms_ledger import (
    Closing,
    Closure,
    NotOpenError,
    close_ledger,
    drain,
    open_ledger,
    owed_results,
    peek_attached,
    still_open,
)
from app.agents.prompts.comms_prompts import COMMS_AGENT_PROMPT
from app.agents.tools.comms_turn_tools import (
    AnsweredArgs,
    HandedOffArgs,
    ReactArgs,
    answered,
    react,
    reaction_refusal,
    stay_silent,
    turn_ending,
    unanswered_in_words,
)
from app.constants.chat import ConversationSource
from app.constants.comms import ANSWERED_TOOL_NAME, REACT_TOOL_NAME, STAY_SILENT_TOOL_NAME
from app.constants.conversation import LOG_SEQ
from app.constants.general import CALL_EXECUTOR_NAME
from app.constants.reactions import TELEGRAM_REACTION_PALETTE, THANKS_REACTION_EMOJI
from tests.tool_helpers import tool_coroutine

RUN = "comms-turn-tools-run"


@pytest.fixture
def config() -> Iterator[RunnableConfig]:
    open_ledger(RUN, {1: "m1", 2: "m2", 3: "m3"})
    yield {"configurable": {"comms_run": RUN}}
    close_ledger(RUN)


def asked(seq: int) -> HumanMessage:
    return HumanMessage(content=f"question {seq}", additional_kwargs={LOG_SEQ: seq})


def test_telegram_refuses_an_emoji_outside_its_set_and_lists_the_set_one_by_one() -> None:
    surface: RunnableConfig = {
        "configurable": {"conversation_source": ConversationSource.TELEGRAM.value}
    }
    refusal = reaction_refusal("🔎", surface)
    assert refusal is not None
    _, offered = refusal.split("Pick exactly one of: ")
    assert offered.split(" ") == list(TELEGRAM_REACTION_PALETTE)


def test_telegram_takes_an_emoji_written_with_its_presentation_selector() -> None:
    surface: RunnableConfig = {
        "configurable": {"conversation_source": ConversationSource.TELEGRAM.value}
    }
    assert reaction_refusal("❤️", surface) is None


@pytest.mark.parametrize("source", list(ConversationSource))
def test_the_prompts_thanks_reaction_is_accepted_on_every_surface(
    source: ConversationSource,
) -> None:
    assert f"{REACT_TOOL_NAME} with {THANKS_REACTION_EMOJI}" in COMMS_AGENT_PROMPT
    surface: RunnableConfig = {"configurable": {"conversation_source": source.value}}
    assert reaction_refusal(THANKS_REACTION_EMOJI, surface) is None


async def test_answered_closes_messages_a_reply_written_after_them_answers(
    config: RunnableConfig,
) -> None:
    said = [asked(1), AIMessage(content="36")]
    assert (
        await tool_coroutine(answered, str)(message_ids=[1], config=config, messages=said)
        == "Noted."
    )
    assert drain(RUN) == [Closure(how=Closing.ANSWERED, seqs=(1,))]


async def test_answered_carries_exactly_the_files_the_model_attached(
    config: RunnableConfig,
) -> None:
    said = [asked(1), AIMessage(content="Here is the report.")]

    await tool_coroutine(answered, str)(
        message_ids=[1], attach=["report.pdf"], config=config, messages=said
    )

    assert peek_attached(RUN) == ("report.pdf",)


async def test_a_finished_tasks_result_attaches_files_with_no_message_open() -> None:
    open_ledger("result-run", {})
    config: RunnableConfig = {"configurable": {"comms_run": "result-run"}}
    try:
        await tool_coroutine(answered, str)(
            attach=["summary.md"], config=config, messages=[AIMessage(content="Here it is.")]
        )
        assert peek_attached("result-run") == ("summary.md",)
    finally:
        close_ledger("result-run")


async def test_answered_naming_nothing_and_attaching_nothing_is_refused(
    config: RunnableConfig,
) -> None:
    with pytest.raises(
        ToolException, match=r"^Name the messages you answered, attach files, or both\.$"
    ):
        await tool_coroutine(answered, str)(config=config, messages=[AIMessage(content="x")])


def test_a_call_that_attaches_without_naming_a_message_ends_the_turn() -> None:
    call = ToolCall(name=ANSWERED_TOOL_NAME, args={"attach": ["summary.md"]}, id="1")

    assert turn_ending(AIMessage(content="Here.", tool_calls=[call]), {"configurable": {}}) == (
        AnsweredArgs(attach=["summary.md"])
    )


async def test_answered_without_attach_attaches_nothing(config: RunnableConfig) -> None:
    said = [asked(1), AIMessage(content="36")]

    await tool_coroutine(answered, str)(message_ids=[1], config=config, messages=said)

    assert peek_attached(RUN) == ()


async def test_attaching_in_a_run_with_no_reply_to_carry_it_fails_loud() -> None:
    said = [asked(1), AIMessage(content="36")]
    with pytest.raises(NotOpenError, match="no reply to attach"):
        await tool_coroutine(answered, str)(
            message_ids=[1], attach=["a.pdf"], config={"configurable": {}}, messages=said
        )


async def test_answered_with_no_words_names_every_unanswered_message_and_closes_none(
    config: RunnableConfig,
) -> None:
    said = [AIMessage(content="earlier"), asked(1), asked(2)]
    with pytest.raises(ToolException) as refused:
        await tool_coroutine(answered, str)(message_ids=[1, 2], config=config, messages=said)
    assert str(refused.value) == (
        "Nothing you wrote answers #1, #2 yet. Write the answer in your reply, then name it."
    )
    assert set(still_open(RUN)) == {1, 2, 3}


def test_only_gaias_own_words_after_a_message_answer_it() -> None:
    later_user_text: list[AnyMessage] = [asked(1), HumanMessage(content="also this")]
    wordless_call: list[AnyMessage] = [asked(1), AIMessage(content="")]
    never_given = [AIMessage(content="hi")]
    assert unanswered_in_words(later_user_text, [1]) == [1]
    assert unanswered_in_words(wordless_call, [1]) == [1]
    assert unanswered_in_words(never_given, [9]) == [9]


async def test_react_closes_its_message_with_its_emoji(config: RunnableConfig) -> None:
    assert (
        await tool_coroutine(react, str)(emoji="👀", message_id=2, config=config) == "Reacted 👀."
    )
    assert drain(RUN) == [Closure(how=Closing.REACTED, seqs=(2,), emoji="👀", reacted=(2,))]


async def test_stay_silent_closes_the_messages_it_names(config: RunnableConfig) -> None:
    result = await tool_coroutine(stay_silent, str)(
        reason="nothing new", config=config, message_ids=[1, 3]
    )
    assert result == "Sent nothing."
    assert drain(RUN) == [Closure(how=Closing.SILENT, seqs=(1, 3))]


@pytest.mark.regression
@pytest.mark.parametrize(
    ("closer", "args"),
    [
        (STAY_SILENT_TOOL_NAME, {"reason": "nothing new", "message_ids": [9]}),
        (REACT_TOOL_NAME, {"emoji": "👀", "message_id": 9}),
    ],
)
async def test_naming_a_message_not_open_answers_the_model_instead_of_raising(
    config: RunnableConfig, closer: str, args: dict[str, object]
) -> None:
    """Sentry GAIA-BACKEND-48D: the refusal left the tool as an exception, and every one became a Sentry error."""
    tool = {STAY_SILENT_TOOL_NAME: stay_silent, REACT_TOOL_NAME: react}[closer]
    call = ToolCall(name=closer, args=args, id="call-1", type="tool_call")

    result = await tool.ainvoke(call, config=config)

    assert isinstance(result, ToolMessage)
    assert result.status == "error"
    assert result.content == (
        "name messages still open in this conversation (open now: #1, #2, #3); not open: #9"
    )
    assert set(still_open(RUN)) == {1, 2, 3}


@pytest.mark.parametrize(("closer", "still_owed"), [(stay_silent, False), (answered, True)])
async def test_only_staying_silent_gives_up_on_telling_a_result(
    closer: BaseTool, still_owed: bool
) -> None:
    open_ledger("result-run", {}, [7])
    config: RunnableConfig = {"configurable": {"comms_run": "result-run"}}
    said = [asked(1), AIMessage(content="on it")]
    args: dict[str, object] = (
        {"message_ids": [1], "messages": said} if still_owed else {"reason": "nothing new"}
    )
    try:
        await tool_coroutine(closer, str)(config=config, **args)
        assert bool(owed_results("result-run")) is still_owed
    finally:
        close_ledger("result-run")


def test_a_reaction_beside_answered_decides_how_the_turn_ends() -> None:
    calls = [
        ToolCall(name=ANSWERED_TOOL_NAME, args={"message_ids": [1]}, id="a"),
        ToolCall(name=REACT_TOOL_NAME, args={"emoji": "👍", "message_id": 2}, id="r"),
    ]
    assert turn_ending(AIMessage(content="", tool_calls=calls), {}) == ReactArgs(
        emoji="👍", message_id=2
    )
    assert turn_ending(AIMessage(content="", tool_calls=calls[:1]), {}) == AnsweredArgs(
        message_ids=[1]
    )


def test_an_answered_call_naming_nothing_and_attaching_nothing_is_no_ending() -> None:
    call = ToolCall(name=ANSWERED_TOOL_NAME, args={}, id="1")

    assert turn_ending(AIMessage(content="x", tool_calls=[call]), {"configurable": {}}) is None
    with pytest.raises(
        ValueError, match=r"Value error, name the messages answered, attach files, or both \[type="
    ):
        AnsweredArgs()


def test_an_attachment_only_call_with_null_handles_ends_the_turn() -> None:
    call = ToolCall(
        name=ANSWERED_TOOL_NAME, args={"message_ids": None, "attach": ["summary.md"]}, id="1"
    )

    assert turn_ending(AIMessage(content="Here.", tool_calls=[call]), {"configurable": {}}) == (
        AnsweredArgs(attach=["summary.md"])
    )


def _handoff_call(**overrides: object) -> ToolCall:
    args: dict[str, object] = {
        "task": "Check unread mail from Acme",
        "for_messages": [1],
        "acceptance_criteria": ["Acme mail summarized"],
        "desired_outcome": "Know if Acme needs a reply",
        "time_horizon": "one_shot",
        "integration_ids": ["gmail"],
    }
    args.update(overrides)
    return ToolCall(name=CALL_EXECUTOR_NAME, args=args, id="exec-1")


def test_call_executor_ends_the_turn_and_react_wins_over_it() -> None:
    handoff = _handoff_call()
    assert isinstance(turn_ending(AIMessage(content="", tool_calls=[handoff]), {}), HandedOffArgs)
    paired = [
        handoff,
        ToolCall(name=REACT_TOOL_NAME, args={"emoji": "👍", "message_id": 1}, id="r1"),
    ]
    assert turn_ending(AIMessage(content="", tool_calls=paired), {}) == ReactArgs(
        emoji="👍", message_id=1
    )


def test_call_executor_with_optional_fields_omitted_still_ends_the_turn() -> None:
    slim = ToolCall(
        name=CALL_EXECUTOR_NAME,
        args={"task": "Add milk todo", "ack": "Adding it.", "integration_ids": ["todos"]},
        id="exec-slim",
    )
    ending = turn_ending(AIMessage(content="", tool_calls=[slim]), {})
    assert isinstance(ending, HandedOffArgs)
    assert ending.task == "Add milk todo"
    assert ending.ack == "Adding it."


def test_invalid_or_mixed_call_executor_does_not_end_the_turn() -> None:
    assert turn_ending(AIMessage(content="", tool_calls=[_handoff_call(task="   ")]), {}) is None
    mixed = [
        _handoff_call(),
        ToolCall(name="web_search_tool", args={"query": "x"}, id="ws-1"),
    ]
    assert turn_ending(AIMessage(content="", tool_calls=mixed), {}) is None
