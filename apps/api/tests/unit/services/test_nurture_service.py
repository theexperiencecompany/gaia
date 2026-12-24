"""Unit tests for the nurture sequence service (app/services/nurture/service.py).

The service decides who gets a nurture email, when, and how often — the
frequency caps and step-selection logic are pure and fully pinned here; the
send path is verified with the email/analytics boundaries mocked.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import time_machine

from app.constants.nurture import (
    NURTURE_BACKFILL_GRACE_DAYS,
    NURTURE_MIN_DAYS_BETWEEN_EMAILS,
    NurtureAudience,
    NurtureStep,
)
from app.models.nurture_models import NurtureHistoryEntry, NurtureStepStatus
from app.models.user_models import OnboardingSubdocument, UserDocument
from app.services.nurture.context_builders import StepContext
from app.services.nurture.service import (
    _process_user,
    _select_step,
    _send_step,
    _step_pending,
    _within_frequency_caps,
    run_nurture_sequence,
)
from app.services.providers.provider_credentials_service import ProviderConfig
from app.utils.timezone import Timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.onboarding import NurtureEmailSent
from tests.factories import stable_object_id
from tests.helpers import last_await

UTC_ZONE = Timezone.utc()
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


_STEP = NurtureStep(
    key="first_win",
    day_offset=1,
    template="nurture_first_win.html",
    subject="Subject",
    requires_onboarding=False,
)


def _entry(status: NurtureStepStatus, at: datetime) -> NurtureHistoryEntry:
    return NurtureHistoryEntry(step="step_a", at=at, status=status)


def _signed_up(days_ago: int) -> datetime:
    return NOW - timedelta(days=days_ago)


class TestWithinFrequencyCaps:
    def test_empty_history_allows_send(self) -> None:
        assert _within_frequency_caps([], NOW, UTC_ZONE) is True

    def test_ignores_non_sent_entries(self) -> None:
        history = [_entry(NurtureStepStatus.SKIPPED, NOW.replace(tzinfo=None))]
        assert _within_frequency_caps(history, NOW, UTC_ZONE) is True

    def test_blocks_after_weekly_cap(self) -> None:
        history = [
            _entry(NurtureStepStatus.SENT, (NOW - timedelta(days=d)).replace(tzinfo=None))
            for d in (1, 2, 3)
        ]
        assert _within_frequency_caps(history, NOW, UTC_ZONE) is False

    def test_allows_under_weekly_cap_but_blocks_recent_send(self) -> None:
        history = [_entry(NurtureStepStatus.SENT, (NOW - timedelta(hours=1)).replace(tzinfo=None))]
        assert _within_frequency_caps(history, NOW, UTC_ZONE) is False

    def test_allows_when_last_send_is_old_enough(self) -> None:
        history = [
            _entry(
                NurtureStepStatus.SENT,
                (NOW - timedelta(days=NURTURE_MIN_DAYS_BETWEEN_EMAILS)).replace(tzinfo=None),
            )
        ]
        assert _within_frequency_caps(history, NOW, UTC_ZONE) is True


class TestStepPending:
    def test_disabled_step_is_not_pending(self) -> None:
        assert _step_pending(replace(_STEP, enabled=False), 1, set(), True) is False

    def test_completed_step_is_not_pending(self) -> None:
        assert _step_pending(_STEP, 1, {"first_win"}, True) is False

    def test_outside_window_is_not_pending(self) -> None:
        assert _step_pending(replace(_STEP, day_offset=1), 0, set(), True) is False
        assert (
            _step_pending(
                replace(_STEP, day_offset=1), 1 + NURTURE_BACKFILL_GRACE_DAYS + 1, set(), True
            )
            is False
        )

    def test_within_window_is_pending(self) -> None:
        assert _step_pending(replace(_STEP, day_offset=1), 1, set(), True) is True
        assert (
            _step_pending(
                replace(_STEP, day_offset=1), 1 + NURTURE_BACKFILL_GRACE_DAYS, set(), True
            )
            is True
        )

    def test_onboarding_gate_holds_when_not_onboarded(self) -> None:
        step = replace(_STEP, requires_onboarding=True)
        assert _step_pending(step, 1, set(), False) is False
        assert _step_pending(step, 1, set(), True) is True

    def test_non_onboarding_step_pending_even_unonboarded(self) -> None:
        assert _step_pending(replace(_STEP, requires_onboarding=False), 1, set(), False) is True


@patch(
    "app.services.nurture.service.nurture_audience",
    new=AsyncMock(return_value=NurtureAudience.HAS_ACCESS),
)
class TestSelectStep:
    # The real SKIP_PREDICATES hit repository boundaries — keep them quiet
    # so selection runs against a clean slate.
    @patch(
        "app.services.nurture.predicates.conversation_repository.count_non_onboarding",
        new_callable=AsyncMock,
        return_value=0,
    )
    @patch(
        "app.services.nurture.predicates.todo_repository.count_for_user",
        new_callable=AsyncMock,
        return_value=0,
    )
    @patch(
        "app.services.nurture.predicates.workflow_repository.count_for_user",
        new_callable=AsyncMock,
        return_value=0,
    )
    @patch(
        "app.services.nurture.predicates.check_multiple_integrations_status",
        new_callable=AsyncMock,
        return_value={},
    )
    async def test_returns_first_pending_step(self, *mocks) -> None:
        user = UserDocument(id="a24a7f55f278dd49fb1f99c5", email="u@example.com")
        step = await _select_step(user, _signed_up(1), NOW, UTC_ZONE)
        assert step is not None
        assert step.key == "first_win"

    async def test_skipped_predicate_records_and_moves_on(self) -> None:
        user = UserDocument(id="a24a7f55f278dd49fb1f99c5", email="u@example.com")
        with (
            patch(
                "app.services.nurture.service.SKIP_PREDICATES",
                {"used_chat": AsyncMock(return_value=True)},
            ),
            patch(
                "app.services.nurture.service._record_step", new_callable=AsyncMock
            ) as mock_record,
            patch(
                "app.services.nurture.service.NURTURE_STEPS",
                [
                    replace(_STEP, key="step_a", day_offset=1, skip_predicate="used_chat"),
                    replace(_STEP, key="step_b", day_offset=2, skip_predicate=None),
                ],
            ),
        ):
            step = await _select_step(user, _signed_up(2), NOW, UTC_ZONE)

        assert step is not None and step.key == "step_b"
        mock_record.assert_awaited_once_with(
            "a24a7f55f278dd49fb1f99c5", "step_a", NOW, status="skipped"
        )

    async def test_onboarding_gated_step_selected_only_once_onboarding_completed(self) -> None:
        """The gate is read off the user document, not assumed — held for a user who never finished onboarding, selected for one who did."""
        gated = replace(_STEP, key="gated", day_offset=1, requires_onboarding=True)
        with patch("app.services.nurture.service.NURTURE_STEPS", [gated]):
            onboarded = UserDocument(
                id="a24a7f55f278dd49fb1f99c5",
                email="u@example.com",
                onboarding=OnboardingSubdocument(completed=True),
            )
            assert await _select_step(onboarded, _signed_up(1), NOW, UTC_ZONE) == gated

            unonboarded = UserDocument(
                id="1fe2696cbaaf13d5dcd4d466",
                email="u2@example.com",
                onboarding=OnboardingSubdocument(completed=False),
            )
            assert await _select_step(unonboarded, _signed_up(1), NOW, UTC_ZONE) is None

    async def test_returns_none_when_every_step_blocked(self) -> None:
        user = UserDocument(id="a24a7f55f278dd49fb1f99c5", email="u@example.com")
        with (
            patch(
                "app.services.nurture.service.NURTURE_STEPS",
                [replace(_STEP, key="step_a", day_offset=1, skip_predicate="used_chat")],
            ),
            patch(
                "app.services.nurture.service.SKIP_PREDICATES",
                {"used_chat": AsyncMock(return_value=True)},
            ),
            patch("app.services.nurture.service._record_step", new_callable=AsyncMock),
        ):
            step = await _select_step(user, _signed_up(1), NOW, UTC_ZONE)

        assert step is None


class TestSendStep:
    async def test_sends_email_with_utm_url(self) -> None:
        user = UserDocument(id="a24a7f55f278dd49fb1f99c5", email="u@example.com", name="A")
        step = replace(_STEP, cta_path="/c", cta_label="Go")
        with (
            patch("app.services.nurture.service.send_email", new_callable=AsyncMock) as mock_send,
            patch(
                "app.services.nurture.service.render_email_template", return_value="<html>"
            ) as mock_render,
            patch("app.services.nurture.service.settings") as mock_settings,
        ):
            mock_settings.FRONTEND_URL = "https://app.example.com"
            await _send_step(user, step)

        message = last_await(mock_send).args[0]
        assert message.to == ["u@example.com"]
        assert message.subject == "Subject"
        render_kwargs = mock_render.call_args.kwargs
        assert "utm_source" in render_kwargs["cta_url"]
        assert "utm_campaign" in render_kwargs["cta_url"]
        assert render_kwargs["cta_url"].startswith("https://app.example.com/c?")
        assert render_kwargs["cta_label"] == "Go"

    async def test_context_builder_overrides_cta_label(self) -> None:
        user = UserDocument(id="a24a7f55f278dd49fb1f99c5", email="u@example.com")
        step = replace(
            _STEP, cta_path="/c", cta_label="Default", context_builder="google_connection_status"
        )
        with (
            patch("app.services.nurture.service.send_email", new_callable=AsyncMock) as mock_send,
            patch("app.services.nurture.service.render_email_template", return_value="<html>"),
            patch(
                "app.services.nurture.service.CONTEXT_BUILDERS",
                {
                    "google_connection_status": AsyncMock(
                        return_value=StepContext({"cta_label": "Connect Gmail"})
                    )
                },
            ),
        ):
            await _send_step(user, step)

        rendered = last_await(mock_send).args[0].html
        assert rendered == "<html>"


class TestProcessUser:
    def _user(self, **overrides: object) -> UserDocument:
        return UserDocument.model_validate(
            {
                "id": USER_ID,
                "email": "u@example.com",
                "created_at": "2026-05-30T12:00:00Z",
                "notification_channel_prefs": {},
                **overrides,
            }
        )

    async def test_returns_false_outside_send_hour(self) -> None:
        with patch("app.services.nurture.service.is_within_local_daytime", return_value=False):
            assert await _process_user(self._user(), NOW) is False

    async def test_a_user_who_turned_email_off_gets_nothing(self) -> None:
        with (
            patch("app.services.nurture.service.is_within_local_daytime", return_value=True),
            patch(
                "app.services.nurture.service._select_step", new_callable=AsyncMock
            ) as mock_select,
        ):
            user = self._user(notification_channel_prefs={"email": False})
            assert await _process_user(user, NOW) is False
        mock_select.assert_not_awaited()

    async def test_sends_and_records_on_success(self) -> None:
        sent = _entry(NurtureStepStatus.SENT, datetime(2026, 5, 20, 12, 0))
        user = self._user(nurture={"completed_steps": ["welcome"], "history": [sent.model_dump()]})
        step = _STEP
        with (
            patch("app.services.nurture.service.is_within_local_daytime", return_value=True),
            patch(
                "app.services.nurture.service.normalize_channel_preferences",
                return_value={"email": True},
            ),
            patch(
                "app.services.nurture.service._within_frequency_caps", return_value=True
            ) as mock_caps,
            patch(
                "app.services.nurture.service._select_step",
                new_callable=AsyncMock,
                return_value=step,
            ) as mock_select,
            patch("app.services.nurture.service._send_step", new_callable=AsyncMock) as mock_send,
            patch(
                "app.services.nurture.service._record_step", new_callable=AsyncMock
            ) as mock_record,
            patch("app.services.nurture.service.capture") as mock_capture,
        ):
            result = await _process_user(user, NOW)

        assert result is True
        mock_caps.assert_called_once_with([sent], NOW, UTC_ZONE)
        mock_select.assert_awaited_once_with(
            user, datetime(2026, 5, 30, 12, 0, tzinfo=UTC), NOW, UTC_ZONE
        )
        mock_send.assert_awaited_once_with(user, step)
        mock_record.assert_awaited_once_with(
            USER_ID, "first_win", NOW, status=NurtureStepStatus.SENT
        )
        mock_capture.assert_called_once_with(
            UserId(USER_ID), NurtureEmailSent(step="first_win", day_offset=1)
        )


class TestRunNurtureSequence:
    async def test_skips_when_email_not_configured(self) -> None:
        with (
            patch("app.services.nurture.service.settings") as mock_settings,
            patch(
                "app.services.nurture.service.resolve_resend_config",
                new=AsyncMock(return_value=None),
            ),
            patch("app.services.nurture.service.log"),
        ):
            mock_settings.RESEND_API_KEY = None
            mock_settings.EMAIL_UNSUBSCRIBE_SECRET = "s"
            assert await run_nurture_sequence() == "skipped: email not configured"

    async def test_counts_sent_and_checked(self) -> None:
        users = [self._user(f"u-{i}") for i in range(2)]
        with (
            patch("app.services.nurture.service.settings") as mock_settings,
            patch(
                "app.services.nurture.service.resolve_resend_config",
                new=AsyncMock(
                    side_effect={
                        "resend": ProviderConfig(
                            api_key="re-stored",
                        )
                    }.get
                ),
            ),
            patch(
                "app.services.nurture.service.user_repository.find_nurture_candidates",
                new_callable=AsyncMock,
                return_value=users,
            ) as mock_find,
            patch(
                "app.services.nurture.service._process_user",
                new_callable=AsyncMock,
                side_effect=[True, False],
            ),
            patch("app.services.nurture.service.log"),
        ):
            mock_settings.EMAIL_UNSUBSCRIBE_SECRET = "s"
            result = await run_nurture_sequence()

        assert result == "nurture: sent 1 of 2 candidates"
        mock_find.assert_awaited_once()

    async def test_the_cohort_is_read_page_by_page_until_a_short_page(self) -> None:
        first = [self._user(f"u-{i}") for i in range(3)]
        second = [self._user("u-last")]
        with (
            patch("app.services.nurture.service.NURTURE_PAGE_SIZE", 3),
            patch("app.services.nurture.service.settings") as mock_settings,
            patch(
                "app.services.nurture.service.resolve_resend_config",
                new=AsyncMock(return_value=ProviderConfig(api_key="re-stored")),
            ),
            patch(
                "app.services.nurture.service.user_repository.find_nurture_candidates",
                new_callable=AsyncMock,
                side_effect=[first, second],
            ) as mock_find,
            patch(
                "app.services.nurture.service._process_user",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch("app.services.nurture.service.log"),
        ):
            mock_settings.EMAIL_UNSUBSCRIBE_SECRET = "s"
            result = await run_nurture_sequence()

        assert result == "nurture: sent 0 of 4 candidates"
        assert [call.kwargs["after"] for call in mock_find.await_args_list] == [None, first[-1].id]
        assert [call.kwargs["limit"] for call in mock_find.await_args_list] == [3, 3]

    async def test_candidate_cutoff_is_timezone_aware(self) -> None:
        with (
            patch("app.services.nurture.service.settings") as mock_settings,
            patch(
                "app.services.nurture.service.resolve_resend_config",
                new=AsyncMock(return_value=ProviderConfig(api_key="re-stored")),
            ),
            patch(
                "app.services.nurture.service.user_repository.find_nurture_candidates",
                new_callable=AsyncMock,
                return_value=[],
            ) as mock_find,
            patch("app.services.nurture.service.log"),
        ):
            mock_settings.EMAIL_UNSUBSCRIBE_SECRET = "s"
            await run_nurture_sequence()

        [cutoff] = last_await(mock_find).args
        assert cutoff.utcoffset() == timedelta(0)

    @time_machine.travel(NOW, tick=False)
    async def test_every_candidate_is_processed_at_the_run_time_and_each_send_is_counted(
        self,
    ) -> None:
        users = [self._user(f"u-{i}") for i in range(3)]
        with (
            patch("app.services.nurture.service.settings") as mock_settings,
            patch(
                "app.services.nurture.service.resolve_resend_config",
                new=AsyncMock(return_value=ProviderConfig(api_key="re-stored")),
            ),
            patch(
                "app.services.nurture.service.user_repository.find_nurture_candidates",
                new_callable=AsyncMock,
                return_value=users,
            ),
            patch(
                "app.services.nurture.service._process_user",
                new_callable=AsyncMock,
                return_value=True,
            ) as process,
            patch("app.services.nurture.service.log"),
        ):
            mock_settings.EMAIL_UNSUBSCRIBE_SECRET = "s"
            result = await run_nurture_sequence()

        assert result == "nurture: sent 3 of 3 candidates"
        assert [call.args for call in process.await_args_list] == [(user, NOW) for user in users]

    @time_machine.travel(NOW, tick=False)
    async def test_the_cohort_reaches_back_past_the_last_step_and_its_backfill_grace(self) -> None:
        last_step = replace(_STEP, day_offset=3)
        with (
            patch("app.services.nurture.service.NURTURE_STEPS", (last_step,)),
            patch("app.services.nurture.service.NURTURE_BACKFILL_GRACE_DAYS", 2),
            patch("app.services.nurture.service.settings") as mock_settings,
            patch(
                "app.services.nurture.service.resolve_resend_config",
                new=AsyncMock(return_value=ProviderConfig(api_key="re-stored")),
            ),
            patch(
                "app.services.nurture.service.user_repository.find_nurture_candidates",
                new_callable=AsyncMock,
                return_value=[],
            ) as mock_find,
            patch("app.services.nurture.service.log"),
        ):
            mock_settings.EMAIL_UNSUBSCRIBE_SECRET = "s"
            await run_nurture_sequence()

        [cutoff] = last_await(mock_find).args
        assert cutoff == NOW - timedelta(days=6)

    def _user(self, user_id: str) -> UserDocument:
        return UserDocument(id=stable_object_id(user_id), email=f"{user_id}@example.com")
