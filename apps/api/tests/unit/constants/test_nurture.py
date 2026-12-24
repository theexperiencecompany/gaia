"""Tests for the nurture email sequence definition.

The steps in app/constants/nurture.py are declarative data, but each field
is a key into a live registry: skip predicates resolve into
app/services/nurture/predicates.py, context builders into
app/services/nurture/context_builders.py, templates must exist on disk, and
the frequency guardrails must actually fit the schedule they guard. These tests
pin every one of those couplings so a rename or a cap change fails loudly.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import app
from app.constants.nurture import (
    NURTURE_BACKFILL_GRACE_DAYS,
    NURTURE_MAX_EMAILS_PER_WEEK,
    NURTURE_MIN_DAYS_BETWEEN_EMAILS,
    NURTURE_SEND_HOUR_LOCAL,
    NURTURE_STEPS,
    NURTURE_UTM_MEDIUM,
    NURTURE_UTM_SOURCE,
    NurtureAudience,
)
from app.models.nurture_models import NurtureHistoryEntry, NurtureStepStatus
from app.services.nurture.context_builders import CONTEXT_BUILDERS
from app.services.nurture.predicates import REQUIREMENTS, SKIP_PREDICATES
from app.services.nurture.service import _within_frequency_caps
from app.utils.timezone import Timezone

_TEMPLATES_DIR = Path(app.__file__).resolve().parent / "templates"


class TestStepRegistry:
    def test_step_keys_are_unique(self) -> None:
        keys = [step.key for step in NURTURE_STEPS]
        assert len(keys) == len(set(keys))

    def test_day_offsets_follow_the_documented_schedule(self) -> None:
        # The module docstring documents the run: 1,2,3,5,8,11,14,21. A new
        # step must declare its offset explicitly in the same ascending run.
        members = [s for s in NURTURE_STEPS if s.audience == NurtureAudience.HAS_ACCESS]
        assert [step.day_offset for step in members] == [1, 2, 3, 5, 8, 11, 14, 21]

    def test_only_morning_brief_is_disabled(self) -> None:
        # The docstring pins this step pending the daily-briefing launch.
        disabled = [step.key for step in NURTURE_STEPS if not step.enabled]
        assert disabled == ["morning_brief"]

    def test_first_step_teaches_chat_on_day_one(self) -> None:
        first = next(s for s in NURTURE_STEPS if s.audience == NurtureAudience.HAS_ACCESS)
        assert first.key == "first_win"
        assert first.day_offset == 1

    def test_every_skip_predicate_resolves(self) -> None:
        for step in NURTURE_STEPS:
            if step.skip_predicate is not None:
                assert step.skip_predicate in SKIP_PREDICATES, (
                    f"step {step.key}: unknown skip predicate {step.skip_predicate!r}"
                )

    def test_every_requirement_resolves(self) -> None:
        for step in NURTURE_STEPS:
            if step.requires is not None:
                assert step.requires in REQUIREMENTS, f"step {step.key}: unknown requirement"

    def test_a_followed_step_exists_and_shares_the_audience(self) -> None:
        by_key = {step.key: step for step in NURTURE_STEPS}
        for step in NURTURE_STEPS:
            if step.follows is not None:
                assert by_key[step.follows].audience == step.audience

    def test_never_paid_people_get_only_the_recovery_emails(self) -> None:
        recovery = [s.key for s in NURTURE_STEPS if s.audience == NurtureAudience.NEVER_PAID]
        assert recovery == ["recovery_ready", "recovery_stopped", "recovery_why_left"]

    def test_every_context_builder_resolves(self) -> None:
        for step in NURTURE_STEPS:
            if step.context_builder is not None:
                assert step.context_builder in CONTEXT_BUILDERS, (
                    f"step {step.key}: unknown context builder {step.context_builder!r}"
                )

    def test_every_template_exists_on_disk(self) -> None:
        for step in NURTURE_STEPS:
            assert (_TEMPLATES_DIR / step.template).is_file(), (
                f"step {step.key}: missing template {step.template!r}"
            )

    def test_cta_fields_come_in_pairs(self) -> None:
        for step in NURTURE_STEPS:
            assert (step.cta_path is None) == (step.cta_label is None), (
                f"step {step.key}: cta_path and cta_label must be set together"
            )

    def test_founder_checkin_has_no_button(self) -> None:
        checkin = next(step for step in NURTURE_STEPS if step.key == "founder_checkin")
        assert checkin.cta_path is None
        assert checkin.cta_label is None


class TestGuardrailValues:
    def test_send_window_values(self) -> None:
        assert NURTURE_BACKFILL_GRACE_DAYS == 2
        assert 0 <= NURTURE_SEND_HOUR_LOCAL < 24
        assert NURTURE_SEND_HOUR_LOCAL == 9

    def test_frequency_cap_values(self) -> None:
        assert NURTURE_MAX_EMAILS_PER_WEEK == 3
        assert NURTURE_MIN_DAYS_BETWEEN_EMAILS == 2

    def test_utm_tags(self) -> None:
        assert NURTURE_UTM_SOURCE == "nurture"
        assert NURTURE_UTM_MEDIUM == "email"


class TestScheduleFitsTheCaps:
    """Simulate the sequence sending each step at its earliest possible day and prove the 3/week + 2-day spacing cap starves no enabled step."""

    @staticmethod
    def _day(offset: int) -> datetime:
        return datetime(2026, 1, offset, 9, tzinfo=UTC)

    def test_every_enabled_step_can_send_within_its_window(self) -> None:
        sent: list[NurtureHistoryEntry] = []
        for step in NURTURE_STEPS:
            if not step.enabled or step.audience != NurtureAudience.HAS_ACCESS:
                continue
            window = range(step.day_offset, step.day_offset + NURTURE_BACKFILL_GRACE_DAYS + 1)
            send_day = next(
                (
                    day
                    for day in window
                    if _within_frequency_caps(sent, self._day(day), Timezone.utc())
                ),
                None,
            )
            assert send_day is not None, (
                f"step {step.key} (day {step.day_offset}) is starved by the caps: "
                f"no sendable day in its window. Tightening a cap starves a step."
            )
            sent.append(
                NurtureHistoryEntry(
                    step=step.key, at=self._day(send_day), status=NurtureStepStatus.SENT
                )
            )
