"""The written message is the brief's one text; each surface frames it, none rewrites it."""

import pytest
from tests.briefing_factories import make_briefing_payload

from app.config.settings import settings
from app.constants.briefing import BriefingKind
from app.models.brief_payload_models import NewStamp
from app.models.conversation_log_models import NoticeLink
from app.services.briefing import message as briefing_message
from app.services.briefing.message import (
    brief_links,
    brief_message,
    chat_text,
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
    def test_the_title_and_headline_lead_then_the_message_ends_the_post(self) -> None:
        brief = make_briefing_payload(
            date="2026-11-30", headline="The deck, then Sequoia", message=_MESSAGE
        )

        assert split_message_bubbles(chat_text(BriefingKind.DAILY, brief)) == [
            "Your daily brief \u00b7 Mon, Nov 30\nThe deck, then Sequoia",
            _MESSAGE,
        ]

    def test_the_full_brief_is_a_button_never_a_line_of_text(self) -> None:
        assert brief_links(_BRIEF, _LINK) == (NoticeLink(label="Open briefing", url=_LINK),)
        assert brief_links(_BRIEF, None) == ()

    def test_the_message_keeps_its_line_breaks(self) -> None:
        text = chat_text(BriefingKind.DAILY, _BRIEF)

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
        text = chat_text(BriefingKind.DAILY, make_briefing_payload(message=self._LINKED))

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
class TestNewStamp:
    _STAMP = NewStamp(city="Lima", country="Peru", collected=3, total=85)

    def test_a_new_stamp_is_a_button_and_the_message_stays_as_written(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Code once wrote "New stamp: Lima, Peru. 3 of 85 collected." under GAIA's message."""
        monkeypatch.setattr(settings, "FRONTEND_URL", "https://app.example")
        payload = make_briefing_payload(message=_MESSAGE, new_stamp=self._STAMP)

        [stamps] = brief_links(payload, None)
        assert stamps.label == "See your stamps"
        assert stamps.url == "https://app.example/settings/postmarks"
        assert chat_text(BriefingKind.DAILY, payload).endswith(_MESSAGE)
        assert preheader(payload) == preheader(_BRIEF)

    def test_no_code_greeting_opens_the_message(self) -> None:
        """The voice greets the reader in its own words; code once prefixed "Good morning, Priya."."""
        payload = make_briefing_payload(
            message=_MESSAGE, recipient_name="Priya Shah", generated_at="7:05 AM"
        )

        assert chat_text(BriefingKind.DAILY, payload).endswith(_MESSAGE)
        assert not briefing_message.notification_body(payload).count("Good morning")
