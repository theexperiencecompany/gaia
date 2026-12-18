"""One failed read, one state: what the user is told depends on why GAIA could not read the app."""

import pytest

from app.models.scout_models import AppState
from app.services.briefing.scouts.failure import failure_state
from app.services.briefing.scouts.watch import ScoutSourceFailed
from app.services.mcp.mcp_errors import MCPAuthorizationRequiredError
from app.services.workflow.playbook.evaluator import PlaceholderError


@pytest.mark.parametrize(
    ("why", "state"),
    [
        (
            "object_not_found: Make sure the relevant pages and databases are shared with your "
            "integration Composio",
            AppState.NOT_SHARED,
        ),
        ("401 Unauthorized", AppState.SIGNED_OUT),
        ("INVALID_API_KEY: invalid api key", AppState.SIGNED_OUT),
        ("HTTP 404 Not Found", AppState.BROKEN),
        ("unknown tool LINEAR_LIST_ISSUES", AppState.BROKEN),
        ("503 Service Unavailable", AppState.DOWN),
        ("429 Too Many Requests", AppState.DOWN),
        ("timed out after 30s", AppState.DOWN),
    ],
)
def test_a_failed_calls_text_says_which_state_its_app_is_in(why: str, state: AppState) -> None:
    assert failure_state(ScoutSourceFailed(message="scout replay stopped", why=why)) is state


def test_an_answer_whose_shape_moved_is_our_reading_broken() -> None:
    assert failure_state(PlaceholderError(message="items is a str")) is AppState.BROKEN


def test_a_refused_credential_is_signed_out_whatever_it_says() -> None:
    assert failure_state(MCPAuthorizationRequiredError("posthog")) is AppState.SIGNED_OUT


def test_a_plain_error_is_read_by_its_own_words() -> None:
    """A tool list that will not load raises a plain error; its text still says which state."""
    assert failure_state(ConnectionError("HTTP 404 Not Found")) is AppState.BROKEN
    assert failure_state(ConnectionError("DNS resolution failed")) is AppState.DOWN
