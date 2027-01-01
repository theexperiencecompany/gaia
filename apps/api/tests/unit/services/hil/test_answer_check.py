"""What code checks before an open item takes the chat agent's answer: the user's words, the request they are, and why this item."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.constants.chat import ConversationSource
from app.db.repositories.conversation_log import conversation_log_repository
from app.models.conversation_log_models import (
    ApprovalRequested,
    Entry,
    LoggedEntry,
    Notice,
    Reply,
    UserMessage,
    WorkFinished,
    WorkOutcome,
    WorkStarted,
)
from app.models.hil_models import ApprovalDescription
from app.services.hil.answer_check import (
    Anchor,
    Justification,
    SaidTurn,
    load_said_turn,
    refusal,
    untied_refusal,
)
from app.services.hil.open_items import OpenItem, OpenItemKind

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
WHOOP_QUESTION = "WHOOP is no longer available. Can you reconnect it?"
SNAPCHAT_QUESTION = "Was the Snapchat login from Surat yours?"
CALENDAR = "Can u add calendar events for doomsday and dune 3"

WHOOP = OpenItem(
    id="q-whoop",
    kind=OpenItemKind.QUESTION,
    owner="todo:t1",
    summary=WHOOP_QUESTION,
    created_at=NOW,
    expires_at=None,
    about="WHOOP",
)
SNAPCHAT = OpenItem(
    id="q-snap",
    kind=OpenItemKind.QUESTION,
    owner="todo:t2",
    summary=SNAPCHAT_QUESTION,
    created_at=NOW,
    expires_at=None,
    about="Snapchat",
    choices=("Yes, it was mine", "No, it wasn't"),
)
SEND = OpenItem(
    id="ap1",
    kind=OpenItemKind.APPROVAL,
    owner="this chat",
    summary="Email Bob about Q3",
    created_at=NOW,
    expires_at=None,
    about="Gmail",
)


def _asked(question: str, entry_id: str) -> Notice:
    return Notice(id=entry_id, text=question, origin="question")


def _said(text: str, *before: Entry, reply_to: str | None = None) -> SaidTurn:
    message = UserMessage(
        id="m9", text=text, surface=ConversationSource.IMESSAGE, reply_to=reply_to
    )
    replied = next((entry for entry in before if entry.id == reply_to), None)
    return SaidTurn(message=message, before=tuple(before), replied=replied)


def _why(
    user_words: str,
    anchor: Anchor = "follows",
    *,
    requests: tuple[str, ...] = (),
    choice: str | None = None,
    handing_off: bool = False,
) -> Justification:
    return Justification(
        user_words=user_words,
        anchor=anchor,
        requests=requests,
        choice=choice,
        handing_off=handing_off,
    )


ASKED_SNAPCHAT_THEN_WHOOP = (_asked(SNAPCHAT_QUESTION, "n4"), _asked(WHOOP_QUESTION, "n6"))


class TestTheUsersWords:
    def test_a_quote_from_their_message_stands(self) -> None:
        said = _said("yeah reconnect it", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(WHOOP, _why("Yeah   RECONNECT it"), said) is None

    @pytest.mark.parametrize(
        "words", ["No answer provided", "[You already sent the user this message: hi]", ""]
    )
    def test_words_they_never_wrote_are_refused(self, words: str) -> None:
        said = _said("yeah reconnect it", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert "didn't write" in str(refusal(WHOOP, _why(words), said))

    def test_a_request_named_in_words_they_never_wrote_is_refused(self) -> None:
        said = _said("yeah reconnect it", *ASKED_SNAPCHAT_THEN_WHOOP)
        why = _why("yeah reconnect it", requests=("add Dune 3",))
        assert "didn't write" in str(refusal(WHOOP, why, said))


class TestARequestIsNoAnswer:
    def test_words_the_agent_acts_on_as_a_request_answer_nothing(self) -> None:
        """Regression (2026-12-14): the whole calendar request was handed to two waiting questions."""
        said = _said(CALENDAR, *ASKED_SNAPCHAT_THEN_WHOOP)
        why = _why(CALENDAR, requests=(CALENDAR,))
        assert "request" in str(refusal(WHOOP, why, said))

    def test_an_answer_beside_a_request_in_one_message_stands(self) -> None:
        said = _said(
            "yeah reconnect whoop, and add Dune 3 to my calendar", *ASKED_SNAPCHAT_THEN_WHOOP
        )
        why = _why("yeah reconnect whoop", requests=("add Dune 3 to my calendar",))
        assert refusal(WHOOP, why, said) is None

    def test_a_hand_off_beside_the_answer_must_name_its_request(self) -> None:
        said = _said(CALENDAR, *ASKED_SNAPCHAT_THEN_WHOOP)
        assert "request" in str(refusal(WHOOP, _why(CALENDAR, handing_off=True), said))


class TestWhyThisItem:
    def test_named_needs_the_items_own_name_in_the_quote(self) -> None:
        said = _said("that snapchat thing was me", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert (
            refusal(
                SNAPCHAT,
                _why("that snapchat thing was me", "named", choice="Yes, it was mine"),
                said,
            )
            is None
        )
        assert "doesn't name" in str(
            refusal(WHOOP, _why("that snapchat thing was me", "named"), said)
        )

    def test_an_approval_is_named_by_its_app_or_by_its_calls_title(self) -> None:
        titled = replace(SEND, titles=("Q3",))
        said = _said("yes send the q3 one", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(titled, _why("yes send the q3 one", "named"), said) is None
        assert (
            refusal(
                titled, _why("yes send the gmail one", "named"), _said("yes send the gmail one")
            )
            is None
        )
        assert str(refusal(titled, _why("yes send it", "named"), _said("yes send it"))).startswith(
            "That isn't recorded: the quote doesn't name what “Email Bob about Q3” is about "
            "(Gmail or Q3)."
        )

    def test_an_item_stored_with_no_name_cannot_be_named(self) -> None:
        unnamed = OpenItem(
            id="q0",
            kind=OpenItemKind.QUESTION,
            owner="todo:t",
            summary="Which one?",
            created_at=NOW,
            expires_at=None,
        )
        said = _said("which one: the first", _asked("Which one?", "n1"))
        assert "doesn't name" in str(refusal(unnamed, _why("the first", "named"), said))

    def test_follows_needs_it_to_be_the_last_thing_gaia_sent(self) -> None:
        said = _said("yeah reconnect it", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(WHOOP, _why("yeah reconnect it"), said) is None
        assert "last thing" in str(refusal(SNAPCHAT, _why("yeah reconnect it"), said))

    def test_a_reply_after_gaia_said_something_else_follows_nothing(self) -> None:
        reply = Reply(id="r1", reply_id="r1", attempt_id="a1", text="Your brief is ready.")
        said = _said("yeah reconnect it", *ASKED_SNAPCHAT_THEN_WHOOP, reply)
        assert "last thing" in str(refusal(WHOOP, _why("yeah reconnect it"), said))

    def test_the_reply_narrating_the_work_that_asked_the_question_follows_it(self) -> None:
        """A question asked in the chat reaches the user as the chat agent's own words, not as a notice."""
        work = WorkFinished(
            id="w1",
            task_id="t1",
            outcome=WorkOutcome.DONE,
            report=WHOOP_QUESTION,
            awaits_decision=True,
        )
        narration = Reply(
            id="r1", reply_id="r1", attempt_id="a1", text="Quick one first.", narrates=("t1",)
        )
        said = _said("yeah reconnect it", work, narration)
        assert refusal(WHOOP, _why("yeah reconnect it"), said) is None

    def test_a_message_replying_to_the_narration_of_the_asking_work_is_a_reply_to_it(self) -> None:
        work = WorkFinished(
            id="w1",
            task_id="t1",
            outcome=WorkOutcome.DONE,
            report=WHOOP_QUESTION,
            awaits_decision=True,
        )
        narration = Reply(
            id="r1", reply_id="r1", attempt_id="a1", text="Quick one first.", narrates=("t1",)
        )
        said = _said("yeah reconnect it", work, narration, reply_to="r1")
        assert refusal(WHOOP, _why("yeah reconnect it", "reply_to"), said) is None

    def test_a_reply_narrating_other_work_follows_nothing(self) -> None:
        work = WorkFinished(
            id="w1",
            task_id="t1",
            outcome=WorkOutcome.DONE,
            report=WHOOP_QUESTION,
            awaits_decision=True,
        )
        narration = Reply(id="r1", reply_id="r1", attempt_id="a1", text="Done.", narrates=("t2",))
        said = _said("yeah reconnect it", work, narration)
        assert "last thing" in str(refusal(WHOOP, _why("yeah reconnect it"), said))

    def test_an_approval_asked_last_is_followed(self) -> None:
        asked = ApprovalRequested(
            id="approval:ap1",
            task_id="t1",
            approval_id="ap1",
            description=ApprovalDescription(
                action="Send an email",
                headline="Email Bob",
                details=[],
            ),
        )
        said = _said("yes but cc finance", *ASKED_SNAPCHAT_THEN_WHOOP, asked)
        assert refusal(SEND, _why("yes but cc finance"), said) is None

    def test_reply_to_needs_the_platform_reply_to_point_at_its_message(self) -> None:
        said = _said("it was me", *ASKED_SNAPCHAT_THEN_WHOOP, reply_to="n4")
        assert (
            refusal(SNAPCHAT, _why("it was me", "reply_to", choice="Yes, it was mine"), said)
            is None
        )
        assert "reply" in str(refusal(WHOOP, _why("it was me", "reply_to"), said))
        unlinked = _said("it was me", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert "reply" in str(
            refusal(SNAPCHAT, _why("it was me", "reply_to", choice="Yes, it was mine"), unlinked)
        )


def _form(number: int, approval_id: str, browser: str) -> OpenItem:
    return replace(
        SEND,
        id=approval_id,
        summary=f"Send the {browser} form",
        about=browser,
        number=number,
    )


def _asks(item: OpenItem) -> ApprovalRequested:
    return ApprovalRequested(
        id=f"e-{item.id}",
        task_id="t1",
        approval_id=item.id,
        number=item.number,
        description=ApprovalDescription(action="Send", headline=item.summary, details=[]),
    )


BEACH, POTTERY, LIBRARY = FORMS = (
    _form(1, "ap1", "Beach cleanup"),
    _form(2, "ap2", "Pottery workshop"),
    _form(4, "ap4", "Library feedback"),
)
FORM_ASKS = tuple(_asks(form) for form in FORMS)


def _started(task: str) -> WorkStarted:
    return WorkStarted(id=f"ws-{task}", task_id=task, cause_through=1)


def _finished(task: str) -> WorkFinished:
    return WorkFinished(id=f"wf-{task}", task_id=task, outcome=WorkOutcome.DONE, report="Filled.")


def _told(task: str) -> Reply:
    return Reply(
        id="r1", reply_id="rr1", attempt_id="a1", text="Want all 5 sent?", narrates=(task,)
    )


class TestOneMessageForSeveralItems:
    """Found driving three forms on the real model: "send all but the second one" sent nothing."""

    def _check(
        self, item: OpenItem, text: str, *before: Entry, others: tuple[OpenItem, ...] = FORMS
    ) -> str | None:
        rivals = [other for other in others if other.id != item.id]
        why = replace(_why(text, "several"), item_name=item.about)
        return refusal(item, why, _said(text, *before), rivals)

    @pytest.mark.parametrize(
        "text",
        [
            "send all but the second one",
            "yes to everything",
            "both are good",
            "just the first two",
            "send 1 and 4, skip 2",
            "Send each of them",
            "only the last",
            "not the first, send the rest",
            "no to that one, yes to the others",
        ],
    )
    @pytest.mark.parametrize("item", FORMS, ids=lambda item: item.id)
    def test_words_that_count_the_items_answer_each_of_them(
        self, item: OpenItem, text: str
    ) -> None:
        assert self._check(item, text, *FORM_ASKS) is None

    @pytest.mark.parametrize("text", ["yeah send it", "yeah the work one", "go ahead", "call me"])
    def test_words_that_count_nothing_answer_none_of_them(self, text: str) -> None:
        refused = str(self._check(BEACH, text, *FORM_ASKS))
        assert refused.startswith(
            "That isn't recorded: the quote doesn't say all, which or how many. "
        )

    @pytest.mark.parametrize("named", ["Pottery workshop", "the pottery one", None])
    def test_an_id_that_is_not_the_form_it_names_is_refused(self, named: str | None) -> None:
        """Found on the real model: "all but the pottery one" approved Pottery and denied Library."""
        text = "send all but the pottery one"
        why = replace(_why(text, "several"), item_name=named)
        assert refusal(LIBRARY, why, _said(text, *FORM_ASKS), [BEACH, POTTERY]) == (
            "That isn't recorded: item_id='ap4' is “Library feedback”, and item_name says "
            f"“{named or 'nothing'}”. Match each part of their message to its item by name, then "
            "call again with the item_id and item_name of the same line."
        )

    def test_a_name_the_others_share_does_not_tell_which_it_is(self) -> None:
        mails = [
            replace(SEND, id=f"m{n}", number=n, summary=f"Email {who}", about="Gmail")
            for n, who in ((1, "Bob"), (2, "Ann"))
        ]
        said = _said("yes to both", *map(_asks, mails))
        shared = replace(_why("yes to both", "several"), item_name="Gmail")
        told_apart = replace(_why("yes to both", "several"), item_name="Email Bob")
        assert "is “Email Bob”" in str(refusal(mails[0], shared, said, mails[1:]))
        assert refusal(mails[0], told_apart, said, mails[1:]) is None

    def test_an_item_with_no_number_is_not_counted(self) -> None:
        assert "has no number" in str(
            self._check(SEND, "yes to all", *FORM_ASKS, others=(SEND, *FORMS))
        )

    def test_something_else_said_since_they_were_asked_breaks_the_tie(self) -> None:
        later = Reply(id="r1", reply_id="rr1", attempt_id="a1", text="Want all 5 recipes?")
        for last in (later, _asked("Want all 5 recipes?", "n1")):
            assert str(self._check(BEACH, "yes all", *FORM_ASKS, last)).startswith(
                "That isn't recorded: what GAIA last sent before their message wasn't asking "
                "about them. "
            )

    def test_a_count_they_were_not_sure_of_is_about_every_item_it_could_mean(self) -> None:
        said = _said("maybe all of them", *FORM_ASKS)
        why = _why("maybe all of them", "several")
        assert untied_refusal(BEACH, why, said, [POTTERY, LIBRARY]) is None

    @pytest.mark.parametrize("task", ["t1", "parent"], ids=["asked-it", "its-subagents-asked"])
    def test_the_reply_telling_of_the_work_they_were_asked_in_keeps_the_tie(
        self, task: str
    ) -> None:
        """A subagent's card is its own work's; the executor's reply after it tells of the parent."""
        log = (_started(task), *FORM_ASKS, _finished(task), _told(task))
        assert self._check(BEACH, "yes all", *log) is None

    def test_a_reply_telling_of_work_they_were_not_asked_in_breaks_the_tie(self) -> None:
        for log in (
            (*FORM_ASKS, _started("t2"), _finished("t2"), _told("t2")),
            (_started("t2"), _finished("t2"), *FORM_ASKS, _told("t2")),
            (_started("t2"), *FORM_ASKS, _finished("t2"), _started("t3"), _told("t3")),
        ):
            assert "wasn't asking about them" in str(self._check(BEACH, "yes all", *log))

    def test_work_that_asked_something_else_breaks_the_tie(self) -> None:
        settled = _asks(_form(3, "ap3", "Book club"))
        log = (*FORM_ASKS, _started("t2"), settled, _finished("t2"), _told("t2"))
        assert "wasn't asking about them" in str(self._check(BEACH, "yes all", *log))

    def test_work_started_before_the_log_read_still_counts(self) -> None:
        assert self._check(BEACH, "yes all", *FORM_ASKS, _finished("t1"), _told("t1")) is None

    def test_a_request_counting_things_is_no_answer(self) -> None:
        said = _said("add all of them to my calendar", *FORM_ASKS)
        why = _why("all of them", "several", requests=("add all of them to my calendar",))
        assert "request" in str(refusal(BEACH, why, said, [POTTERY, LIBRARY]))

    def test_a_refused_follows_points_at_several_before_the_item_sent_last(self) -> None:
        text = "send all but the second one"
        refused = str(refusal(BEACH, _why(text), _said(text, *FORM_ASKS), [POTTERY, LIBRARY]))
        assert refused == (
            "That isn't recorded: “Send the Beach cleanup form” wasn't the last thing GAIA sent "
            "before their message. Here several holds: call answer_open_item again with "
            "anchor='several' if their words answer it."
        )


class TestARefusalSaysWhatWouldHold:
    def test_a_wrong_reason_names_the_one_that_holds(self) -> None:
        said = _said("yeah reconnect it", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert str(refusal(WHOOP, _why("yeah reconnect it", "named"), said)).endswith(
            "Here follows holds: call answer_open_item again with anchor='follows' if their words answer it."
        )

    def test_with_no_reason_holding_it_says_to_ask(self) -> None:
        said = _said("yes that's fine", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert str(refusal(SNAPCHAT, _why("yes that's fine"), said)).endswith(
            "Nothing ties their message to this item, so leave it waiting: handle what the "
            "message asks for, and ask which item they meant only if it asks for nothing."
        )


class TestOfferedChoices:
    def test_an_answer_must_be_one_of_the_choices_it_offered(self) -> None:
        said = _said("that snapchat thing was me", *ASKED_SNAPCHAT_THEN_WHOOP)
        missing = refusal(SNAPCHAT, _why("that snapchat thing was me", "named"), said)
        other = refusal(SNAPCHAT, _why("that snapchat thing was me", "named", choice="Maybe"), said)
        assert "Yes, it was mine" in str(missing) and "Yes, it was mine" in str(other)
        assert (
            refusal(
                SNAPCHAT,
                _why("that snapchat thing was me", "named", choice="yes, it was MINE"),
                said,
            )
            is None
        )


class TestEachRefusalReadsWhole:
    """The agent reads these as they are, so each is pinned whole."""

    def test_words_never_written(self) -> None:
        said = _said("yeah reconnect it", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(WHOOP, _why("No answer provided"), said) == (
            "That isn't recorded: the quote has to be words the user actually wrote in this "
            "message, and they didn't write that. Leave the item waiting."
        )

    def test_a_hand_off_with_no_request_named(self) -> None:
        said = _said(CALENDAR, *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(WHOOP, _why(CALENDAR, handing_off=True), said) == (
            "That isn't recorded: you're also handing off a request from this message. Name "
            "its words in requests, so they aren't read as this answer too."
        )

    def test_request_words_given_as_the_answer(self) -> None:
        said = _said(CALENDAR, *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(WHOOP, _why(CALENDAR, requests=(CALENDAR,)), said) == (
            f"That isn't recorded: those words include the request you're acting on, so they "
            f"don't answer “{WHOOP_QUESTION}”. Quote only the part that answers it, without the "
            "request's words, or leave it waiting."
        )

    def test_each_reason_that_does_not_hold(self) -> None:
        said = _said("yes that's fine", *ASKED_SNAPCHAT_THEN_WHOOP, reply_to="n6")
        assert refusal(SNAPCHAT, _why("yes that's fine", "named"), said) == (
            f"That isn't recorded: the quote doesn't name what “{SNAPCHAT_QUESTION}” is about "
            "(Snapchat). Nothing ties their message to this item, so leave it waiting: "
            "handle what the message asks for, and ask which item they meant only if it asks "
            "for nothing."
        )
        assert refusal(SNAPCHAT, _why("yes that's fine"), said) == (
            f"That isn't recorded: “{SNAPCHAT_QUESTION}” wasn't the last thing GAIA sent before "
            "their message. Nothing ties their message to this item, so leave it waiting: "
            "handle what the message asks for, and ask which item they meant only if it asks "
            "for nothing."
        )
        assert refusal(SNAPCHAT, _why("yes that's fine", "reply_to"), said) == (
            f"That isn't recorded: their message isn't a reply to “{SNAPCHAT_QUESTION}”. "
            "Nothing ties their message to this item, so leave it waiting: handle what the "
            "message asks for, and ask which item they meant only if it asks for nothing."
        )
        assert str(refusal(WHOOP, _why("yes that's fine", "named"), said)).endswith(
            " Here follows or reply_to holds: call answer_open_item again with "
            "anchor='follows' if their words answer it."
        )

    def test_a_choice_not_offered(self) -> None:
        said = _said("that snapchat thing was me", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(
            SNAPCHAT, _why("that snapchat thing was me", "named", choice="Maybe"), said
        ) == (
            f"That isn't recorded: “{SNAPCHAT_QUESTION}” offered “Yes, it was mine” or “No, it "
            "wasn't”; pass the one they chose in choice."
        )


class TestEdges:
    def test_once_the_user_spoke_after_it_the_item_is_not_followed(self) -> None:
        earlier = UserMessage(id="m8", text="hold on", surface=ConversationSource.IMESSAGE)
        said = _said("yeah reconnect it", *ASKED_SNAPCHAT_THEN_WHOOP, earlier)
        assert refusal(WHOOP, _why("yeah reconnect it"), said) is not None

    def test_a_blank_reply_after_the_item_does_not_count_as_sent(self) -> None:
        blank = Reply(id="r1", reply_id="r1", attempt_id="a1", text="  ")
        said = _said("yeah reconnect it", *ASKED_SNAPCHAT_THEN_WHOOP, blank)
        assert refusal(WHOOP, _why("yeah reconnect it"), said) is None

    def test_answer_words_touching_the_request_still_answer(self) -> None:
        said = _said("yes,add dune 3", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(WHOOP, _why("yes,", requests=("add dune 3",)), said) is None

    def test_a_request_ending_where_the_answer_starts_leaves_it_standing(self) -> None:
        said = _said("add dune 3,yes", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(WHOOP, _why(",yes", requests=("add dune 3",)), said) is None

    def test_an_item_with_no_stored_name_is_refused_without_one(self) -> None:
        unnamed = OpenItem(
            id="q0",
            kind=OpenItemKind.QUESTION,
            owner="todo:t",
            summary="Which one?",
            created_at=NOW,
            expires_at=None,
        )
        said = _said("the first", _asked("Which one?", "n1"))
        assert refusal(unnamed, _why("the first", "named"), said) == (
            "That isn't recorded: the quote doesn't name what “Which one?” is about. Here "
            "follows holds: call answer_open_item again with anchor='follows' if their words "
            "answer it."
        )

    def test_words_found_outside_the_request_too_still_answer(self) -> None:
        said = _said("yes add yes dune", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(WHOOP, _why("yes", requests=("add yes dune",)), said) is None
        assert refusal(WHOOP, _why("yes", requests=("yes add yes dune",)), said) is not None


class TestWholeWords:
    """Review on #2278: a quote or a name cut from inside another word is no match."""

    def test_a_quote_inside_another_word_is_not_their_words(self) -> None:
        said = _said("I don't know", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert "didn't write" in str(refusal(WHOOP, _why("no"), said))

    def test_a_name_inside_another_word_names_nothing(self) -> None:
        linear = OpenItem(
            id="ap-lin",
            kind=OpenItemKind.APPROVAL,
            owner="this chat",
            summary="Create a Linear issue",
            created_at=NOW,
            expires_at=None,
            about="Linear",
        )
        said = _said("nonlinear thinking, sure", _asked("Can I create it?", "n1"))
        assert "doesn't name" in str(
            refusal(linear, _why("nonlinear thinking, sure", "named"), said)
        )

    def test_punctuation_beside_a_quote_still_counts(self) -> None:
        said = _said("yes,add dune 3", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(WHOOP, _why("yes", requests=("add dune 3",)), said) is None


class TestAReplyToAnOldMessage:
    def test_the_replied_message_counts_even_beyond_the_window_read(self) -> None:
        """Review on #2278: a reply to an approval asked long ago was refused because the entry fell outside the window."""
        asked_long_ago = _asked(SNAPCHAT_QUESTION, "n-old")
        message = UserMessage(
            id="m9", text="it was me", surface=ConversationSource.IMESSAGE, reply_to="n-old"
        )
        said = SaidTurn(
            message=message, before=(_asked(WHOOP_QUESTION, "n6"),), replied=asked_long_ago
        )
        why = _why("it was me", "reply_to", choice="Yes, it was mine")
        assert refusal(SNAPCHAT, why, said) is None


class TestReviewRoundTwo:
    def test_a_message_sent_before_the_item_was_asked_answers_nothing(self) -> None:
        """Review on #2278: an older "yes gmail" could approve a Gmail approval asked after it."""
        said = SaidTurn(
            message=UserMessage(id="m2", text="yes gmail", surface=ConversationSource.IMESSAGE),
            before=(),
            at=datetime(2026, 12, 14, 11, 0, tzinfo=UTC),
        )
        assert "before" in str(refusal(SEND, _why("yes gmail", "named"), said))

    def test_a_request_found_twice_overlapping_covers_both_places(self) -> None:
        """Review on #2278: an overlapping second occurrence of a request was missed."""
        said = _said("say yes say yes say yes", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert "request" in str(refusal(WHOOP, _why("yes", requests=("say yes say yes",)), said))
        lead = _said("yes, say yes say yes", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(WHOOP, _why("yes", requests=("say yes say yes",)), lead) is None

    def test_a_reason_two_open_items_share_ties_the_message_to_neither(self) -> None:
        """Review on #2278: two questions worded alike both matched the notice the user replied after."""
        twin = OpenItem(
            id="q-twin",
            kind=OpenItemKind.QUESTION,
            owner="todo:t3",
            summary=WHOOP_QUESTION,
            created_at=NOW,
            expires_at=None,
        )
        said = _said("yeah reconnect it", *ASKED_SNAPCHAT_THEN_WHOOP)
        refused = refusal(WHOOP, _why("yeah reconnect it"), said, rivals=(twin,))
        assert "more than one" in str(refused)
        assert refusal(WHOOP, _why("yeah reconnect it"), said, rivals=(SNAPCHAT,)) is None


class TestRoundTwoWording:
    def test_an_earlier_message_reads_whole_and_the_same_moment_still_answers(self) -> None:
        def at(minute: int) -> SaidTurn:
            return SaidTurn(
                message=UserMessage(id="m2", text="yes gmail", surface=ConversationSource.IMESSAGE),
                before=(),
                at=NOW.replace(minute=minute),
            )

        assert refusal(SEND, _why("yes gmail", "named"), at(0)) is None
        late = OpenItem(
            id="ap1",
            kind=OpenItemKind.APPROVAL,
            owner="this chat",
            summary="Email Bob about Q3",
            created_at=NOW.replace(minute=1),
            expires_at=None,
            about="Gmail",
        )
        assert refusal(late, _why("yes gmail", "named"), at(0)) == (
            "That isn't recorded: their message came before “Email Bob about Q3” was asked, so "
            "it can't answer it. Leave it waiting."
        )

    def test_a_shared_reason_reads_whole(self) -> None:
        twin = OpenItem(
            id="q-twin",
            kind=OpenItemKind.QUESTION,
            owner="todo:t3",
            summary=WHOOP_QUESTION,
            created_at=NOW,
            expires_at=None,
        )
        said = _said("yeah reconnect it", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(WHOOP, _why("yeah reconnect it"), said, rivals=(twin, SNAPCHAT)) == (
            f"That isn't recorded: that reason fits more than one item (“{WHOOP_QUESTION}” or "
            f"“{WHOOP_QUESTION}”), so ask them which they meant."
        )

    @pytest.mark.regression
    def test_a_quote_naming_another_open_item_points_at_it(self) -> None:
        """Regression: "No, skip the Sunday groceries one" aimed at the errands draft was refused, and the agent said it skipped."""
        errands, groceries = (
            OpenItem(
                id=approval_id,
                kind=OpenItemKind.WORKFLOW_DRAFT,
                owner="workflow:wf1",
                summary=f"Create the workflow “{title}”",
                created_at=NOW,
                expires_at=None,
                titles=(title,),
            )
            for approval_id, title in (
                ("ap-errands", "Saturday errands"),
                ("ap-groc", "Sunday groceries"),
            )
        )
        words = "No, skip the Sunday groceries one"
        said = _said(words, *ASKED_SNAPCHAT_THEN_WHOOP)
        assert refusal(errands, _why(words, "named"), said, rivals=(groceries,)) == (
            "That isn't recorded: the quote doesn't name what “Create the workflow “Saturday "
            "errands”” is about (Saturday errands). Their words fit “Create the workflow “Sunday "
            "groceries”” instead: call answer_open_item again with item_id='ap-groc' if that is "
            "the one they answered."
        )

    def test_an_item_asked_after_the_message_is_no_rival(self) -> None:
        """Review on #2278: a later approval about the same app made an earlier one look ambiguous."""
        message = UserMessage(id="m2", text="yes gmail", surface=ConversationSource.IMESSAGE)
        said = SaidTurn(message=message, before=(), at=NOW.replace(minute=5))
        later = OpenItem(
            id="ap2",
            kind=OpenItemKind.APPROVAL,
            owner="this chat",
            summary="Email Sam",
            created_at=NOW.replace(minute=6),
            expires_at=None,
            about="Gmail",
        )
        earlier = OpenItem(
            id="ap3",
            kind=OpenItemKind.APPROVAL,
            owner="this chat",
            summary="Email Ann",
            created_at=NOW.replace(minute=1),
            expires_at=None,
            about="Gmail",
        )
        assert refusal(SEND, _why("yes gmail", "named"), said, rivals=(later,)) is None
        assert "more than one" in str(
            refusal(SEND, _why("yes gmail", "named"), said, rivals=(earlier,))
        )


class TestLoadSaidTurn:
    @staticmethod
    def _log(
        monkeypatch: pytest.MonkeyPatch, replied: Entry, window: list[LoggedEntry], old: list[Entry]
    ) -> list[dict[str, object]]:
        """Serve the window, the replied-to entry and the old work, recording each task read."""
        task_reads: list[dict[str, object]] = []

        async def read_log(
            conversation_id: str, *, user_id: str, **kwargs: object
        ) -> list[LoggedEntry]:
            if kwargs.get("ids") == ["r1"]:
                return [LoggedEntry(seq=3, at=NOW, entry=replied)]
            return window

        async def read_task_entries(
            conversation_id: str, *, user_id: str, through_seq: int, task_ids: tuple[str, ...]
        ) -> list[LoggedEntry]:
            task_reads.append(
                {
                    "conversation": conversation_id,
                    "user": user_id,
                    "through": through_seq,
                    "tasks": task_ids,
                }
            )
            return [LoggedEntry(seq=n, at=NOW, entry=entry) for n, entry in enumerate(old, 2)]

        monkeypatch.setattr(conversation_log_repository, "read_log", read_log)
        monkeypatch.setattr(conversation_log_repository, "read_task_entries", read_task_entries)
        return task_reads

    async def test_the_work_a_replied_to_narration_covers_is_read_by_its_task_outside_the_window(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A reply to an old narration lost its WorkFinished to the 40-entry window and was refused."""
        narration = Reply(id="r1", reply_id="rr1", attempt_id="a1", text="…", narrates=("t1",))
        old_work = WorkFinished(
            id="wf1", task_id="t1", outcome=WorkOutcome.DONE, report="Which calendar?"
        )
        recent = Notice(id="n5", text="Later.", origin="question")
        recent_too = Notice(id="n6", text="Later still.", origin="question")
        asked = UserMessage(id="u9", text="Work", reply_to="r1", surface=ConversationSource.WEB)
        window = [
            LoggedEntry(seq=80, at=NOW, entry=recent),
            LoggedEntry(seq=85, at=NOW, entry=recent_too),
            LoggedEntry(seq=90, at=NOW, entry=asked),
        ]
        reads = self._log(monkeypatch, narration, window, [old_work])

        said = await load_said_turn("c1", "u", 90)

        assert said is not None
        assert said.before == (old_work, recent, recent_too)
        assert reads == [{"conversation": "c1", "user": "u", "through": 90, "tasks": ("t1",)}]

    async def test_work_already_in_the_window_is_not_listed_twice(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        narration = Reply(id="r1", reply_id="rr1", attempt_id="a1", text="…", narrates=("t1",))
        work = WorkFinished(id="wf1", task_id="t1", outcome=WorkOutcome.DONE, report="q")
        asked = UserMessage(id="u9", text="Work", reply_to="r1", surface=ConversationSource.WEB)
        window = [LoggedEntry(seq=80, at=NOW, entry=work), LoggedEntry(seq=90, at=NOW, entry=asked)]
        self._log(monkeypatch, narration, window, [work])

        said = await load_said_turn("c1", "u", 90)

        assert said is not None and said.before == (work,)

    @pytest.mark.parametrize(
        "replied",
        [
            Notice(id="r1", text="Which calendar?", origin="question"),
            Reply(id="r1", reply_id="rr1", attempt_id="a1", text="…"),
        ],
        ids=["not-a-narration", "narrating-nothing"],
    )
    async def test_a_reply_that_narrates_no_work_reads_no_task(
        self, monkeypatch: pytest.MonkeyPatch, replied: Entry
    ) -> None:
        asked = UserMessage(id="u9", text="Work", reply_to="r1", surface=ConversationSource.WEB)
        reads = self._log(monkeypatch, replied, [LoggedEntry(seq=90, at=NOW, entry=asked)], [])

        assert await load_said_turn("c1", "u", 90) is not None
        assert reads == []
