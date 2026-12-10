"""The one notice writer: facts in, the model's message out, never a template."""

from unittest.mock import AsyncMock, patch

from pydantic import ValidationError
import pytest

from app.agents.prompts.notice_prompts import BACKGROUND_MESSAGE_RULES, NOTICE_SITUATIONS
from app.models.notification.notice_facts import (
    NoticeKind,
    NoticeLink,
    ReminderFired,
    WorkflowPaused,
)
from app.services.analytics_service import AIFeature
from app.services.notification import notice_writer
from app.services.notification.notice_writer import (
    NoticeWriteError,
    WrittenNotice,
    notice_prompt,
    write_notice,
)
from app.services.onboarding.first_question import comms_voice_rules

pytestmark = pytest.mark.unit

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
RECONNECT = "https://heygaia.io/integrations?connect=posthog"
PAUSED = WorkflowPaused(
    workflow_title="Daily PostHog Metrics Report",
    missing_apps=("PostHog",),
    reconnect=NoticeLink(label="PostHog", url=RECONNECT),
)


def _model_writes(text: str) -> AsyncMock:
    return AsyncMock(return_value=WrittenNotice(text=text))


class TestThePromptCarriesFactsNotWords:
    def test_it_is_written_in_the_comms_voice_for_what_happened(self) -> None:
        prompt = notice_prompt(PAUSED)

        assert comms_voice_rules() in prompt
        assert NOTICE_SITUATIONS[NoticeKind.WORKFLOW_PAUSED] in prompt
        assert BACKGROUND_MESSAGE_RULES in prompt
        assert PAUSED.model_dump_json(indent=2) in prompt

    @pytest.mark.parametrize("kind", list(NoticeKind))
    def test_every_kind_of_notice_says_what_happened(self, kind: NoticeKind) -> None:
        assert NOTICE_SITUATIONS[kind]


class TestTheWrittenMessage:
    async def test_is_what_the_user_reads(self) -> None:
        written = f"Your PostHog report is paused until [PostHog is back]({RECONNECT}).\n"
        with patch.object(notice_writer, "ainvoke_structured", _model_writes(written)) as model:
            text = await write_notice(USER_ID, PAUSED)

        assert text == written.strip()
        assert model.await_args.args[:2] == (WrittenNotice, notice_prompt(PAUSED))
        assert model.await_args.kwargs["config"]["configurable"]["user_id"] == USER_ID
        # Without the provider holding the schema, a reply can come back with no text at all.
        assert model.await_args.kwargs["options"].schema_held is True
        # An unmapped label is booked to no feature and logged as an error.
        assert AIFeature.for_label(model.await_args.kwargs["label"]) is AIFeature.NOTICES

    async def test_that_drops_a_link_its_facts_carry_is_an_error(self) -> None:
        with (
            patch.object(notice_writer, "ainvoke_structured", _model_writes("It's paused.")),
            pytest.raises(NoticeWriteError) as raised,
        ):
            await write_notice(USER_ID, PAUSED)

        assert raised.value.missing == [RECONNECT]
        assert str(raised.value) == "the written notice dropped 1 link(s) its facts carry"

    async def test_that_alters_a_link_its_facts_carry_is_an_error(self) -> None:
        near_miss = f"It's paused: [reconnect]({RECONNECT}2)."
        with (
            patch.object(notice_writer, "ainvoke_structured", _model_writes(near_miss)),
            pytest.raises(NoticeWriteError) as raised,
        ):
            await write_notice(USER_ID, PAUSED)

        assert raised.value.missing == [RECONNECT]

    async def test_keeps_a_link_the_user_put_in_their_reminder(self) -> None:
        call = "https://meet.google.com/abc-defg-hij"
        facts = ReminderFired(title="Standup", body=f"Join at {call}.")
        dropped = _model_writes("Standup time.")
        with (
            patch.object(notice_writer, "ainvoke_structured", dropped),
            pytest.raises(NoticeWriteError),
        ):
            await write_notice(USER_ID, facts)

        kept = f"Standup time: [join]({call})"
        with patch.object(notice_writer, "ainvoke_structured", _model_writes(kept)):
            assert await write_notice(USER_ID, facts) == kept

    def test_a_blank_answer_is_no_message(self) -> None:
        with pytest.raises(ValidationError):
            WrittenNotice.model_validate({"text": " \n\t"})

    async def test_needs_no_link_when_its_facts_carry_none(self) -> None:
        facts = ReminderFired(title="Nightly skincare", body="Wash, then moisturize.")
        with patch.object(notice_writer, "ainvoke_structured", _model_writes("Skincare time.")):
            assert await write_notice(USER_ID, facts) == "Skincare time."

    async def test_a_model_failure_reaches_the_caller(self) -> None:
        failing = AsyncMock(side_effect=TimeoutError("model timed out"))
        with (
            patch.object(notice_writer, "ainvoke_structured", failing),
            pytest.raises(TimeoutError),
        ):
            await write_notice(USER_ID, PAUSED)
