from collections.abc import Iterator

from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.core.comms_ledger import (
    Closing,
    Closure,
    NotOpenError,
    answer_sole,
    attach_files,
    clear_attached,
    close,
    close_ledger,
    drain,
    keep_silent,
    named,
    open_ledger,
    owe,
    owed_results,
    peek_attached,
    still_open,
)

RUN = "comms-ledger-run"
NO_LEDGER: RunnableConfig = {"configurable": {}}


@pytest.fixture
def config() -> Iterator[RunnableConfig]:
    open_ledger(RUN, {1: "m1", 2: "m2"})
    yield {"configurable": {"comms_run": RUN}}
    close_ledger(RUN)


def test_closing_a_ledger_twice_is_harmless(config: RunnableConfig) -> None:
    close_ledger(RUN)
    close_ledger(RUN)
    assert named(config, [1]) is None


def test_messages_handed_mid_run_are_owed_too(config: RunnableConfig) -> None:
    owe(RUN, {3: "m3"})
    assert still_open(RUN) == {1: "m1", 2: "m2", 3: "m3"}


def test_the_sole_open_message_is_answered_by_the_run_ending_on_words(
    config: RunnableConfig,
) -> None:
    close(config, Closing.SILENT, [1])
    drain(RUN)
    assert answer_sole(RUN) is True
    assert drain(RUN) == [Closure(how=Closing.ANSWERED, seqs=(2,))]
    assert still_open(RUN) == {}


def test_words_answer_nothing_when_several_or_none_are_open(config: RunnableConfig) -> None:
    assert answer_sole(RUN) is False
    assert still_open(RUN) == {1: "m1", 2: "m2"}
    close(config, Closing.SILENT, [1, 2])
    drain(RUN)
    assert answer_sole(RUN) is False
    assert drain(RUN) == []


def test_named_returns_the_ids_of_open_messages_without_closing_them(
    config: RunnableConfig,
) -> None:
    assert named(config, [2, 1, 2]) == ("m2", "m1")
    assert still_open(RUN) == {1: "m1", 2: "m2"}
    assert drain(RUN) == []


def test_a_run_with_no_ledger_names_and_closes_nothing() -> None:
    assert named(NO_LEDGER, [1]) is None
    assert close(NO_LEDGER, Closing.ANSWERED, [1]) is None


def test_close_returns_the_ids_and_records_the_closure(config: RunnableConfig) -> None:
    assert close(config, Closing.HANDED, [2, 2]) == ("m2",)
    assert drain(RUN) == [Closure(how=Closing.HANDED, seqs=(2,))]
    assert still_open(RUN) == {1: "m1"}


def test_a_message_closed_earlier_in_the_same_step_can_be_named_again(
    config: RunnableConfig,
) -> None:
    close(config, Closing.REACTED, [1], "👀")
    assert close(config, Closing.HANDED, [1]) == ("m1",)
    assert drain(RUN) == [
        Closure(how=Closing.REACTED, seqs=(1,), emoji="👀", reacted=(1,)),
        Closure(how=Closing.HANDED, seqs=(1,)),
    ]


def test_naming_a_message_not_open_lists_what_is_open_and_closes_nothing(
    config: RunnableConfig,
) -> None:
    with pytest.raises(NotOpenError) as refused:
        close(config, Closing.ANSWERED, [1, 7, 9])
    assert str(refused.value) == (
        "name messages still open in this conversation (open now: #1, #2); not open: #7, #9"
    )
    assert still_open(RUN) == {1: "m1", 2: "m2"}
    assert drain(RUN) == []


def test_naming_no_message_is_refused_even_with_nothing_open(config: RunnableConfig) -> None:
    close(config, Closing.SILENT, [1, 2])
    drain(RUN)
    with pytest.raises(NotOpenError) as refused:
        named(config, [])
    assert str(refused.value) == (
        "name messages still open in this conversation (open now: none); not open: no ids given"
    )


@pytest.mark.regression
def test_a_run_given_no_message_names_and_closes_nothing() -> None:
    """A workflow fire's turn: its hand-off names nothing, so its work answers the fire itself."""
    open_ledger("fire-run", {})
    fire: RunnableConfig = {"configurable": {"comms_run": "fire-run"}}
    try:
        assert named(fire, []) is None
        assert close(fire, Closing.HANDED, []) is None
        assert drain("fire-run") == []
    finally:
        close_ledger("fire-run")


def test_attached_paths_stay_until_cleared_in_order_without_repeats(
    config: RunnableConfig,
) -> None:
    attach_files(config, ["a.pdf", "b.png"])
    attach_files(config, ["a.pdf"])

    assert peek_attached(RUN) == ("a.pdf", "b.png")
    assert peek_attached(RUN) == ("a.pdf", "b.png")
    clear_attached(RUN)
    assert peek_attached(RUN) == ()


def test_taking_attachments_from_a_closed_ledger_yields_none() -> None:
    assert peek_attached("never-opened") == ()


def test_attaching_with_no_ledger_is_refused(config: RunnableConfig) -> None:
    with pytest.raises(NotOpenError, match="^there is no reply to attach files to in this run$"):
        attach_files(NO_LEDGER, ["a.pdf"])


def test_a_run_given_no_message_still_carries_the_files_its_reply_attaches() -> None:
    open_ledger("work-result-run", {})
    try:
        attach_files({"configurable": {"comms_run": "work-result-run"}}, ["report.pdf"])
        assert peek_attached("work-result-run") == ("report.pdf",)
    finally:
        close_ledger("work-result-run")


def test_results_are_owed_until_the_model_keeps_silent_about_them() -> None:
    open_ledger("results-run", {}, [4])
    owe("results-run", {}, [7])
    try:
        assert owed_results("results-run") == {4, 7}
        keep_silent({"configurable": {"comms_run": "results-run"}})
        assert owed_results("results-run") == frozenset()
        owe("results-run", {}, [9])
        assert owed_results("results-run") == {9}
    finally:
        close_ledger("results-run")


def test_keeping_silent_with_no_ledger_is_harmless() -> None:
    keep_silent({"configurable": {}})
