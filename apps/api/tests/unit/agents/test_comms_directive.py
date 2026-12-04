"""Parsing comms' non-text turn outcomes (<SILENCE> / <EMOJI>) vs an ordinary reply."""

from itertools import pairwise

import pytest

from app.agents.core.comms_directive import (
    has_directive_beside_text,
    interpret_comms_output,
    visible_comms_text,
    visible_comms_text_so_far,
)
from app.constants.comms import CommsDirectiveKind
from app.constants.general import NEW_MESSAGE_BREAKER as BREAK
from app.constants.log_tags import LogTag
from app.models.agent_models import CommsDirective
from tests.helpers import captured_wide_event

pytestmark = pytest.mark.unit

EMOJI_DIRECTIVE_CASES: list[tuple[str, str | None]] = [
    ("<EMOJI>👍</EMOJI>", "👍"),
    ("  <emoji> ✅ </emoji>  ", "✅"),
    ("<EMOJI>👍</EMOJI>\n", "👍"),
    ("<EMOJI>😎</EMOJI><NEW_MESSAGE_BREAK>", "😎"),
    ("<EMOJI></EMOJI>", None),
    ("<EMOJI> </EMOJI><NEW_MESSAGE_BREAK>", None),
    # A reaction must be an emoji: a word in the tag is not one, so the bubble stays text.
    ("<EMOJI>ok</EMOJI>", None),
    # Keycaps are an ASCII digit, #, or * plus U+FE0F U+20E3; still one emoji.
    ("<EMOJI>1\ufe0f\u20e3</EMOJI>", "1\ufe0f\u20e3"),
    ("<EMOJI>#\ufe0f\u20e3</EMOJI>", "#\ufe0f\u20e3"),
    ("<EMOJI>*\u20e3</EMOJI>", "*\u20e3"),
    ("<EMOJI>1</EMOJI>", None),
    ("<EMOJI>12\u20e3</EMOJI>", None),
    ("<EMOJI>thumbs up</EMOJI>", None),
    ("<EMOJI>👍 nice</EMOJI>", None),
    ("<EMOJI>👍</SILENCE>", None),
    ("<EMOJI>👍", None),
    ("<EMOJI>👍</EMOJI>\nand more", None),
    ("hello <EMOJI>👍</EMOJI>", None),
    # The pre-tag line format, still in comms' own history.
    ("REACT: 👍", "👍"),
    ("REACT: 😎<NEW_MESSAGE_BREAK>", "😎"),
    ("REACT: <NEW_MESSAGE_BREAK>", None),
    ("REACT: done", None),
    ("REACTION: completed", None),
    ("Booked your 9am flight to Tokyo.", None),
]


class TestInterpretCommsOutput:
    def test_a_silence_reason_never_carries_the_bubble_separator(self) -> None:
        """The reason lands in activity.md and the logs; comms ends every reply with the separator."""
        d = interpret_comms_output("SILENCE: nothing new<NEW_MESSAGE_BREAK>")
        assert d.kind == CommsDirectiveKind.SILENCE
        assert d.payload == "nothing new"

    def test_silence_directive(self) -> None:
        d = interpret_comms_output(
            "<SILENCE>background calendar refresh, nothing new</SILENCE><NEW_MESSAGE_BREAK>"
        )
        assert d.kind == CommsDirectiveKind.SILENCE
        assert d.payload == "background calendar refresh, nothing new"

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("text", "kind", "payload"),
        [
            (
                "< SILENCE >Already reported that work@acme.com is now your default.</SILENCE>",
                CommsDirectiveKind.SILENCE,
                "Already reported that work@acme.com is now your default.",
            ),
            ("<SILENCE >nothing new< /SILENCE >", CommsDirectiveKind.SILENCE, "nothing new"),
            ("< silence >nothing new</ silence >", CommsDirectiveKind.SILENCE, "nothing new"),
            ("< EMOJI >👍</EMOJI >", CommsDirectiveKind.REACT, "👍"),
            # Seen live too: a space between every letter of the tag.
            (
                "< S I L E N C E >Waiting for the inbox check to finish.</SILENCE>",
                CommsDirectiveKind.SILENCE,
                "Waiting for the inbox check to finish.",
            ),
        ],
    )
    def test_spaces_inside_a_tag_still_make_it_a_directive(
        self, text: str, kind: CommsDirectiveKind, payload: str
    ) -> None:
        """Regression: gpt-6-luna wrote '< SILENCE >', and the marker and its reason reached the user."""
        directive = interpret_comms_output(text)

        assert (directive.kind, directive.payload) == (kind, payload)

    def test_a_silence_without_a_reason_is_still_a_silence(self) -> None:
        assert interpret_comms_output("<SILENCE></SILENCE>").kind == CommsDirectiveKind.SILENCE

    def test_a_silence_never_closed_is_still_a_silence(self) -> None:
        d = interpret_comms_output(f"<SILENCE>nothing new{BREAK}")
        assert (d.kind, d.payload) == (CommsDirectiveKind.SILENCE, "nothing new")

    def test_the_pre_tag_silence_line_is_still_a_silence(self) -> None:
        d = interpret_comms_output("SILENCE: no-op wake")
        assert d.kind == CommsDirectiveKind.SILENCE
        assert d.payload == "no-op wake"

    @pytest.mark.parametrize(("text", "emoji"), EMOJI_DIRECTIVE_CASES)
    def test_emoji_directive_table(self, text: str, emoji: str | None) -> None:
        d = interpret_comms_output(text)
        if emoji is None:
            assert d.kind == CommsDirectiveKind.REPLY
            assert d.payload == visible_comms_text(text)
        else:
            assert d.kind == CommsDirectiveKind.REACT
            assert d.payload == emoji

    def test_multiline_message_is_never_a_directive(self) -> None:
        # A real reply that merely starts with a tag must not be mis-silenced —
        # the safe failure is "treat as reply", never drop a real message.
        text = "<SILENCE>is golden</SILENCE>\nBut here is the actual answer you asked for."
        d = interpret_comms_output(text)
        assert d.kind == CommsDirectiveKind.REPLY
        assert d.payload == "But here is the actual answer you asked for."

    def test_a_directive_before_a_message_leaves_only_the_message(self) -> None:
        d = interpret_comms_output(
            f"<SILENCE>nothing new</SILENCE>{BREAK}Actually, one thing changed."
        )
        assert d.kind == CommsDirectiveKind.REPLY
        assert d.payload == "Actually, one thing changed."


PASSPORT = "Your passport expires in 13 days, on October 10, 2026. Please book your renewal."


class TestAReactTagIsAReaction:
    """Seen live: the reaction tag written under its old name reached the user as literal text."""

    @pytest.mark.regression
    def test_a_react_tag_is_read_as_the_reaction_it_means(self) -> None:
        d = interpret_comms_output("<REACT>🔎</REACT>")

        assert (d.kind, d.payload) == (CommsDirectiveKind.REACT, "🔎")

    @pytest.mark.regression
    def test_a_react_tag_never_reaches_the_user_as_text(self) -> None:
        assert visible_comms_text("<REACT>🔎</REACT>") == ""
        assert visible_comms_text_so_far("<REACT>🔎</REA") == ""

    @pytest.mark.regression
    @pytest.mark.parametrize("tag", ["REACTION", "Reaction", "reaction"])
    def test_a_reaction_tag_is_a_reaction_too(self, tag: str) -> None:
        """Seen live on Telegram, three turns in a row: <REACTION>👍</REACTION> sent as text."""
        text = f"<{tag}>👍</{tag}>"

        d = interpret_comms_output(text)

        assert (d.kind, d.payload) == (CommsDirectiveKind.REACT, "👍")
        assert visible_comms_text(text) == ""
        assert visible_comms_text_so_far(f"<{tag}>👍</REAC") == ""

    def test_a_react_tag_around_a_word_stays_text(self) -> None:
        assert interpret_comms_output("<REACT>done</REACT>").kind is CommsDirectiveKind.REPLY


class TestABareEmojiReplyIsAReaction:
    """Seen live on Telegram: the hand-off ack came as a bare "🙏" message instead of a reaction."""

    @pytest.mark.regression
    @pytest.mark.parametrize("text", ["🙏", "  👍\n", "❤️", "👨‍💻", "👍🏽"])
    def test_a_reply_that_is_only_one_emoji_is_a_reaction(self, text: str) -> None:
        d = interpret_comms_output(text)

        assert (d.kind, d.payload) == (CommsDirectiveKind.REACT, text.strip())

    @pytest.mark.regression
    def test_a_lone_emoji_is_held_back_while_it_streams(self) -> None:
        assert visible_comms_text_so_far("🙏") == ""

    def test_an_emoji_that_turns_into_a_sentence_is_shown(self) -> None:
        assert visible_comms_text_so_far("🙏 sure, on it") == "🙏 sure, on it"

    @pytest.mark.parametrize("text", ["Спасибо", "ок", "🙏 sure thing", "1", "™️ really"])
    def test_a_word_or_a_sentence_is_never_mistaken_for_one(self, text: str) -> None:
        assert interpret_comms_output(text).kind is CommsDirectiveKind.REPLY

    def test_an_emoji_bubble_beside_text_stays_part_of_the_reply(self) -> None:
        d = interpret_comms_output(f"Done, it's booked.{BREAK}🎉")

        assert d.kind is CommsDirectiveKind.REPLY
        assert "🎉" in d.payload


class TestADirectiveBesideAReplyIsNeverDelivered:
    """A model that writes a message AND a directive bubble: the message goes out, the tag never does."""

    @pytest.mark.parametrize(
        "text",
        [
            f"{PASSPORT}{BREAK}<SILENCE>Passport expiry is within the 30-day threshold.</SILENCE>",
            f"{PASSPORT}{BREAK}<EMOJI>👍</EMOJI>{BREAK}",
            f"{PASSPORT}{BREAK}SILENCE: routine check",
            f"{PASSPORT}{BREAK}REACT: 👍",
        ],
    )
    def test_a_trailing_directive_bubble_is_dropped(self, text: str) -> None:
        d = interpret_comms_output(text)
        assert d.kind == CommsDirectiveKind.REPLY
        assert d.payload == PASSPORT

    def test_a_directive_in_the_middle_keeps_the_bubbles_around_it(self) -> None:
        d = interpret_comms_output(f"First.{BREAK}<SILENCE>x</SILENCE>{BREAK}Second.")
        assert d.payload == f"First.{BREAK}Second."

    def test_the_first_of_several_directives_wins(self) -> None:
        d = interpret_comms_output(f"<EMOJI>👍</EMOJI>{BREAK}<SILENCE>x</SILENCE>")
        assert (d.kind, d.payload) == (CommsDirectiveKind.REACT, "👍")

    def test_a_last_bubble_that_only_starts_like_a_tag_is_kept(self) -> None:
        """Held while streaming because it could have become one; once the reply ends, it is text."""
        d = interpret_comms_output(f"<SILENCE>x</SILENCE>{BREAK}React soon")
        assert (d.kind, d.payload) == (CommsDirectiveKind.REPLY, "React soon")

    @pytest.mark.regression
    def test_a_directive_written_inside_a_reply_bubble_is_dropped(self) -> None:
        """Regression: a daily check-in wrote prose and its silence in one bubble, and both reached the user."""
        text = (
            "Alex still needs a reply; the inbox fix remains unpushed. "
            "<SILENCE>Daily check-in surfaced pending actions already noted.</SILENCE>"
            f"{BREAK}"
        )

        d = interpret_comms_output(text)

        assert (d.kind, d.payload) == (
            CommsDirectiveKind.REPLY,
            "Alex still needs a reply; the inbox fix remains unpushed. ",
        )

    @pytest.mark.parametrize(
        ("text", "payload"),
        [
            (f"{PASSPORT}\n<SILENCE>threshold</SILENCE>", f"{PASSPORT}\n"),
            (f"{PASSPORT}\n< SILENCE >threshold</ SILENCE >\nBook it.", f"{PASSPORT}\nBook it."),
            ("Done <EMOJI>👍</EMOJI> and filed.", "Done and filed."),
            ("Done. <EMOJI>👍</EMOJI>", "Done. "),
            # A tag ending its line keeps the line break, so the next line stays its own.
            (f"{PASSPORT} <SILENCE>threshold</SILENCE>\nBook it.", f"{PASSPORT} \nBook it."),
            (f"{PASSPORT} <SILENCE>never closed\nBook it.", f"{PASSPORT} \nBook it."),
            # Not a directive, so it is the model's text and stays.
            ("Say <EMOJI>ok</EMOJI> back.", "Say <EMOJI>ok</EMOJI> back."),
            ("Use <b>bold</b> here.", "Use <b>bold</b> here."),
        ],
    )
    def test_a_directive_anywhere_in_a_bubble_never_shows(self, text: str, payload: str) -> None:
        d = interpret_comms_output(text)
        assert (d.kind, d.payload) == (CommsDirectiveKind.REPLY, payload)

    async def test_an_inline_directive_is_logged_as_dropped(self) -> None:
        async with captured_wide_event() as event:
            interpret_comms_output(f"{PASSPORT} <SILENCE>threshold</SILENCE>")

        (warning,) = event["warnings"]
        assert warning["dropped_directives"] == [{"kind": "silence", "payload": "threshold"}]

    async def test_the_dropped_directive_is_logged(self) -> None:
        async with captured_wide_event() as event:
            interpret_comms_output(f"{PASSPORT}{BREAK}<SILENCE>threshold</SILENCE>")

        (warning,) = event["warnings"]
        assert warning["msg"] == (
            f"{LogTag.AGENT} comms wrote a directive beside its reply; the directive was dropped"
        )
        assert warning["dropped_directives"] == [{"kind": "silence", "payload": "threshold"}]

    async def test_a_reply_with_no_directive_keeps_every_bubble_it_shows(self) -> None:
        text = f"On it.{BREAK}Done.{BREAK}"
        async with captured_wide_event() as event:
            assert interpret_comms_output(text).payload == f"On it.{BREAK}Done."
        assert "warnings" not in event

    @pytest.mark.regression
    def test_a_reply_of_only_bubble_breaks_shows_nothing(self) -> None:
        """Regression: a looping model's 50k chars of bare breaks were saved verbatim as the reply."""
        directive = interpret_comms_output(BREAK * 2700)

        assert directive == CommsDirective(CommsDirectiveKind.REPLY, "")

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            # G2-12: an aside and runaway padding beside the silence the model meant.
            pytest.param(
                "<SILENCE>workflow created</SILENCE>\n(the user asked for a daily digest)\n"
                + " \n \n\n" * 200,
                CommsDirective(CommsDirectiveKind.SILENCE, "workflow created"),
                id="g2-12-aside-and-padding",
            ),
            pytest.param(
                "(internal note: nothing to add)\n<SILENCE>covered</SILENCE>",
                CommsDirective(CommsDirectiveKind.SILENCE, "covered"),
                id="leading-note",
            ),
            pytest.param(
                f"<EMOJI>👍</EMOJI>{BREAK}[note to self]{BREAK} \n \n",
                CommsDirective(CommsDirectiveKind.REACT, "👍"),
                id="bracketed-note-bubble",
            ),
            pytest.param(
                "<SILENCE>quiet</SILENCE>\n \n\n \n",
                CommsDirective(CommsDirectiveKind.SILENCE, "quiet"),
                id="padding-only",
            ),
        ],
    )
    def test_an_aside_or_padding_beside_a_directive_does_not_replace_it(
        self, text: str, expected: CommsDirective
    ) -> None:
        assert interpret_comms_output(text) == expected

    @pytest.mark.regression
    def test_runaway_whitespace_in_a_reply_is_stripped(self) -> None:
        reply = interpret_comms_output("Done, it runs daily.\n" + " \n \n\n" * 200)

        assert reply == CommsDirective(CommsDirectiveKind.REPLY, "Done, it runs daily.")

    def test_a_parenthetical_inside_real_prose_stays_in_the_reply(self) -> None:
        directive = interpret_comms_output("Set (daily at 8pm).<SILENCE>x</SILENCE>")

        assert directive == CommsDirective(CommsDirectiveKind.REPLY, "Set (daily at 8pm).")


I2_04_ANALYSIS = (
    "(analysis) \u4ee3? We have same user sent follow-up timestamp now Friday 3:31pm. "
    "Task just handed, result eventually. Missing all details. Better asked question now?"
)


@pytest.mark.regression
class TestAStrayFragmentNeverBeatsADirective:
    """Replay M2-09: the fragment "ly" went out as the reply beside the silence the model meant."""

    @pytest.mark.parametrize("fragment", ["ly", " ly\n", "ly \n \n"])
    def test_a_stray_fragment_beside_a_silence_does_not_replace_it(self, fragment: str) -> None:
        text = f"{fragment}<SILENCE>brief set up</SILENCE>"

        assert interpret_comms_output(text) == CommsDirective(
            CommsDirectiveKind.SILENCE, "brief set up"
        )

    def test_a_short_cjk_reply_beside_a_directive_is_still_a_reply(self) -> None:
        d = interpret_comms_output("\u597d\u7684 <SILENCE>x</SILENCE>")

        assert d.kind == CommsDirectiveKind.REPLY

    def test_long_prose_beside_a_directive_is_a_reply_whatever_it_says(self) -> None:
        """Replay I2-04: prose that is really the model's analysis passes the general rule, so it is logged instead."""
        d = interpret_comms_output(f"{I2_04_ANALYSIS}<SILENCE>handoff running</SILENCE>")

        assert (d.kind, d.payload) == (CommsDirectiveKind.REPLY, I2_04_ANALYSIS)

    def test_a_directive_beside_text_is_reported_as_one(self) -> None:
        assert has_directive_beside_text(f"{I2_04_ANALYSIS}<SILENCE>x</SILENCE>")
        assert not has_directive_beside_text("ly<SILENCE>x</SILENCE>")
        assert not has_directive_beside_text(I2_04_ANALYSIS)


class TestVisibleCommsText:
    """What of a message streamed so far a user may see: never a directive bubble."""

    @pytest.mark.parametrize(
        ("text", "visible"),
        [
            ("", ""),
            ("Hel", "Hel"),
            ("Hello", "Hello"),
            ("Really", "Really"),
            ("Re", ""),
            ("Silence is golden", "Silence is golden"),
            ("<", ""),
            ("<EM", ""),
            ("<EMOJI>👍</EM", ""),
            ("<EMOJI>👍</EMOJI>", ""),
            ("  ", ""),
            ("<b>bold</b> reply", "<b>bold</b> reply"),
            ("<EMOJI>\n", "<EMOJI>\n"),
            ("<EMOJI>👍</EMOJI>\nand more", "and more"),
            ("Hello there.<NEW_MESS", "Hello there."),
            ("Hello there. <", "Hello there. "),
            (f"Hello there.{BREAK}", "Hello there."),
            (f"Hello there.{BREAK}<SIL", "Hello there."),
            (f"Hello there.{BREAK}<SILENCE>x</SILENCE>", "Hello there."),
            (f"Hello there.{BREAK}Si", "Hello there."),
            (f"Hello there.{BREAK}Sure", f"Hello there.{BREAK}Sure"),
            (f"<SILENCE>x</SILENCE>{BREAK}Actually", "Actually"),
            (f"A.{BREAK}<SILENCE>x</SILENCE>{BREAK}C", f"A.{BREAK}C"),
            (f"A.{BREAK}REACT: 👍{BREAK}", "A."),
            (f"A.{BREAK}{BREAK}C", f"A.{BREAK}C"),
            ("< SIL", ""),
            ("< S I L E N", ""),
            ("< S I L E N C E >Waiting", ""),
            ("<SILENT>ly", "<SILENT>ly"),
            ("< SILENCE >Already rep", ""),
            (f"Hello there.{BREAK}< SILENCE >x</SILENCE>", "Hello there."),
            ("< 5 items left", "< 5 items left"),
            # A tag inside a bubble is held while it is written, then dropped.
            ("Noted. <SIL", "Noted. "),
            ("Noted. <SILENCE>already rep", "Noted. "),
            ("Noted. <SILENCE>already reported</SILEN", "Noted. "),
            ("Noted. <SILENCE>already reported</SILENCE>", "Noted. "),
            ("Noted. <SILENCE>x</SILENCE> More.", "Noted. More."),
            ("Noted.\n<SILENCE>x</SILENCE>\nMore.", "Noted.\nMore."),
            ("Noted. <b>bo", "Noted. <b>bo"),
            ("Noted. <EMOJI>ok</EMOJI>", "Noted. <EMOJI>ok</EMOJI>"),
        ],
    )
    def test_while_streaming(self, text: str, visible: str) -> None:
        assert visible_comms_text_so_far(text) == visible

    @pytest.mark.parametrize(
        ("text", "visible"),
        [
            ("Re", "Re"),
            ("<EMOJI>👍</EMOJI>", ""),
            ("<EMOJI></EMOJI>", "<EMOJI></EMOJI>"),
            ("SILENCE: routine", ""),
            (f"Hello there.{BREAK}<SILENCE>x</SILENCE>", "Hello there."),
            (f"Hello there.{BREAK}", "Hello there."),
            ("Hello there.<NEW_MESS", "Hello there."),
            (f"A.{BREAK}<EMOJI>👍</EMOJI>{BREAK}C", f"A.{BREAK}C"),
            (f"A.{BREAK}  {BREAK}C", f"A.{BREAK}C"),
            ("< SILENCE >Already reported.</SILENCE>", ""),
            (f"Hello there.{BREAK}< EMOJI >👍</ EMOJI >", "Hello there."),
            ("Noted. <SILENCE>already reported</SILENCE>", "Noted. "),
            ("Noted. <SILENCE>never closed", "Noted. "),
            ("Noted.\n< SILENCE >never closed\nMore.", "Noted.\nMore."),
            ("Noted. <SILENCE>wrong close</EMOJI>", "Noted. "),
        ],
    )
    def test_once_the_message_ended(self, text: str, visible: str) -> None:
        assert visible_comms_text(text) == visible

    def test_what_was_shown_is_always_a_prefix_of_what_is_shown_next(self) -> None:
        """Clients append each delta; text shown early and then retracted would stay on screen."""
        text = (
            f"Hi <b>there</b>.{BREAK}  < SILENCE >no</ SILENCE >{BREAK}"
            "Re: your trip<NEW_LINE_BREAK>ok <SILENCE>dup</SILENCE> then\n"
            "<EMOJI>👍</EMOJI>\ndone"
        )
        shown = [visible_comms_text_so_far(text[:end]) for end in range(len(text) + 1)]
        shown.append(visible_comms_text(text))
        for earlier, later in pairwise(shown):
            assert later.startswith(earlier)
        assert shown[-1] == (f"Hi <b>there</b>.{BREAK}Re: your trip<NEW_LINE_BREAK>ok then\ndone")
