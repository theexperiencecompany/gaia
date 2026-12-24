"""What makes an app's event this one: the same news twice is one event, other news is another."""

from datetime import UTC, datetime

import pytest

from app.services.triggers.event_key import key_of

pytestmark = pytest.mark.unit


def test_a_handler_that_can_tell_the_occurrence_names_the_event() -> None:
    assert key_of({"message_id": "m-1"}, "meeting-7:09:00") == "meeting-7:09:00"


def test_a_mail_is_the_event_of_its_message() -> None:
    assert key_of({"message_id": "m-1", "labels": ["INBOX"]}, None) == "m-1"


@pytest.mark.parametrize("message_id", [None, "", 7])
def test_an_event_that_names_no_message_is_known_by_all_it_says(message_id: object) -> None:
    at = datetime(2026, 11, 3, tzinfo=UTC)
    said = key_of({"message_id": message_id, "issue": "GAIA-1", "at": at}, None)

    assert said == key_of({"at": at, "issue": "GAIA-1", "message_id": message_id}, None)
    assert said != key_of({"message_id": message_id, "issue": "GAIA-2", "at": at}, None)
    assert len(said) == 64
