"""The line a brief names its unread apps in, and when so many went unread the day cannot be quiet."""

import pytest

from app.constants.integrations import ReadReason
from app.models.brief_payload_models import UnreadSource
from app.models.scout_models import ScoutOutcome, ScoutResult, ScoutSkipReason
from app.services.briefing.unread import mostly_unread, unread_line


def _unread(*apps: tuple[str, ReadReason]) -> list[UnreadSource]:
    return [UnreadSource(app=app, reason=reason) for app, reason in apps]


def _result(app: str, outcome: ScoutOutcome) -> ScoutResult:
    return ScoutResult(integration_id=app.lower(), app=app, outcome=outcome)


class TestTheUnreadLine:
    def test_every_app_was_read_so_there_is_no_line(self) -> None:
        assert unread_line([]) is None

    def test_a_failed_connect_and_a_failed_read_both_say_couldnt_read(self) -> None:
        unread = _unread(
            ("Manicule", ReadReason.CONNECT_FAILED), ("Notion", ReadReason.READ_FAILED)
        )

        assert unread_line(unread) == "Not read today: Manicule and Notion (couldn't read)."

    def test_a_signed_out_app_comes_first_once_and_says_where_to_reconnect(self) -> None:
        """The calendar's own read and its record can both miss it: the sign-in is the reason given."""
        unread = _unread(
            ("Notion", ReadReason.READ_FAILED),
            ("Google Calendar", ReadReason.READ_FAILED),
            ("Google Calendar", ReadReason.SIGNED_OUT),
        )

        assert unread_line(unread) == (
            "Not read today: Google Calendar (signed out); Notion (couldn't read). "
            "Reconnect signed-out apps in Settings, Integrations."
        )

    def test_past_three_apps_of_one_reason_the_rest_are_counted(self) -> None:
        """Prod 2026-11-24: a note chained 17 app names in one sentence."""
        apps = ("YouTube", "PumpGTM", "Context7", "Whoop", "Twitter")
        unread = _unread(*((app, ReadReason.READ_FAILED) for app in apps))

        assert unread_line(unread) == (
            "Not read today: YouTube, PumpGTM, Context7 and 2 others (couldn't read)."
        )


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
