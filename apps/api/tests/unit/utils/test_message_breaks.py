"""Bubble-break sentinel parsing — every spelling the model actually emits."""

from itertools import pairwise
import re

import pytest

from app.constants.notifications import CHAT_CAPTION_MAX_CHARS
from app.utils.message_breaks import (
    _OPEN,
    _SENTINEL_WORD_SEQUENCES,
    MESSAGE_BREAK_SENTINEL_RE,
    PARTIAL_MESSAGE_BREAK_RE,
    _partial_sequence,
    _word_prefixes,
    count_message_breaks,
    is_only_message_breaks,
    normalize_message_breaks,
    shown_so_far,
    split_for_caption,
    split_message_bubbles,
    strip_edge_message_breaks,
    strip_partial_message_break,
)
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER

BR = NEW_MESSAGE_BREAKER
#: The Dec 15 replay's brief as chat sends it, its links as prod mints them: 1,359 chars of bullets.
_DEC_15_BRIEF = (
    "Good morning, Aryan.\n"
    "- [Grafana\u2019s monitoring failure](https://heygaia.link/l/uEm07KovtEk) means it couldn\u2019t"
    " evaluate the Public API availability rule, not that the API is necessarily down; review the alert.\n"
    "- Bing says your crawl setting is limiting crawling and affecting search results, so"
    " [review its crawl-rate alert](https://heygaia.link/l/mxDFEkpIzJo).\n"
    "- Balaji Nelakurthi is waiting to hear whether you\u2019re interested in an AI/backend role;"
    " [reply to Balaji](https://heygaia.link/l/sQtaxn1Nt9a).\n"
    "- Rick Tchuimegni\u2019s \u20ac32.94 GAIA Pro Monthly payment failed for insufficient funds;"
    " [review it](https://heygaia.link/l/n8S9UgdxIYM) and decide whether to follow up. Blacksmith\u2019s"
    " three overdue invoices total $85.99, with a service-pause warning for Dec 18 at 4:30 PM UTC;"
    " [review the invoices](https://heygaia.link/l/Rrh0n3DEFBX).\n"
    "- UptimeRobot\u2019s weekly report puts heygaia.io at 61.898% uptime, with 40 incidents and"
    " 21 days of downtime.\n"
    "- SBI says YONO biometric access was enabled. Snapchat asked you to verify the Surat login"
    " attempt, and I handled that yesterday.\n"
    "- Notion\u2019s Ahmedabad sign-in, the Mintlify invite, PostHog and timing digests, three reply"
    " drafts, and Todoist\u2019s unchecked Y Combinator application came in with nothing to do.\n"
    "- Manufact and Slack weren\u2019t read. Email automation is signed out, so reconnect it in"
    " Settings > Integrations to read it."
)


#: Every non-empty prefix of a spelling's underscore-joined form, e.g. for
#: ("NEW", "MESSAGE") that is "N", "NE", "NEW", "NEW_", "NEW_M", ... "NEW_MESSAGE".
def _spelling_prefixes(words: tuple[str, ...]) -> list[str]:
    spelling = "_".join(words)
    return [spelling[: i + 1] for i in range(len(spelling))]


class TestSentinelPattern:
    @pytest.mark.parametrize(
        "token",
        [
            "<NEW_MESSAGE_BREAK>",
            "<NEW_LINE_BREAK>",
            "< NEW_MESSAGE_BREAK >",
            "<new_message_break>",
            "</NEW_MESSAGE_BREAK>",
            "<NEW_MESSAGE_BREAK/>",
            "[NEW_MESSAGE_BREAK]",
            "[new_line_break]",
            "<NEW MESSAGE BREAK>",
            "<NEW-MESSAGE-BREAK>",
        ],
    )
    def test_matches_every_spelling(self, token: str) -> None:
        assert MESSAGE_BREAK_SENTINEL_RE.fullmatch(token) is not None

    @pytest.mark.parametrize(
        "text",
        ["<NEW_MESSAGE>", "<BREAK>", "<br>", "plain text", "<NEW_MESSAGE_BREA"],
    )
    def test_rejects_non_sentinels(self, text: str) -> None:
        assert MESSAGE_BREAK_SENTINEL_RE.search(text) is None


class TestStripPartialMessageBreak:
    @pytest.mark.parametrize(
        "text",
        ["numbers<NEW_MESSAGE_B", "numbers<NEW_MESSAGE_BREA", "numbers<new_", "numbers<N"],
    )
    def test_strips_trailing_partial(self, text: str) -> None:
        assert strip_partial_message_break(text) == "numbers"

    def test_keeps_complete_sentinel(self) -> None:
        assert strip_partial_message_break("a<NEW_MESSAGE_BREAK>") == "a<NEW_MESSAGE_BREAK>"

    def test_keeps_a_lone_trailing_bracket(self) -> None:
        """A bare < carries no sentinel evidence; eating it would corrupt ordinary text like code ending in <."""
        assert strip_partial_message_break("if a <") == "if a <"

    def test_keeps_unrelated_trailing_tag(self) -> None:
        assert strip_partial_message_break("see <div") == "see <div"


class TestSplitMessageBubbles:
    def test_splits_on_every_variant(self) -> None:
        text = "one<NEW_MESSAGE_BREAK>two[NEW_LINE_BREAK]three</NEW_MESSAGE_BREAK>four"
        assert split_message_bubbles(text) == ["one", "two", "three", "four"]

    def test_drops_empty_and_trims(self) -> None:
        text = "  one  <NEW_MESSAGE_BREAK><NEW_MESSAGE_BREAK>  two \n"
        assert split_message_bubbles(text) == ["one", "two"]

    def test_strips_trailing_partial_token(self) -> None:
        assert split_message_bubbles("your numbers<NEW_MESSAGE_B") == ["your numbers"]

    def test_empty_text_yields_no_bubbles(self) -> None:
        assert split_message_bubbles("") == []
        assert split_message_bubbles("<NEW_MESSAGE_BREAK>") == []

    def test_text_without_sentinel_is_one_bubble(self) -> None:
        assert split_message_bubbles("just one thing") == ["just one thing"]

    def test_a_break_inside_a_code_block_is_a_newline(self) -> None:
        text = (
            "see<NEW_MESSAGE_BREAK>```py\na = 1<NEW_MESSAGE_BREAK>b = 2\n```<NEW_MESSAGE_BREAK>done"
        )
        assert split_message_bubbles(text) == ["see", "```py\na = 1\nb = 2\n```", "done"]

    def test_a_break_inside_an_unclosed_code_block_never_splits(self) -> None:
        assert split_message_bubbles("```\na<NEW_MESSAGE_BREAK>b") == ["```\na\nb"]

    def test_a_break_inside_an_openui_block_is_a_newline(self) -> None:
        text = ":::openui\nCard(a)<NEW_MESSAGE_BREAK>Card(b)\n:::<NEW_MESSAGE_BREAK>after"
        assert split_message_bubbles(text) == [":::openui\nCard(a)\nCard(b)\n:::", "after"]

    def test_a_nested_openui_block_keeps_its_outer_block_whole(self) -> None:
        text = ":::openui\nA\n:::openui\nB<NEW_MESSAGE_BREAK>C\n:::<NEW_MESSAGE_BREAK>after"
        assert split_message_bubbles(text) == [":::openui\nA\n:::openui\nB\nC\n:::", "after"]

    def test_every_code_block_keeps_its_breaks_and_the_text_between_still_splits(self) -> None:
        text = (
            "```a<NEW_MESSAGE_BREAK>b```<NEW_MESSAGE_BREAK>mid<NEW_MESSAGE_BREAK>"
            "```c<NEW_MESSAGE_BREAK>d```<NEW_MESSAGE_BREAK>end"
        )
        assert split_message_bubbles(text) == ["```a\nb```", "mid", "```c\nd```", "end"]

    def test_every_openui_block_keeps_its_breaks_and_the_text_between_still_splits(self) -> None:
        text = (
            ":::openui\nA<NEW_MESSAGE_BREAK>B\n:::<NEW_MESSAGE_BREAK>mid<NEW_MESSAGE_BREAK>"
            ":::openui\nC<NEW_MESSAGE_BREAK>D\n:::<NEW_MESSAGE_BREAK>end"
        )
        assert split_message_bubbles(text) == [
            ":::openui\nA\nB\n:::",
            "mid",
            ":::openui\nC\nD\n:::",
            "end",
        ]

    def test_a_break_inside_an_unclosed_openui_block_never_splits(self) -> None:
        assert split_message_bubbles(":::openui\nA<NEW_MESSAGE_BREAK>B") == [":::openui\nA\nB"]

    def test_a_third_openui_block_is_found_after_the_second(self) -> None:
        text = (
            ":::openui\nA\n:::<NEW_MESSAGE_BREAK>:::openui\nB<NEW_MESSAGE_BREAK>C\n:::"
            "<NEW_MESSAGE_BREAK>:::openui\nD\n:::"
        )
        assert split_message_bubbles(text) == [
            ":::openui\nA\n:::",
            ":::openui\nB\nC\n:::",
            ":::openui\nD\n:::",
        ]


class TestPrefixBuilders:
    """_word_prefixes/_partial_sequence build module-level constants at import time, so only direct calls catch a mutation."""

    def test_word_prefixes_matches_every_non_empty_prefix(self) -> None:
        pattern = re.compile(_word_prefixes("NEW"))
        for prefix in ("N", "NE", "NEW"):
            assert pattern.fullmatch(prefix), prefix

    @pytest.mark.parametrize("text", ["", "E", "EW", "NEWS", "W"])
    def test_word_prefixes_rejects_non_prefixes(self, text: str) -> None:
        pattern = re.compile(_word_prefixes("NEW"))
        assert pattern.fullmatch(text) is None

    def test_word_prefixes_of_empty_word_is_empty_string(self) -> None:
        assert _word_prefixes("") == ""

    @pytest.mark.parametrize(
        "words", [*_SENTINEL_WORD_SEQUENCES, ("NEW",)], ids=lambda w: "_".join(w)
    )
    def test_partial_sequence_matches_every_prefix_of_the_spelling(
        self, words: tuple[str, ...]
    ) -> None:
        pattern = re.compile(_partial_sequence(words))
        for prefix in _spelling_prefixes(words):
            assert pattern.fullmatch(prefix), prefix

    @pytest.mark.parametrize(
        "words", [*_SENTINEL_WORD_SEQUENCES, ("NEW",)], ids=lambda w: "_".join(w)
    )
    def test_partial_sequence_rejects_empty_string(self, words: tuple[str, ...]) -> None:
        assert re.compile(_partial_sequence(words)).fullmatch("") is None

    def test_partial_sequence_rejects_a_non_prefix(self) -> None:
        pattern = re.compile(_partial_sequence(("NEW", "MESSAGE", "BREAK")))
        for text in ("NEWX", "NEW_MESSAGX", "MESSAGE"):
            assert pattern.fullmatch(text) is None, text

    @pytest.mark.parametrize(
        "words", [*_SENTINEL_WORD_SEQUENCES, ("NEW",)], ids=lambda w: "_".join(w)
    )
    def test_partial_sequence_emits_only_single_character_literals(
        self, words: tuple[str, ...]
    ) -> None:
        """Two or more consecutive literal letters would mean a stray None/str(None) leaked into the pattern."""
        pattern_source = _partial_sequence(words)
        assert re.findall(r"(?<!\\)[A-Za-z]{2,}", pattern_source) == []

    def test_word_prefixes_emits_only_single_character_literals(self) -> None:
        assert re.findall(r"(?<!\\)[A-Za-z]{2,}", _word_prefixes("MESSAGE")) == []

    def test_partial_message_break_re_rebuilds_to_the_same_meaning(self) -> None:
        """Rebuilds the alternation from the live helpers to pin the end-to-end meaning at test time too."""
        rebuilt = re.compile(
            _OPEN
            + "(?:"
            + "|".join(_partial_sequence(words) for words in _SENTINEL_WORD_SEQUENCES)
            + ")$",
            re.IGNORECASE,
        )
        cases = [
            "numbers<NEW_MESSAGE_B",
            "numbers<NEW_MESSAGE_BREA",
            "numbers<new_",
            "numbers<N",
            "a<NEW_MESSAGE_BREAK>",
            "if a <",
            "see <div",
        ]
        for text in cases:
            assert rebuilt.sub("", text) == PARTIAL_MESSAGE_BREAK_RE.sub("", text), text


@pytest.mark.unit
class TestSplitForCaption:
    def test_a_short_skim_is_one_caption(self) -> None:
        assert split_for_caption("a\n\nb", limit=1024) == ["a\n\nb"]

    def test_a_long_skim_splits_on_paragraphs_into_follow_ups(self) -> None:
        text = "\n\n".join(["x" * 600, "y" * 600, "z" * 100])

        parts = split_for_caption(text, limit=1024)

        assert parts == ["x" * 600, "y" * 600 + "\n\n" + "z" * 100]
        assert all(len(p) <= 1024 for p in parts)

    def test_a_paragraph_longer_than_the_limit_is_cut_on_words(self) -> None:
        text = " ".join(["word"] * 400)

        parts = split_for_caption(text, limit=100)

        assert all(len(p) <= 100 for p in parts)
        assert " ".join(parts).split() == text.split()

    @pytest.mark.regression
    def test_a_word_longer_than_the_limit_is_cut_to_fit(self) -> None:
        assert split_for_caption("a bbbbbbbbb c", limit=4) == ["a", "bbbb", "bbbb", "b c"]

    def test_words_are_packed_greedily_into_each_follow_up(self) -> None:
        assert split_for_caption("aa bb cc dd ee", limit=8) == ["aa bb cc", "dd ee"]

    def test_a_piece_exactly_at_the_limit_stays_whole(self) -> None:
        assert split_for_caption("ab\n\ncd", limit=6) == ["ab\n\ncd"]
        assert split_for_caption("aa bb", limit=5) == ["aa bb"]

    def test_a_paragraph_that_fits_keeps_its_own_spacing(self) -> None:
        assert split_for_caption("a  b", limit=4) == ["a  b"]

    def test_a_part_drops_the_blank_lines_at_its_edges_and_keeps_its_first_lines_indent(
        self,
    ) -> None:
        assert split_for_caption("aaaa\n\n  - Xero\n\nXero", limit=8) == [
            "aaaa",
            "  - Xero",
            "Xero",
        ]
        assert split_for_caption("Xa\n\n  b", limit=3) == ["Xa", "  b"]

    def test_a_line_that_fits_is_never_cut(self) -> None:
        assert split_for_caption("a b\nc", limit=1024) == ["a b\nc"]

    def test_a_bulleted_brief_splits_between_its_bullets_keeping_every_line(self) -> None:
        """Replay of Dec 15: one long bullet list was flattened to a run-on and cut mid-sentence."""
        parts = split_for_caption(_DEC_15_BRIEF, limit=CHAT_CAPTION_MAX_CHARS)

        assert len(parts) == 2
        assert all(len(part) <= CHAT_CAPTION_MAX_CHARS for part in parts)
        assert "\n".join(parts) == _DEC_15_BRIEF
        assert parts[1].startswith("- SBI says")


class TestNormalizeMessageBreaks:
    def test_break_only_text_normalizes_to_nothing(self) -> None:
        assert normalize_message_breaks(BR * 3998 + "<NEW_MESSAGE_BREAK") == ""

    def test_leading_trailing_and_repeated_breaks_collapse(self) -> None:
        assert normalize_message_breaks(f"{BR * 3}hi{BR * 14}there{BR}") == f"hi{BR}there"

    def test_near_miss_spellings_become_the_canonical_break(self) -> None:
        assert normalize_message_breaks("hi[NEW_MESSAGE_BREAK]there") == f"hi{BR}there"

    def test_text_without_breaks_is_trimmed_only(self) -> None:
        assert normalize_message_breaks("  you have two meetings.\n") == "you have two meetings."

    def test_directive_bubble_survives(self) -> None:
        assert normalize_message_breaks(f"<EMOJI>👀</EMOJI>{BR}") == "<EMOJI>👀</EMOJI>"

    def test_is_idempotent(self) -> None:
        once = normalize_message_breaks(f"{BR}a{BR * 2}b{BR}")
        assert normalize_message_breaks(once) == once


class TestOnlyBreaksSoFar:
    @pytest.mark.parametrize(
        "text",
        [
            "",
            " \n",
            f"{BR}{BR}",
            f"{BR}\n[NEW MESSAGE BREAK]",
            f"{BR}<NEW_MESS",
            f"{BR}<",
            f"{BR} [ /",
            f"{BR}<NEW_MESSAGE_BREAK ",
            f"{BR}[NEW LINE BREAK /",
            "<NE",
            "<NE<",
            "<NE<NEW_MESSAGE_BREAK>",
        ],
    )
    def test_breaks_whitespace_and_a_half_written_break_are_still_nothing(self, text):
        assert is_only_message_breaks(text) is True

    @pytest.mark.parametrize("text", [f"{BR}hi", f"{BR}<b>", "x", f"{BR}{BR}.", "Hi<NE<"])
    def test_any_visible_character_is_text(self, text):
        assert is_only_message_breaks(text) is False

    def test_only_complete_breaks_are_counted(self):
        assert count_message_breaks(f"{BR}[NEW_LINE_BREAK] {BR}<NEW_MESS") == 3


class TestEdgeBreaks:
    def test_runs_at_both_edges_go_and_the_breaks_between_bubbles_stay(self):
        text = f" {BR}\n{BR}one{BR}{BR}two{BR} \n{BR} "

        assert strip_edge_message_breaks(text) == f"one{BR}{BR}two"

    def test_text_without_edge_breaks_is_unchanged(self):
        assert strip_edge_message_breaks(f" one{BR}two\n") == f" one{BR}two\n"

    def test_a_breaks_only_text_strips_to_nothing(self):
        assert strip_edge_message_breaks(BR * 5) == ""


class TestLongInputs:
    def test_a_long_whitespace_run_is_text_not_a_break(self):
        text = "<" + " " * 50_000 + "x"

        assert strip_edge_message_breaks(text) == text
        assert shown_so_far(text) == text
        assert is_only_message_breaks(text) is False

    def test_a_sentinel_left_open_before_a_long_whitespace_run_is_held(self):
        text = "<NEW_MESSAGE_BREAK" + " " * 50_000

        assert shown_so_far(text) == ""
        assert is_only_message_breaks(text) is True

    def test_a_long_run_of_lone_brackets_is_held_whole(self):
        assert shown_so_far("Hi" + "<" * 50_000) == "Hi"

    def test_a_long_run_of_trailing_breaks_strips_to_the_text(self):
        assert strip_edge_message_breaks("Hi" + f" {BR}" * 10_000 + " ") == "Hi"


class TestShownSoFar:
    @pytest.mark.parametrize(
        ("text", "shown"),
        [
            ("Hello", "Hello"),
            ("Hello there.<NEW_MESS", "Hello there."),
            ("Hello there. <", "Hello there. "),
            ("Hello [", "Hello "),
            (f"Hello.{BR}Sure", f"Hello.{BR}Sure"),
            ("< 5 items left", "< 5 items left"),
            ("<❤️>", "<❤️>"),
            ("Hi<NE<", "Hi"),
            ("Hi<NEW_MESSAGE_BREAK ", "Hi"),
            ("Hi<NEW_MESSAGE_BREAK /", "Hi"),
        ],
    )
    def test_only_a_break_still_being_written_is_held(self, text: str, shown: str) -> None:
        assert shown_so_far(text) == shown

    def test_what_was_shown_is_always_a_prefix_of_what_is_shown_next(self) -> None:
        """Clients append each delta; text shown early and then retracted would stay on screen."""
        text = f"Hi <b>there</b>.{BR}Re: your trip<NEW_LINE_BREAK>ok [then] <❤️>\ndone <"
        shown = [shown_so_far(text[:end]) for end in range(len(text) + 1)]
        shown.append(strip_partial_message_break(text))
        for earlier, later in pairwise(shown):
            assert later.startswith(earlier)


def test_a_whitespace_only_line_never_opens_a_caption_part_that_runs_past_the_limit() -> None:
    """Regression: CrossHair found '\\u3000\\n‰' at limit 1 returning one 3-char part."""
    assert split_for_caption("\u3000\n‰", limit=1) == ["‰"]
