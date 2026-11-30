"""The written message is the brief's one text; each surface frames it, none rewrites it."""

import pytest
from tests.briefing_factories import make_briefing_payload

from app.constants.briefing import BriefingKind
from app.models.brief_payload_models import NewStamp
from app.services.briefing import message as briefing_message
from app.services.briefing.message import (
    brief_message,
    chat_text,
    delivered_message,
    email_subject,
    preheader,
)
from app.utils.message_breaks import split_message_bubbles
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER

_LINK = "https://heygaia.io/brief/brief_1"
_MESSAGE = "Priya's deck is waiting on you.\n\nSequoia at 11:00.\nThen lunch with Dhruv."
_BRIEF = make_briefing_payload(headline="The deck, then Sequoia", message=_MESSAGE)


@pytest.mark.unit
class TestBriefTitle:
    @pytest.mark.parametrize(
        ("kind", "on", "title"),
        [
            (BriefingKind.DAILY, "2026-11-30", "Your daily brief \u00b7 Mon, Nov 30"),
            (BriefingKind.WEEKLY, "2026-11-29", "Your weekly digest \u00b7 Nov 23-29"),
            (BriefingKind.WEEKLY, "2026-12-06", "Your weekly digest \u00b7 Nov 30-Dec 6"),
        ],
    )
    def test_the_title_says_which_brief_it_is_and_its_day_or_week(
        self, kind: BriefingKind, on: str, title: str
    ) -> None:
        """Regression: the title was the headline, so nothing said it was the daily brief."""
        assert briefing_message.brief_title(kind, make_briefing_payload(date=on)) == title

    def test_the_notification_body_opens_on_the_headline_then_the_message(self) -> None:
        assert briefing_message.notification_body(_BRIEF) == f"The deck, then Sequoia\n\n{_MESSAGE}"


@pytest.mark.unit
class TestChatText:
    def test_the_title_and_headline_lead_then_the_message_follows_with_the_link(self) -> None:
        brief = make_briefing_payload(
            date="2026-11-30", headline="The deck, then Sequoia", message=_MESSAGE
        )

        text = chat_text(BriefingKind.DAILY, brief, _LINK)

        assert split_message_bubbles(text) == [
            "Your daily brief \u00b7 Mon, Nov 30\nThe deck, then Sequoia",
            f"{_MESSAGE}\n\nFull brief: {_LINK}",
        ]

    def test_without_a_link_the_message_ends_the_post(self) -> None:
        brief = make_briefing_payload(
            date="2026-11-30", headline="The deck, then Sequoia", message=_MESSAGE
        )

        assert split_message_bubbles(chat_text(BriefingKind.DAILY, brief, None)) == [
            "Your daily brief \u00b7 Mon, Nov 30\nThe deck, then Sequoia",
            _MESSAGE,
        ]

    def test_the_message_keeps_its_line_breaks(self) -> None:
        text = chat_text(BriefingKind.DAILY, _BRIEF, _LINK)

        assert text.split(NEW_MESSAGE_BREAKER)[1].startswith(_MESSAGE)


@pytest.mark.unit
class TestEmailSubject:
    @pytest.mark.parametrize(
        ("kind", "subject"),
        [
            (BriefingKind.DAILY, "Daily brief, Wed Oct 14: The deck, then Sequoia"),
            (BriefingKind.WEEKLY, "Weekly digest, Wed Oct 14: The deck, then Sequoia"),
        ],
    )
    def test_every_subject_opens_on_its_kind_and_day_then_says_the_headline(
        self, kind: BriefingKind, subject: str
    ) -> None:
        brief = make_briefing_payload(date="2026-10-14", headline="The deck, then Sequoia")

        assert email_subject(kind, brief) == subject


@pytest.mark.unit
class TestPreheader:
    def test_the_message_reads_as_one_preview_line(self) -> None:
        assert preheader(_BRIEF) == (
            "Priya's deck is waiting on you. Sequoia at 11:00. Then lunch with Dhruv."
        )


@pytest.mark.unit
class TestLinkedPhrases:
    _LINKED = "The [venue shortlist](https://heygaia.link/v1) is ready.\nPick one."

    def test_chat_keeps_the_markdown_link_each_bot_renders_natively(self) -> None:
        text = chat_text(BriefingKind.DAILY, make_briefing_payload(message=self._LINKED), _LINK)

        assert "The [venue shortlist](https://heygaia.link/v1) is ready." in text

    def test_the_preview_line_shows_the_phrase_without_its_url(self) -> None:
        assert preheader(make_briefing_payload(message=self._LINKED)) == (
            "The venue shortlist is ready. Pick one."
        )


@pytest.mark.unit
class TestBriefMessage:
    @pytest.mark.parametrize("message", [None, ""])
    def test_a_brief_without_a_message_raises_instead_of_sending_nothing(
        self, message: str | None
    ) -> None:
        with pytest.raises(ValueError, match="2026-10-14"):
            brief_message(make_briefing_payload(date="2026-10-14", message=message))

    def test_a_written_message_is_returned_as_written(self) -> None:
        assert brief_message(_BRIEF) == _MESSAGE


@pytest.mark.unit
class TestNewStampLine:
    _STAMP = NewStamp(city="Lima", country="Peru", collected=3, total=85)

    def test_a_new_stamp_follows_the_message_on_every_surface(self) -> None:
        payload = make_briefing_payload(message=_MESSAGE, new_stamp=self._STAMP)

        delivered = delivered_message(payload)

        assert delivered.startswith(f"{_MESSAGE}\n\nNew stamp: Lima, Peru. 3 of 85 collected. ")
        assert delivered.endswith("/settings/postmarks)")
        assert delivered in chat_text(BriefingKind.DAILY, payload, _LINK)
        assert preheader(payload).endswith("3 of 85 collected. See your stamps")
        assert brief_message(payload) == _MESSAGE

    def test_without_a_new_stamp_the_message_is_delivered_as_written(self) -> None:
        assert delivered_message(_BRIEF) == _MESSAGE


@pytest.mark.unit
class TestGreeting:
    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("at", "greeting"),
        [
            ("7:05 AM", "Good morning, Priya."),
            ("1:30 PM", "Good afternoon, Priya."),
            ("6:00 PM", "Good evening, Priya."),
        ],
    )
    def test_every_surface_opens_on_a_greeting_by_first_name_for_the_hour(
        self, at: str, greeting: str
    ) -> None:
        """Regression: briefs opened cold, never greeting the reader."""
        payload = make_briefing_payload(
            message=_MESSAGE, recipient_name="Priya Shah", generated_at=at
        )

        assert delivered_message(payload) == f"{greeting}\n\n{_MESSAGE}"

    @pytest.mark.parametrize(
        ("at", "name", "greeting"),
        [
            ("12:00 AM", "Priya", "Good morning, Priya."),
            ("12:00 PM", "Mary Ann Lee", "Good afternoon, Mary."),
            ("5:00 PM", "Priya", "Good evening, Priya."),
        ],
    )
    def test_each_greeting_starts_on_its_hour_and_names_the_first_name(
        self, at: str, name: str, greeting: str
    ) -> None:
        payload = make_briefing_payload(message=_MESSAGE, recipient_name=name, generated_at=at)

        assert delivered_message(payload) == f"{greeting}\n\n{_MESSAGE}"

    def test_a_reader_with_no_name_is_greeted_without_one(self) -> None:
        payload = make_briefing_payload(message=_MESSAGE, generated_at="9:00 AM")

        assert delivered_message(payload) == f"Good morning.\n\n{_MESSAGE}"
