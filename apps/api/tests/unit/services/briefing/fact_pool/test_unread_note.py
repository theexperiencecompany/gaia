"""What the brief is told about apps it could not read: who, and the one thing the user can do."""

from app.constants.integrations import ReadReason
from app.constants.scouts import SCOUT_DOWN_DAYS_BEFORE_ASK
from app.models.brief_payload_models import UnreadSource
from app.services.briefing.fact_pool.render import unread_note


def test_nothing_unread_says_nothing() -> None:
    assert unread_note([]) is None


def test_a_page_not_shared_with_gaia_asks_the_user_to_share_it() -> None:
    """Notion went unread 19 briefs in a row while the fix was one share in Notion."""
    note = unread_note([UnreadSource(app="Notion", reason=ReadReason.NOT_SHARED)])

    assert note is not None
    assert "Not shared with GAIA: Notion" in note
    assert "ask the user to share it with GAIA" in note


def test_a_down_app_is_said_to_have_not_answered_and_asked_about_once() -> None:
    today = unread_note([UnreadSource(app="Linear", reason=ReadReason.DOWN, down_days=1)])
    asked = unread_note(
        [UnreadSource(app="Linear", reason=ReadReason.DOWN, down_days=SCOUT_DOWN_DAYS_BEFORE_ASK)]
    )
    after = unread_note(
        [
            UnreadSource(
                app="Linear", reason=ReadReason.DOWN, down_days=SCOUT_DOWN_DAYS_BEFORE_ASK + 1
            )
        ]
    )

    assert today is not None and "Didn't answer today: Linear" in today
    assert "check it" not in today
    assert asked is not None and "ask the user, this once, to check it" in asked
    assert asked.startswith("Not read this time: Linear.")
    assert asked.endswith(
        f" Linear has not answered for {SCOUT_DOWN_DAYS_BEFORE_ASK} days in a row: ask the user,"
        " this once, to check it."
    )
    assert after is not None and "check it" not in after


def test_the_ask_to_check_a_down_app_names_that_app_and_its_days_after_the_outage_line() -> None:
    note = unread_note(
        [
            UnreadSource(app="Notion", reason=ReadReason.SIGNED_OUT),
            UnreadSource(
                app="Linear", reason=ReadReason.DOWN, down_days=SCOUT_DOWN_DAYS_BEFORE_ASK
            ),
        ]
    )

    assert note is not None
    asked = f" Linear has not answered for {SCOUT_DOWN_DAYS_BEFORE_ASK} days in a row"
    assert asked in note
    assert note.index("Didn't answer today: Linear") < note.index(asked)
