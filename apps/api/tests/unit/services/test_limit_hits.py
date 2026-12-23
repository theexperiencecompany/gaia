"""Unit tests for app.services.limit_hits: one event per refusal, saying who ran into the wall."""

from unittest.mock import patch

import pytest

from app.models.payment_models import PlanType
from app.services.limit_hits import (
    LimitHitOrigin,
    capture_limit_hit,
    current_limit_origin,
)
from shared.py.analytics import PlatformIdentity, UserId
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.catalog.billing import RateLimitHit
from shared.py.analytics.context import AnalyticsContext, analytics_context, worker_context

USER_1 = "6812f0b3c9a14e2b7d5a91c1"


class TestCaptureLimitHit:
    def test_records_the_refusal_with_its_window(self) -> None:
        with patch("app.services.limit_hits.capture") as capture:
            capture_limit_hit(
                UserId(USER_1),
                "chat_messages",
                PlanType.PRO,
                origin=LimitHitOrigin.INTERACTIVE,
                window="month",
            )

        capture.assert_called_once_with(
            UserId(USER_1),
            RateLimitHit(feature="chat_messages", plan="pro", origin="interactive", window="month"),
        )

    def test_a_refusal_before_the_user_is_known_carries_no_plan(self) -> None:
        sender = PlatformIdentity("telegram", "12345")
        with patch("app.services.limit_hits.capture") as capture:
            capture_limit_hit(sender, "chat_messages", None, window="burst")

        capture.assert_called_once_with(
            sender, RateLimitHit(feature="chat_messages", plan=None, origin=None, window="burst")
        )


class TestTheRunOrigin:
    """The bound analytics trigger decides whose hit the event records: only an interactive run is the user standing there."""

    def test_a_users_own_turn_is_interactive(self) -> None:
        with analytics_context(
            AnalyticsContext(
                attribution=Attribution(
                    actor=Actor.AGENT, trigger=Trigger.INTERACTIVE, surface=EntrySurface.BOT
                )
            )
        ):
            assert current_limit_origin() is LimitHitOrigin.INTERACTIVE

    @pytest.mark.parametrize(
        "trigger",
        [Trigger.SCHEDULE, Trigger.INTEGRATION_TRIGGER, Trigger.WEBHOOK, Trigger.SYSTEM],
    )
    def test_any_run_the_user_did_not_start_is_background(self, trigger: Trigger) -> None:
        with analytics_context(worker_context(trigger)):
            assert current_limit_origin() is LimitHitOrigin.BACKGROUND
