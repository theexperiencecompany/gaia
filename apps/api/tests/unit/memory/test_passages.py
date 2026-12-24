"""How a conversation's log is cut into searchable passages."""

from datetime import UTC, datetime, timedelta

import pytest

from app.constants.chat import ConversationSource
from app.constants.memory import (
    FORGET_MEMORY_TOOL,
    PASSAGE_MAX_CHARS,
    PASSAGE_OPENING_CHARS,
    PASSAGE_OVERLAP_CHARS,
    PASSAGES_PER_EXCHANGE,
    SAID_MAX_CHARS,
    SENTENCE_MAX_CHARS,
    SENTENCE_MIN_CHARS,
    SENTENCES_PER_MESSAGE,
    PassageKind,
)
from app.memory.passages import passages
from app.models.conversation_log_models import Entry, LoggedEntry, Notice, Reply, UserMessage

AT = datetime(2026, 12, 1, tzinfo=UTC)
SAID, SENTENCE, EXCHANGE = PassageKind.SAID, PassageKind.SENTENCE, PassageKind.EXCHANGE


def user(text: str) -> UserMessage:
    return UserMessage(id="u", text=text, surface=ConversationSource.WEB)


def gaia(text: str) -> Reply:
    return Reply(id="r", reply_id="r", attempt_id="a", text=text)


def cut(*entries: Entry, first: int = 1) -> list[tuple[int, PassageKind, int, str]]:
    logged = [LoggedEntry(seq=first + i, at=AT, entry=entry) for i, entry in enumerate(entries)]
    return [(found.seq, found.kind, found.part, found.content) for found in passages(logged)]


@pytest.mark.unit
class TestPassages:
    def test_each_passage_carries_when_its_message_was_said(self) -> None:
        told = "I moved to Goa in the middle of last month. Now I need to find a good dentist."
        logged = [
            LoggedEntry(seq=1, at=AT, entry=user(told)),
            LoggedEntry(seq=2, at=AT + timedelta(minutes=5), entry=gaia("Noted")),
        ]

        assert {(found.kind, found.at) for found in passages(logged)} == {
            (SAID, AT),
            (SENTENCE, AT),
            (EXCHANGE, AT),
        }

    @pytest.mark.parametrize(("extra", "kept"), [(0, [SAID]), (1, [SAID, EXCHANGE])])
    def test_a_message_too_long_to_keep_alone_is_also_kept_whole(
        self, extra: int, kept: list[PassageKind]
    ) -> None:
        assert [found[1] for found in cut(user("x" * (SAID_MAX_CHARS + extra)))] == kept

    def test_an_exchange_is_kept_whole_and_its_message_alone(self) -> None:
        assert cut(user("which hotel?"), gaia("Casa Balthazar"), user("thanks")) == [
            (1, SAID, 0, "which hotel?"),
            (1, EXCHANGE, 0, "user: which hotel?\ngaia: Casa Balthazar"),
            (3, SAID, 0, "thanks"),
        ]

    def test_everything_gaia_says_until_the_next_message_belongs_to_the_exchange(self) -> None:
        notice = Notice(id="n", text="Booked.", origin="work")

        assert cut(user("book it"), gaia("On it"), notice)[1][3] == (
            "user: book it\ngaia: On it\ngaia: Booked."
        )

    @staticmethod
    def _sentences(text: str) -> list[str]:
        return [found[3] for found in cut(user(text)) if found[1] is SENTENCE]

    def test_what_a_message_states_beside_its_question_is_kept_too(self) -> None:
        text = (
            "Can you suggest a few courses on social media advertising for me? "
            "By the way, I met Emma over lunch today, she is a freelance writer."
        )

        assert cut(user(text)) == [
            (1, SAID, 0, text),
            (1, SENTENCE, 0, "By the way, I met Emma over lunch today, she is a freelance writer."),
        ]

    def test_a_short_sentence_is_joined_to_the_next(self) -> None:
        told = "We are staying in one of the hotels near the old harbour."

        assert self._sentences(f"Hey! Quick one. {told} {told}") == [
            f"Hey! Quick one. {told}",
            told,
        ]

    def test_a_sentence_just_long_enough_stands_alone(self) -> None:
        enough = "x" * (SENTENCE_MIN_CHARS - 1) + "."

        assert self._sentences(f"{enough} {enough}") == [enough, enough]

    def test_a_message_of_one_sentence_is_kept_once(self) -> None:
        assert (
            self._sentences("My flight on version 3.5 of the app leaves at 9.30 from gate 4") == []
        )

    def test_sentences_end_where_the_script_ends_them(self) -> None:
        assert self._sentences("我昨天搬到了里斯本" * 5 + "。" + "推荐一家餐厅" * 7 + "。") == [
            "我昨天搬到了里斯本" * 5 + "。",
            "推荐一家餐厅" * 7 + "。",
        ]

    def test_a_pasted_document_is_cut_into_no_more_than_its_share(self) -> None:
        line = "x" * (SENTENCE_MAX_CHARS + 1)

        found = self._sentences("\n".join([line] * (SENTENCES_PER_MESSAGE + 1)))

        assert found == ["x" * SENTENCE_MAX_CHARS] * SENTENCES_PER_MESSAGE

    def test_a_request_to_forget_is_not_kept(self) -> None:
        """The request repeats the fact: "forget that I'm allergic to peanuts"."""
        forgot = Reply(
            id="r",
            reply_id="r",
            attempt_id="a",
            text="Done, it's gone.",
            tool_data=(
                {"tool_name": "tool_calls_data", "data": {"tool_name": FORGET_MEMORY_TOOL}},
            ),
        )
        searched = Reply(
            id="r",
            reply_id="r",
            attempt_id="a",
            text="Yes",
            tool_data=({"tool_name": "tool_calls_data", "data": {"tool_name": "search_memory"}},),
        )

        kept = cut(user("forget my allergy"), forgot, user("did I say?"), searched)

        assert [found[3] for found in kept] == ["did I say?", "user: did I say?\ngaia: Yes"]

    def test_what_gaia_says_unprompted_is_found_but_never_as_said_by_the_user(self) -> None:
        assert cut(gaia("Good morning")) == [(1, EXCHANGE, 0, "gaia: Good morning")]

    def test_a_message_with_no_words_opens_nothing(self) -> None:
        assert cut(user("hi"), user("  "), gaia("hello"), first=5) == [
            (5, SAID, 0, "hi"),
            (5, EXCHANGE, 0, "user: hi\ngaia: hello"),
        ]

    def test_a_long_reply_is_cut_into_windows_that_repeat_what_they_answer(self) -> None:
        reply = "x" * (2 * PASSAGE_MAX_CHARS)
        text = f"user: list them\ngaia: {reply}"
        step = PASSAGE_MAX_CHARS - PASSAGE_OVERLAP_CHARS

        windows = [
            found[3] for found in cut(user("list them"), gaia(reply)) if found[1] is EXCHANGE
        ]

        assert windows == [
            text[:PASSAGE_MAX_CHARS],
            f"user: list them\n...\n{text[step : step + PASSAGE_MAX_CHARS]}",
            f"user: list them\n...\n{text[2 * step : 2 * step + PASSAGE_MAX_CHARS]}",
        ]

    def test_no_window_is_only_the_overlap_of_the_one_before(self) -> None:
        fits = "x" * (PASSAGE_MAX_CHARS - len("gaia: "))

        assert len(cut(gaia(fits))) == 1
        assert len(cut(gaia(fits + "y"))) == 2

    def test_a_pasted_document_is_said_in_part_and_whole_in_the_exchange(self) -> None:
        pasted = "word " * 1_000
        found = cut(user(pasted))

        assert found[0] == (1, SAID, 0, pasted[:SAID_MAX_CHARS])
        assert [kind for _, kind, _, _ in found[1:]] == [EXCHANGE] * 4
        assert found[2][3].startswith(f"user: {pasted}"[:PASSAGE_OPENING_CHARS] + "\n...\n")

    def test_a_pasted_book_stops_at_the_cap(self) -> None:
        found = cut(user("x" * PASSAGE_MAX_CHARS * (PASSAGES_PER_EXCHANGE + 50)))

        assert len(found) == 1 + PASSAGES_PER_EXCHANGE
