"""A CLI sign-in's state: live only in a live phase, and only before its deadline."""

from datetime import UTC, datetime, timedelta

import time_machine

from app.models.connector_login import CliLoginConnected, CliLoginWaiting, login_is_live

DEADLINE = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)


def _waiting() -> CliLoginWaiting:
    return CliLoginWaiting(
        session_id="s-1", expires_at=DEADLINE, verification_url="https://github.com/login/device"
    )


@time_machine.travel(DEADLINE - timedelta(microseconds=1), tick=False)
def test_a_waiting_sign_in_is_live_until_its_deadline() -> None:
    assert login_is_live(_waiting())


@time_machine.travel(DEADLINE, tick=False)
def test_a_sign_in_read_at_its_deadline_has_lost_its_driver() -> None:
    assert not login_is_live(_waiting())


@time_machine.travel(DEADLINE - timedelta(minutes=1), tick=False)
def test_an_ended_sign_in_is_never_live() -> None:
    connected = CliLoginConnected(session_id="s-1", expires_at=DEADLINE, account_label="octocat")

    assert not login_is_live(connected)
