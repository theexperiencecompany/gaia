"""What code checks before an open item takes the chat agent's answer: the user's words, the request they are, and why this item."""

from datetime import UTC, datetime

import pytest

from app.constants.chat import ConversationSource
from app.models.conversation_log_models import (
    ApprovalRequested,
    Entry,
    Notice,
    Reply,
    UserMessage,
)
from app.models.hil_models import ApprovalDescription
from app.services.hil.answer_check import Anchor, Justification, SaidTurn, refusal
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
    return SaidTurn(message=message, before=tuple(before))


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
    @pytest.mark.regression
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

    def test_an_approval_asked_last_is_followed(self) -> None:
        asked = ApprovalRequested(
            id="approval:ap1",
            task_id="t1",
            approval_id="ap1",
            description=ApprovalDescription(
                action="Send an email",
                headline="Email Bob",
                question="Can I email Bob?",
                confirm="send it",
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


class TestARefusalSaysWhatWouldHold:
    def test_a_wrong_reason_names_the_one_that_holds(self) -> None:
        said = _said("yeah reconnect it", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert str(refusal(WHOOP, _why("yeah reconnect it", "named"), said)).endswith(
            "Here follows holds: call answer_open_item again with anchor='follows' if their words answer it."
        )

    def test_with_no_reason_holding_it_says_to_ask(self) -> None:
        said = _said("yes that's fine", *ASKED_SNAPCHAT_THEN_WHOOP)
        assert str(refusal(SNAPCHAT, _why("yes that's fine"), said)).endswith(
            "No reason holds here, so ask them."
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
