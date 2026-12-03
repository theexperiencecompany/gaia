"""The handoff-action enum against the prompt text the model actually reads.

The human-checks rules tell the model to call the two actions by name. If the enum and
the prose ever disagree, the model is told to call something that isn't
registered — so the prose is pinned to the enum here.
"""

import pytest

from app.constants import browser as browser_constants
from app.constants.browser import BROWSER_HUMAN_CHECKS, BrowserHandoffAction, TakeoverKind


@pytest.mark.unit
def test_the_human_checks_name_the_registered_actions() -> None:
    assert BrowserHandoffAction.REQUEST_HUMAN_TAKEOVER.value in BROWSER_HUMAN_CHECKS
    assert BrowserHandoffAction.SOLVE_CAPTCHA_WITH_HELP.value in BROWSER_HUMAN_CHECKS


def _signed_out_rule() -> str:
    return next(line for line in BROWSER_HUMAN_CHECKS.splitlines() if "signed out" in line.lower())


@pytest.mark.unit
@pytest.mark.regression
def test_the_human_checks_treat_a_signed_out_not_found_as_a_login() -> None:
    """Regression: six signed-out runs on private GitHub repos read the 404 as the end and gave up, never handing the login over."""
    rule = _signed_out_rule()
    assert "404" in rule
    assert BrowserHandoffAction.REQUEST_HUMAN_TAKEOVER.value in rule
    assert TakeoverKind.SIGN_IN.value in rule


@pytest.mark.unit
def test_a_signed_out_not_found_with_credentials_given_is_signed_into_by_the_run() -> None:
    """The login rule above it holds here too: credentials the task gives are typed, never handed over."""
    assert "<secret>" in _signed_out_rule()


@pytest.mark.unit
def test_handoff_action_members_render_as_their_value_in_prompts() -> None:
    """StrEnum, not (str, Enum): interpolating a member yields the bare action name, never BrowserHandoffAction.REQUEST_HUMAN_TAKEOVER."""
    assert f"{BrowserHandoffAction.REQUEST_HUMAN_TAKEOVER}" == "request_human_takeover"
    assert f"{BrowserHandoffAction.SOLVE_CAPTCHA_WITH_HELP}" == "solve_captcha_with_help"


@pytest.mark.unit
def test_background_job_keys_live_in_the_browser_namespace() -> None:
    """Every job key shares the browser: family, so a namespace flush reaches all of them."""
    prefixes = [
        browser_constants.BROWSER_JOB_LOCK_PREFIX,
        browser_constants.BROWSER_JOB_STATE_PREFIX,
        browser_constants.BROWSER_JOB_EVENTS_PREFIX,
        browser_constants.BROWSER_JOB_ENDING_PREFIX,
        browser_constants.BROWSER_JOB_LATEST_PREFIX,
        browser_constants.BROWSER_JOB_WAIT_PREFIX,
        browser_constants.BROWSER_JOB_INBOX_PREFIX,
    ]
    assert all(prefix.startswith("browser:") for prefix in prefixes)
    assert all(prefix.endswith(":") for prefix in prefixes)
    assert len(set(prefixes)) == len(prefixes)


@pytest.mark.unit
def test_the_slot_lease_outlives_two_missed_heartbeats() -> None:
    """A lease that can lapse between heartbeats wedges the conversation for a run that is still alive."""
    assert (
        browser_constants.BROWSER_JOB_LOCK_TTL_SECONDS
        > 2 * browser_constants.BROWSER_JOB_HEARTBEAT_SECONDS
    )
