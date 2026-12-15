"""Which unread apps a brief left unnamed, and when so many went unread the day cannot be quiet."""

import pytest

from app.constants.integrations import ReadReason
from app.models.brief_payload_models import UnreadSource
from app.models.scout_models import ScoutOutcome, ScoutResult, ScoutSkipReason
from app.services.briefing.unread import mostly_unread, unnamed_unread


def _unread(*apps: tuple[str, ReadReason]) -> list[UnreadSource]:
    return [UnreadSource(app=app, reason=reason) for app, reason in apps]


def _result(app: str, outcome: ScoutOutcome) -> ScoutResult:
    return ScoutResult(integration_id=app.lower(), app=app, outcome=outcome)


class TestUnnamedUnread:
    def test_an_app_the_message_names_in_any_case_counts_as_named(self) -> None:
        message = "Nothing new. I couldn't read notion or your GitHub, which needs a reconnect."

        assert unnamed_unread(message, ["Notion", "GitHub", "Linear"]) == ["Linear"]

    def test_with_nothing_unread_nothing_is_missing(self) -> None:
        assert unnamed_unread("Nothing new.", []) == []


class TestAStoredBriefsReason:
    @pytest.mark.parametrize(
        ("stored", "reason"),
        [
            ("signed_out", ReadReason.SIGNED_OUT),
            ("budget", ReadReason.READ_FAILED),
            ("learn_deferred", ReadReason.READ_FAILED),
            ("failed", ReadReason.READ_FAILED),
            ("read_failed", ReadReason.READ_FAILED),
        ],
    )
    def test_a_brief_stored_with_a_scouts_skip_reason_still_reads(
        self, stored: str, reason: ReadReason
    ) -> None:
        assert UnreadSource.model_validate({"app": "Notion", "reason": stored}).reason is reason

    def test_a_reason_no_brief_ever_stored_is_refused(self) -> None:
        with pytest.raises(ValueError, match="reason"):
            UnreadSource.model_validate({"app": "Notion", "reason": "tired"})


class TestMostlyUnread:
    def test_more_apps_unread_than_read_is_mostly_unread(self) -> None:
        results = [
            _result("Linear", ScoutOutcome.REPLAYED),
            ScoutResult(
                integration_id="notion",
                app="Notion",
                outcome=ScoutOutcome.SKIPPED,
                skip_reason=ScoutSkipReason.FAILED,
            ),
        ]
        unread = _unread(("Notion", ReadReason.READ_FAILED), ("GitHub", ReadReason.SIGNED_OUT))

        assert mostly_unread(results, unread) is True

    def test_as_many_read_as_unread_is_not(self) -> None:
        results = [
            _result("Linear", ScoutOutcome.REPLAYED),
            _result("Slack", ScoutOutcome.BASELINE),
        ]
        unread = _unread(("Notion", ReadReason.READ_FAILED), ("GitHub", ReadReason.SIGNED_OUT))

        assert mostly_unread(results, unread) is False

    def test_nothing_unread_is_never_mostly_unread(self) -> None:
        assert mostly_unread([], []) is False
