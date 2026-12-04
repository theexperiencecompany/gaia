"""Onboarding wizard steps against REAL Postgres: each step's event fires once per onboarding run.

The step gate is a conditional write of the step's reached stamp, so only a
real database proves a replayed report cannot fire twice. PostHog is the one
substituted seam.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.repositories.conversation_log import conversation_log_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.users import user_repository
from app.models.user_models import (
    OnboardingAnswers,
    OnboardingNeed,
    OnboardingRequest,
    OnboardingSubdocument,
    UserDocument,
)
from app.services.conversation.mongo_log import MongoConversationLog
from app.services.conversation.ports import RuntimePorts
from app.services.conversation.runtime import install_runtime_ports
from app.services.onboarding import onboarding_service
from app.services.platform_link_service import PlatformLinkService
from app.utils.artifact_utils import FILE_LINKS
from shared.py.analytics import UserId
from shared.py.analytics.catalog.onboarding import (
    OnboardingCompleted,
    OnboardingPhaseCompleted,
    OnboardingStarted,
    OnboardingStep,
)
from shared.py.analytics.catalog.settings import SettingsPreferencesChanged
from tests.helpers import stored_conversation
from tests.unit.services.conversation.runtime_doubles import (
    RecordingAnalytics,
    RecordingEffects,
    RecordingFrames,
    ScriptedApprovals,
    ScriptedRunner,
    TickGate,
)

pytestmark = pytest.mark.service

USER_ID = "6acc0dac0cc0a00000000a11"


@pytest.fixture(autouse=True)
async def _user(pg_engine) -> AsyncIterator[None]:
    await user_repository.delete(USER_ID)
    await user_repository.create(UserDocument(id=USER_ID, email="steps-real@gaia.local"))
    yield
    await user_repository.delete(USER_ID)


async def _onboarding() -> OnboardingSubdocument:
    user = await user_repository.get(USER_ID)
    assert user is not None
    assert user.onboarding is not None
    return user.onboarding


@pytest.fixture
def captured() -> Iterator[MagicMock]:
    with (
        patch.object(onboarding_service, "capture") as capture,
        patch.object(
            onboarding_service, "spawn_background_task", side_effect=lambda coro, name: coro.close()
        ),
    ):
        yield capture


async def test_a_reloaded_start_fires_once(captured: MagicMock) -> None:
    first = await onboarding_service.record_onboarding_step(USER_ID, OnboardingStep.STARTED)
    again = await onboarding_service.record_onboarding_step(USER_ID, OnboardingStep.STARTED)

    assert (first, again) == (True, False)
    captured.assert_called_once()
    distinct_id, event, dedupe = captured.call_args.args
    assert distinct_id == UserId(USER_ID)
    assert event == OnboardingStarted()
    assert (await _onboarding()).steps_reached[OnboardingStep.STARTED] == dedupe.occurred_at


async def test_answers_save_stamps_questions_answered_not_a_settings_change(
    captured: MagicMock,
) -> None:
    answers = OnboardingAnswers(
        profession="founder", needs=[OnboardingNeed.INBOX], other_need="invoices", language="de-DE"
    )

    await onboarding_service.save_onboarding_answers(USER_ID, answers)
    await onboarding_service.save_onboarding_answers(USER_ID, answers)

    events = [c.args[1] for c in captured.call_args_list]
    assert events == [
        OnboardingPhaseCompleted(
            phase=OnboardingStep.QUESTIONS_ANSWERED, needs=["inbox"], has_other_need=True
        )
    ]
    assert not any(isinstance(e, SettingsPreferencesChanged) for e in events)
    onboarding = await _onboarding()
    assert onboarding.preferences is not None
    assert onboarding.preferences.needs == [OnboardingNeed.INBOX]
    assert onboarding.preferences.language == "de"
    assert OnboardingStep.QUESTIONS_ANSWERED in onboarding.steps_reached


async def test_a_reset_starts_a_new_run(captured: MagicMock) -> None:
    await onboarding_service.record_onboarding_step(USER_ID, OnboardingStep.PAYWALL_REACHED)
    await user_repository.reset_onboarding(USER_ID)

    assert await onboarding_service.record_onboarding_step(USER_ID, OnboardingStep.PAYWALL_REACHED)
    assert captured.call_count == 2


async def _no_tick() -> None:
    return None


@pytest.fixture
def runtime() -> None:
    """Install the real Mongo conversation log the seeded welcome is written to; nothing it appends runs a step."""
    install_runtime_ports(
        RuntimePorts(
            log=MongoConversationLog(conversation_log_repository, lambda: datetime.now(UTC)),
            runner=ScriptedRunner(TickGate()),
            frames=RecordingFrames(),
            effects=RecordingEffects(),
            approvals=ScriptedApprovals(),
            analytics=RecordingAnalytics(),
            clock=lambda: datetime.now(UTC),
            tick=_no_tick,
            links=FILE_LINKS,
        )
    )


@pytest.mark.usefixtures("runtime", "arq_pool")
async def test_the_bot_link_landing_finishes_onboarding_once(mongo_db, captured: MagicMock) -> None:
    """A paid user who taps Start in Telegram and never returns to the web tab is not left unfinished."""
    await onboarding_service.save_onboarding_answers(
        USER_ID, OnboardingAnswers(profession="founder", needs=[OnboardingNeed.INBOX])
    )
    await onboarding_service.record_onboarding_step(USER_ID, OnboardingStep.PAID_REVEAL_SEEN)
    await PlatformLinkService.link_account(USER_ID, "telegram", "tg-steps-real")

    with patch.object(onboarding_service, "resolve_first_question", AsyncMock(return_value=None)):
        await onboarding_service.complete_onboarding_on_platform_link(USER_ID)
        await onboarding_service.complete_onboarding_on_platform_link(USER_ID)
        # The web tab's own submit, arriving later, replays into the same gate.
        await onboarding_service.complete_onboarding(
            USER_ID, OnboardingRequest(profession="founder", needs=[OnboardingNeed.INBOX])
        )

    onboarding = await _onboarding()
    assert onboarding.completed is True
    completions = [
        c.args[1] for c in captured.call_args_list if isinstance(c.args[1], OnboardingCompleted)
    ]
    assert [c.linked_platform for c in completions] == ["telegram"]
    seeded = await stored_conversation(
        mongo_db["conversations"], onboarding.getting_started_conversation_id
    )
    await conversation_repository.delete_all_for_user(USER_ID)
    assert seeded is not None
    assert "Telegram" in json.dumps(seeded["items"], default=str)
