"""The quiet note: what a brief says when nothing new needs the reader, and how a quiet goes on."""

from collections.abc import Iterator
import datetime as dt
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock

from pydantic import ValidationError
import pytest
from tests.briefing_factories import make_briefing_payload
from tests.factories import make_user_id
from tests.helpers import captured_wide_event
import time_machine

from app.agents.llm.client import metered_config
from app.agents.llm.exceptions import MalformedStructuredOutputError
from app.agents.prompts.brief_quiet_prompts import build_quiet_note_prompt
from app.agents.prompts.briefing_prompts import voice_correction_note
from app.constants.briefing import DAILY_KICKER, MAX_VOICE_ATTEMPTS, BriefForm, BriefingKind
from app.constants.integrations import ReadReason
from app.db.repositories.briefings import briefing_repository
from app.models.brief_document_models import BriefingModel
from app.models.brief_payload_models import BriefingMood, QuietVoice, UnreadSource
from app.models.user_models import UserDocument
from app.services import checked_call
from app.services.briefing import quiet_note
from app.services.briefing.calendar_read import CalendarGap
from app.services.briefing.clock import UserClock, resolve_clock
from app.services.briefing.errors import BriefingGenerationError
from app.services.briefing.kinds import KIND_SPECS
from app.services.briefing.quiet_note import (
    QuietFacts,
    continued,
    last_was_quiet,
    quiet_fact_lines,
    write_quiet_note,
)

USER_ID = make_user_id()
# Wednesday 14 Oct, 07:05 in Kolkata.
_NOW = datetime(2026, 10, 14, 1, 35, tzinfo=UTC)
_DAILY = KIND_SPECS[BriefingKind.DAILY]
_WEEKLY = KIND_SPECS[BriefingKind.WEEKLY]
_USER = UserDocument(id=USER_ID, email="ada@example.com", name="Ada", timezone="Asia/Kolkata")


@pytest.fixture
def clock() -> Iterator[UserClock]:
    with time_machine.travel(_NOW, tick=False):
        yield resolve_clock("Asia/Kolkata")


def _brief(day: dt.date, form: BriefForm, kind: BriefingKind = BriefingKind.DAILY) -> BriefingModel:
    return BriefingModel(
        id=f"{kind}-{day}",
        user_id=USER_ID,
        date=day,
        kind=kind,
        payload=make_briefing_payload(date=day, form=form),
    )


def _unread(*apps: tuple[str, ReadReason]) -> list[UnreadSource]:
    return [UnreadSource(app=app, reason=reason) for app, reason in apps]


class TestWhatTheQuietNoteIsTold:
    def test_a_quiet_day_is_told_nothing_new_and_a_clear_calendar(self, clock: UserClock) -> None:
        assert quiet_fact_lines(_DAILY, QuietFacts(calendar=None), clock) == [
            "Nothing new needs them today in the apps that were read.",
            "Their calendar is clear today.",
        ]

    def test_a_quiet_week_is_told_of_the_week_ahead(self, clock: UserClock) -> None:
        lines = quiet_fact_lines(_WEEKLY, QuietFacts(calendar=None), clock)

        assert lines[-1] == "Their calendar is clear in the week ahead."

    @pytest.mark.parametrize(
        ("calendar", "line"),
        [
            (CalendarGap.NOT_CONNECTED, "They have no calendar connected."),
            (
                CalendarGap.UNAVAILABLE,
                "Their calendar could not be read, so what is on it is unknown: tell them to "
                "check it.",
            ),
        ],
    )
    def test_a_calendar_that_was_not_read_is_never_called_clear(
        self, clock: UserClock, calendar: CalendarGap, line: str
    ) -> None:
        assert quiet_fact_lines(_DAILY, QuietFacts(calendar=calendar), clock)[1] == line

    def test_each_unread_app_is_one_fact_and_a_dead_sign_in_outranks_a_failed_read(
        self, clock: UserClock
    ) -> None:
        unread = _unread(
            ("Notion", ReadReason.READ_FAILED),
            ("GitHub", ReadReason.READ_FAILED),
            ("GitHub", ReadReason.SIGNED_OUT),
        )

        lines = quiet_fact_lines(_DAILY, QuietFacts(calendar=None, unread=unread), clock)

        assert lines[2:] == [
            "Not read this time: Notion (GAIA could not read it). Nothing is known about what "
            "it holds.",
            "Not read this time: GitHub (its sign-in expired; it stays unread until they "
            "reconnect it in Settings, Integrations). Nothing is known about what it holds.",
        ]

    def test_a_dead_sign_in_read_first_is_never_replaced_by_a_later_failed_read(
        self, clock: UserClock
    ) -> None:
        unread = _unread(("GitHub", ReadReason.SIGNED_OUT), ("GitHub", ReadReason.READ_FAILED))

        lines = quiet_fact_lines(_DAILY, QuietFacts(calendar=None, unread=unread), clock)

        assert lines[2:] == [
            "Not read this time: GitHub (its sign-in expired; it stays unread until they "
            "reconnect it in Settings, Integrations). Nothing is known about what it holds."
        ]

    def test_overdue_todos_are_counted(self, clock: UserClock) -> None:
        lines = quiet_fact_lines(_DAILY, QuietFacts(calendar=None, overdue=70), clock)

        assert lines[-1] == "70 of their own tasks are past due."

    @pytest.mark.parametrize(
        ("edition_day", "line"),
        [
            (
                date(2026, 10, 13),
                "Their last brief of this kind was a quiet note too; the last full brief went "
                "out yesterday, 1 day(s) ago.",
            ),
            (None, "Their last brief was a quiet note too; no full brief has gone out yet."),
        ],
        ids=["edition-yesterday", "no-edition-ever"],
    )
    def test_a_quiet_that_goes_on_is_told_since_which_brief(
        self, clock: UserClock, edition_day: dt.date | None, line: str
    ) -> None:
        last = _brief(edition_day, BriefForm.EDITION) if edition_day else None
        facts = QuietFacts(calendar=None, still_quiet=True, last_edition=last)

        assert quiet_fact_lines(_DAILY, facts, clock)[1] == line


class TestTheModelWritesTheNote:
    @staticmethod
    def _answers(monkeypatch: pytest.MonkeyPatch, *answers: object) -> AsyncMock:
        asked = AsyncMock(side_effect=list(answers))
        monkeypatch.setattr(checked_call, "ainvoke_structured", asked)
        return asked

    async def test_the_note_is_the_models_words_and_draws_no_edition(
        self, clock: UserClock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked = self._answers(
            monkeypatch, QuietVoice(headline="A quiet Wednesday", message="Nothing new today.")
        )
        monkeypatch.setattr(quiet_note, "untrusted_fence", lambda: "<<FENCE>>")

        async with captured_wide_event() as event:
            note = await write_quiet_note(_USER, clock, _DAILY, QuietFacts(calendar=None))

        [call] = asked.await_args_list
        assert call.args == (
            QuietVoice,
            build_quiet_note_prompt(
                first_name="Ada",
                facts=quiet_fact_lines(_DAILY, QuietFacts(calendar=None), clock),
                fence="<<FENCE>>",
            ),
        )
        assert (call.kwargs["label"], call.kwargs["config"]) == (
            "brief_quiet_note",
            metered_config(USER_ID),
        )
        assert event["brief_quiet_note"]["attempts"] == 1

        assert (note.form, note.kicker, note.headline, note.message, note.mood) == (
            BriefForm.QUIET_NOTE,
            DAILY_KICKER,
            "A quiet Wednesday",
            "Nothing new today.",
            BriefingMood.IDLE,
        )
        assert note.template_family is None

    async def test_a_note_that_leaves_an_unread_app_unnamed_is_sent_back(
        self, clock: UserClock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Founder's rule: the model names what it could not read; code never adds that line."""
        asked = self._answers(
            monkeypatch,
            QuietVoice(headline="Quiet", message="Nothing new today."),
            QuietVoice(headline="Quiet", message="Nothing new, but I couldn't read Notion."),
        )
        unread = _unread(("Notion", ReadReason.READ_FAILED))

        note = await write_quiet_note(
            _USER, clock, _DAILY, QuietFacts(calendar=None, unread=unread)
        )

        assert note.message == "Nothing new, but I couldn't read Notion."
        assert note.sources_unavailable == unread
        retry = asked.await_args_list[1].args[1]
        problem = "the message never names Notion, which was not read; say so in your own words"
        silent = QuietVoice(headline="Quiet", message="Nothing new today.")
        assert retry.endswith(voice_correction_note([problem], silent.model_dump_json()))

    async def test_a_note_still_missing_an_app_after_its_retries_is_kept_as_written(
        self, clock: UserClock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        last = QuietVoice(headline="Quiet", message="Nothing new today.")
        self._answers(monkeypatch, *[last] * MAX_VOICE_ATTEMPTS)
        unread = _unread(("Notion", ReadReason.READ_FAILED))

        note = await write_quiet_note(
            _USER, clock, _DAILY, QuietFacts(calendar=None, unread=unread)
        )

        assert note.message == "Nothing new today."

    async def test_a_blank_note_is_never_sent(
        self, clock: UserClock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Review: whitespace passed the length check and the reader got an empty-looking note."""
        asked = AsyncMock(
            side_effect=[
                {"headline": "   ", "message": "  \n "},
                {"headline": "Quiet", "message": "Nothing new today."},
            ]
        )

        async def structured(schema: type[QuietVoice], prompt: str, **_: object) -> QuietVoice:
            try:
                return schema.model_validate(await asked(schema, prompt))
            except ValidationError as exc:
                raise MalformedStructuredOutputError(f"QuietVoice: {exc}") from exc

        monkeypatch.setattr(checked_call, "ainvoke_structured", structured)

        note = await write_quiet_note(_USER, clock, _DAILY, QuietFacts(calendar=None))

        assert (note.headline, note.message) == ("Quiet", "Nothing new today.")
        assert asked.await_count == 2

    async def test_a_model_that_never_answers_readably_fails_the_run(
        self, clock: UserClock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        unreadable = MalformedStructuredOutputError("QuietVoice: no answer")
        self._answers(monkeypatch, *[unreadable] * MAX_VOICE_ATTEMPTS)

        with pytest.raises(BriefingGenerationError, match="^the quiet note's model never returned"):
            await write_quiet_note(_USER, clock, _DAILY, QuietFacts(calendar=None))


class TestHowAQuietGoesOn:
    def test_only_the_latest_brief_of_its_own_kind_says_whether_the_last_was_quiet(self) -> None:
        """Replay: the day after a drawn daily, a quiet weekly made it "2 quiet days"."""
        recent = [
            _brief(dt.date(2026, 10, 13), BriefForm.QUIET_NOTE, BriefingKind.WEEKLY),
            _brief(dt.date(2026, 10, 13), BriefForm.EDITION),
            _brief(dt.date(2026, 10, 12), BriefForm.QUIET_NOTE),
        ]

        assert last_was_quiet(recent, BriefingKind.DAILY) is False
        assert last_was_quiet(recent, BriefingKind.WEEKLY) is True
        assert last_was_quiet([], BriefingKind.DAILY) is False

    async def test_after_a_quiet_note_the_quiet_goes_on_from_the_last_edition(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        edition = _brief(dt.date(2026, 10, 12), BriefForm.EDITION)
        editions = AsyncMock(return_value=[edition])
        monkeypatch.setattr(briefing_repository, "list_recent", editions)
        facts = QuietFacts(calendar=CalendarGap.UNAVAILABLE, overdue=3)

        went_on = await continued(
            USER_ID,
            BriefingKind.DAILY,
            [_brief(dt.date(2026, 10, 13), BriefForm.QUIET_NOTE)],
            facts,
        )

        assert went_on == QuietFacts(
            calendar=CalendarGap.UNAVAILABLE, overdue=3, still_quiet=True, last_edition=edition
        )
        editions.assert_awaited_once_with(USER_ID, limit=1, editions_only=True)

    async def test_after_an_edition_the_quiet_is_new_and_nothing_more_is_read(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        editions = AsyncMock()
        monkeypatch.setattr(briefing_repository, "list_recent", editions)
        facts = QuietFacts(calendar=None)

        went_on = await continued(
            USER_ID, BriefingKind.DAILY, [_brief(dt.date(2026, 10, 13), BriefForm.EDITION)], facts
        )

        assert went_on is facts
        editions.assert_not_awaited()
