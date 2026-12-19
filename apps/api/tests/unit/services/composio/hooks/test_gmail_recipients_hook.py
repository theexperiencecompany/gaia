"""The Gmail compose before-hook hands Composio one address per recipient field entry."""

from typing import cast
from unittest.mock import patch

from composio.types import ToolExecuteParams
import pytest

from app.services.composio.hooks.gmail_hooks import gmail_compose_before_hook

HOOKS = "app.services.composio.hooks.gmail_hooks"


def _run(tool: str, arguments: dict[str, object]) -> dict[str, object]:
    params = cast(ToolExecuteParams, {"arguments": arguments})
    with patch(f"{HOOKS}.current_stream_writer"):
        return dict(gmail_compose_before_hook(tool, "gmail", params)["arguments"])


@pytest.mark.regression
@pytest.mark.parametrize("tool", ["GMAIL_CREATE_EMAIL_DRAFT", "GMAIL_SEND_EMAIL"])
def test_a_comma_joined_recipient_becomes_one_recipient_and_extra_recipients(tool: str) -> None:
    """Regression: Composio rejected "Invalid email format: 'a@x.in, b@y.com'" on a draft."""
    arguments = _run(
        tool,
        {"recipient_email": "a@x.in, b@y.com", "subject": "Re: Daily sales report", "body": "Hi"},
    )

    assert arguments["recipient_email"] == "a@x.in"
    assert arguments["extra_recipients"] == ["b@y.com"]


def test_split_recipients_come_before_the_extra_recipients_already_given() -> None:
    arguments = _run(
        "GMAIL_CREATE_EMAIL_DRAFT",
        {
            "recipient_email": "a@x.in; b@y.com",
            "extra_recipients": ["c@z.com"],
            "subject": "s",
            "body": "b",
        },
    )

    assert arguments["recipient_email"] == "a@x.in"
    assert arguments["extra_recipients"] == ["b@y.com", "c@z.com"]


def test_a_to_list_maps_onto_recipient_email_and_extra_recipients() -> None:
    arguments = _run(
        "GMAIL_CREATE_EMAIL_DRAFT", {"to": ["a@x.in", "b@y.com"], "subject": "s", "body": "b"}
    )

    assert arguments["recipient_email"] == "a@x.in"
    assert arguments["extra_recipients"] == ["b@y.com"]


@pytest.mark.parametrize("field", ["cc", "bcc", "extra_recipients"])
def test_a_joined_or_bare_string_list_field_becomes_a_list_of_addresses(field: str) -> None:
    joined = _run(
        "GMAIL_CREATE_EMAIL_DRAFT",
        {"recipient_email": "r@x.in", field: "a@x.in, b@y.com", "subject": "s", "body": "b"},
    )
    bare = _run(
        "GMAIL_CREATE_EMAIL_DRAFT",
        {"recipient_email": "r@x.in", field: "a@x.in", "subject": "s", "body": "b"},
    )

    assert joined[field] == ["a@x.in", "b@y.com"]
    assert bare[field] == ["a@x.in"]


def test_a_display_name_holding_a_comma_stays_one_recipient() -> None:
    arguments = _run(
        "GMAIL_REPLY_TO_THREAD",
        {
            "recipient_email": '"Doe, Jane" <jane@y.com>, Raj <raj@x.in>',
            "message_body": "b",
            "thread_id": "t1",
        },
    )

    assert arguments["recipient_email"] == '"Doe, Jane" <jane@y.com>'
    assert arguments["extra_recipients"] == ["Raj <raj@x.in>"]


def test_a_value_that_does_not_parse_as_addresses_reaches_composio_unchanged() -> None:
    arguments = _run(
        "GMAIL_CREATE_EMAIL_DRAFT",
        {"recipient_email": "John Doe, Jane Doe", "subject": "s", "body": "b"},
    )

    assert arguments["recipient_email"] == "John Doe, Jane Doe"
    assert "extra_recipients" not in arguments


def test_a_recipient_joined_by_commas_and_semicolons_splits_on_both() -> None:
    arguments = _run(
        "GMAIL_SEND_EMAIL",
        {"recipient_email": "a@x.in, b@y.com; c@z.com", "subject": "s", "body": "b"},
    )

    assert arguments["recipient_email"] == "a@x.in"
    assert arguments["extra_recipients"] == ["b@y.com", "c@z.com"]


def test_a_semicolon_inside_a_quoted_name_stays_in_the_name() -> None:
    arguments = _run(
        "GMAIL_SEND_EMAIL",
        {"recipient_email": '"Ops; West" <ops@example.com>; b@y.com', "subject": "s", "body": "b"},
    )

    assert arguments["recipient_email"] == '"Ops; West" <ops@example.com>'
    assert arguments["extra_recipients"] == ["b@y.com"]


def test_a_joined_value_with_one_broken_address_reaches_composio_unchanged() -> None:
    arguments = _run(
        "GMAIL_SEND_EMAIL", {"recipient_email": "a@x.in, b@", "subject": "s", "body": "b"}
    )

    assert arguments["recipient_email"] == "a@x.in, b@"
    assert "extra_recipients" not in arguments


def test_an_address_the_parser_would_repair_reaches_composio_unchanged() -> None:
    arguments = _run(
        "GMAIL_SEND_EMAIL",
        {"recipient_email": "a@x.in, b@exa mple.com", "subject": "s", "body": "b"},
    )

    assert arguments["recipient_email"] == "a@x.in, b@exa mple.com"
    assert "extra_recipients" not in arguments
