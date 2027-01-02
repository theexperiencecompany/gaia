"""What code checks before an open item takes the chat agent's answer: its facts, never what the words mean."""

from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from app.constants.chat import ConversationSource
from app.db.repositories.conversation_log import conversation_log_repository
from app.models.conversation_log_models import Entry, LoggedEntry, Notice, UserMessage
from app.services.hil.answer_check import (
    Justification,
    SaidTurn,
    asked_later_refusal,
    called,
    choice_refusal,
    load_said_turn,
    words_refusal,
)
from app.services.hil.errors import OpenItemRefusedError
from app.services.hil.open_items import OpenItem, OpenItemKind

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
CALENDAR = "Can u add calendar events for doomsday and dune 3"

WHOOP = OpenItem(
    id="q-whoop",
    kind=OpenItemKind.QUESTION,
    owner="todo:t1",
    summary="WHOOP is no longer available. Can you reconnect it?",
    created_at=NOW,
    expires_at=None,
    about="WHOOP",
)
SNAPCHAT = replace(
    WHOOP,
    id="q-snap",
    summary="Was the Snapchat login from Surat yours?",
    about="Snapchat",
    choices=("Yes, it was mine", "No, it wasn't"),
)
BEACH, POTTERY, LIBRARY = FORMS = tuple(
    replace(
        WHOOP,
        id=f"ap{number}",
        kind=OpenItemKind.APPROVAL,
        summary=f"Send the {name} form",
        about=name,
        titles=("Click Send",),
        number=number,
    )
    for number, name in ((1, "Beach cleanup"), (2, "Pottery workshop"), (4, "Library feedback"))
)


def _said(text: str, at: datetime | None = None) -> SaidTurn:
    message = UserMessage(id="m9", text=text, surface=ConversationSource.IMESSAGE)
    return SaidTurn(message=message, at=at)


class TestTheUsersWords:
    @pytest.mark.parametrize("words", ["Yeah   RECONNECT it", "yeah"])
    def test_a_quote_from_their_message_stands(self, words: str) -> None:
        assert words_refusal(WHOOP, Justification(words), _said("yeah reconnect it")) is None

    @pytest.mark.parametrize(
        "words", ["No answer provided", "[You already sent the user this message: hi]", "", "no"]
    )
    def test_words_they_never_wrote_are_refused(self, words: str) -> None:
        assert words_refusal(WHOOP, Justification(words), _said("yeah I know, reconnect it")) == (
            "That isn't recorded: the quote has to be words the user actually wrote in this "
            "message, and they didn't write that. Leave the item waiting."
        )

    def test_a_request_named_in_words_they_never_wrote_is_refused(self) -> None:
        why = Justification("yeah reconnect it", requests=("add Dune 3",))
        assert "didn't write" in str(words_refusal(WHOOP, why, _said("yeah reconnect it")))

    def test_a_message_sent_before_the_item_was_asked_answers_nothing(self) -> None:
        """Review on #2278: an older "yes gmail" could approve a Gmail approval asked after it."""
        late = replace(WHOOP, created_at=NOW.replace(minute=1))
        assert asked_later_refusal(late, _said("yes", NOW)) == (
            f"That isn't recorded: their message came before “{WHOOP.summary}” was asked, so "
            "it can't answer it. Leave it waiting."
        )
        assert asked_later_refusal(WHOOP, _said("yes", NOW)) is None
        assert asked_later_refusal(replace(late, created_at=None), _said("yes", NOW)) is None
        assert asked_later_refusal(late, _said("yes")) is None


class TestARequestIsNoAnswer:
    def test_words_the_agent_acts_on_as_a_request_answer_nothing(self) -> None:
        """Regression (2026-12-14): the whole calendar request was handed to two waiting questions."""
        why = Justification(CALENDAR, requests=(CALENDAR,))
        assert words_refusal(WHOOP, why, _said(CALENDAR)) == (
            "That isn't recorded: those words include the request you're acting on, so they "
            f"don't answer “{WHOOP.summary}”. Quote only the part that answers it, without the "
            "request's words, or leave it waiting."
        )

    def test_a_hand_off_beside_the_answer_must_name_its_request(self) -> None:
        assert words_refusal(WHOOP, Justification(CALENDAR, handing_off=True), _said(CALENDAR)) == (
            "That isn't recorded: you're also handing off a request from this message. Name "
            "its words in requests, so they aren't read as this answer too."
        )

    @pytest.mark.parametrize(
        ("text", "words", "request_"),
        [
            ("yeah reconnect whoop, and add Dune 3", "yeah reconnect whoop", "add Dune 3"),
            ("yes,add dune 3", "yes,", "add dune 3"),
            ("yes,add dune 3", "yes", "add dune 3"),
            ("add dune 3,yes", ",yes", "add dune 3"),
            ("yes add yes dune", "yes", "add yes dune"),
            ("yes, say yes say yes", "yes", "say yes say yes"),
        ],
    )
    def test_an_answer_beside_a_request_stands(self, text: str, words: str, request_: str) -> None:
        why = Justification(words, requests=(request_,), handing_off=True)
        assert words_refusal(WHOOP, why, _said(text)) is None

    @pytest.mark.parametrize(
        ("text", "request_"),
        [("yes add yes dune", "yes add yes dune"), ("say yes say yes say yes", "say yes say yes")],
    )
    def test_words_found_only_inside_the_request_answer_nothing(
        self, text: str, request_: str
    ) -> None:
        """Review on #2278: an overlapping second occurrence of a request was missed."""
        assert "request" in str(
            words_refusal(WHOOP, Justification("yes", requests=(request_,)), _said(text))
        )


class TestWhichItem:
    """One message may decide several items, so the agent says which each answer is for by name."""

    @pytest.mark.parametrize(
        "name", ["Library feedback", "my library feedback, please", LIBRARY.summary]
    )
    @pytest.mark.parametrize("number", [4, None])
    def test_its_name_or_its_summary_finds_it(self, name: str, number: int | None) -> None:
        assert called(FORMS, name, number) is LIBRARY

    @pytest.mark.parametrize("name", ["Pottery workshop", "the pottery one", "Click Send", ""])
    def test_a_number_that_is_not_the_item_it_names_is_refused(self, name: str) -> None:
        """Found on the real model: told all but Pottery, the agent declined Library by mistake."""
        with pytest.raises(OpenItemRefusedError) as refused:
            called(FORMS, name, 4)
        assert str(refused.value) == (
            f"That isn't recorded: [4] is “Library feedback”, not “{name}”. If their "
            "message says 4, they mean “Library feedback”: call again with [4] and that name. "
            "Change the number only if they said the name."
        )

    def test_a_number_no_item_has_is_refused(self) -> None:
        with pytest.raises(OpenItemRefusedError, match=r"^No \[3\] is waiting in this chat\.$"):
            called(FORMS, "Library feedback", 3)

    def test_a_number_made_up_for_a_question_takes_nothing_from_its_name(self) -> None:
        """Found on the real model: a question carries no number, and the model gave it one."""
        assert called([WHOOP, SNAPCHAT, BEACH], "Snapchat", 7) is SNAPCHAT
        with pytest.raises(OpenItemRefusedError, match="is “Beach cleanup”, not “Snapchat”"):
            called([WHOOP, SNAPCHAT, BEACH], "Snapchat", 1)

    def test_a_name_no_item_has_is_refused(self) -> None:
        with pytest.raises(OpenItemRefusedError) as refused:
            called(FORMS, "Book club")
        assert str(refused.value) == (
            "Nothing waiting here is called “Book club”. Copy the name from its line."
        )

    def test_a_name_the_others_share_does_not_tell_which_it_is(self) -> None:
        bob, ann = mails = [
            replace(BEACH, id=f"m{n}", number=n, summary=f"Email {who}", about="Gmail", titles=())
            for n, who in ((1, "Bob"), (2, "Ann"))
        ]
        with pytest.raises(OpenItemRefusedError, match="is “Email Bob”, not “Gmail”"):
            called(mails, "Gmail", 1)
        assert called(mails, "Email Bob", 1) is bob
        assert called(mails, "Email Ann") is ann

    def test_a_question_cut_short_is_found_unless_two_read_so(self) -> None:
        unnamed = replace(WHOOP, about=None)
        assert called([unnamed, SNAPCHAT], "WHOOP is no longer available") is unnamed
        with pytest.raises(OpenItemRefusedError, match="^More than one item here is called"):
            called([unnamed, replace(unnamed, id="q-twin")], "WHOOP is no longer available")

    def test_two_that_read_alike_are_told_apart_by_number(self) -> None:
        twin = replace(BEACH, id="ap9", number=9)
        assert called([BEACH, twin], BEACH.summary, 9) is twin


class TestOfferedChoices:
    @pytest.mark.parametrize("choice", [None, "Maybe"])
    def test_an_answer_must_be_one_of_the_choices_it_offered(self, choice: str | None) -> None:
        why = Justification("that was me", choice=choice)
        assert choice_refusal(SNAPCHAT, why.choice) == (
            f"That isn't recorded: “{SNAPCHAT.summary}” offered “Yes, it was mine” or “No, it "
            "wasn't”; pass the one they chose in choice."
        )

    def test_a_choice_it_offered_stands_in_any_case(self) -> None:
        why = Justification("that was me", choice="yes, it was MINE")
        assert choice_refusal(SNAPCHAT, why.choice) is None


class TestLoadSaidTurn:
    async def _load(
        self, monkeypatch: pytest.MonkeyPatch, *logged: Entry
    ) -> tuple[SaidTurn | None, AsyncMock]:
        entries = [LoggedEntry(seq=90, at=NOW, entry=entry) for entry in logged]
        read = AsyncMock(return_value=entries)
        monkeypatch.setattr(conversation_log_repository, "read_log", read)
        return await load_said_turn("c1", "u", 90), read

    async def test_the_users_message_at_that_seq_is_read_alone(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        message = UserMessage(id="u9", text="Work", surface=ConversationSource.WEB)
        said, read = await self._load(monkeypatch, message)
        assert said == SaidTurn(message=message, at=NOW)
        read.assert_awaited_once_with("c1", user_id="u", after_seq=89, through_seq=90)

    async def test_what_is_not_the_users_message_is_no_turn(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        notice = Notice(id="n9", text="Later.", origin="question")
        assert (await self._load(monkeypatch, notice))[0] is None
        assert (await self._load(monkeypatch))[0] is None
