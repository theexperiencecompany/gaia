"""Attacks on the plain-language description of a gated call (app/services/hil/describe.py)."""

from datetime import UTC, datetime
from typing import Final

import pytest

from app.constants.hil_descriptions import (
    HIL_DESCRIPTION_MAX_DETAILS,
)
from app.models.hil_models import ApprovalDescription, ApprovalDetail
from app.services.hil.describe import describe_action, describe_call
from app.services.hil.when import UserClock, parse_moment, say_moment
from app.utils.timezone import Timezone

OPEN, CLOSE = "“", "”"
KOLKATA = Timezone.parse("Asia/Kolkata")
# Monday 16 Nov 2026, 10:00 in Kolkata.
NOW = datetime(2026, 11, 16, 4, 30, tzinfo=UTC)
CLOCK = UserClock(KOLKATA, NOW)

EMAIL_ARGS: dict[str, object] = {
    "recipient_email": "bob@x.com",
    "extra_recipients": ["jane@y.com"],
    "subject": "Q3 numbers",
    "body": "Hi both, attaching the Q3 numbers before Friday's review.",
}
TODO_BEFORE: dict[str, object] = {
    "title": "run5 change-test",
    "due_date": "2026-11-17T00:00:00+05:30",
    "due_date_timezone": "Asia/Calcutta",
    "priority": None,
}
TODO_AFTER: dict[str, object] = {**TODO_BEFORE, "priority": "high"}


def describe(
    tool: str,
    args: dict[str, object],
    integration: str | None = None,
    account: str | None = None,
    amended: dict[str, object] | None = None,
) -> ApprovalDescription:
    return describe_call(tool, args, integration, account, amended_args=amended, clock=CLOCK)


def headline_of(tool: str, args: dict[str, object], integration: str | None = None) -> str:
    return describe(tool, args, integration).headline


def quoted(text: str) -> str:
    return f"{OPEN}{text}{CLOSE}"


def every_word(described: ApprovalDescription) -> str:
    lines = [described.headline, described.question or ""]
    return " ".join([*lines, *(f"{d.label} {d.value}" for d in described.details)])


class TestEmail:
    def test_a_send_asks_one_sentence_naming_the_recipients_and_subject(self) -> None:
        described = describe("GMAIL_SEND_EMAIL", EMAIL_ARGS, "Gmail")

        assert described.headline == f"Email bob@x.com, jane@y.com about {quoted('Q3 numbers')}"
        assert (
            described.question == f"Can I email bob@x.com, jane@y.com about {quoted('Q3 numbers')}?"
        )

    def test_only_the_body_is_a_detail_and_it_sits_behind_the_toggle(self) -> None:
        assert describe("GMAIL_SEND_EMAIL", EMAIL_ARGS, "Gmail").details == [
            ApprovalDetail(
                label="Message",
                value=quoted("Hi both, attaching the Q3 numbers before Friday's review."),
                expandable=True,
            )
        ]

    def test_a_body_that_looks_like_a_date_is_shown_as_written(self) -> None:
        [detail] = describe("GMAIL_SEND_EMAIL", {"body": "2026-11-17"}, "Gmail").details

        assert detail.value == quoted("2026-11-17")

    def test_long_content_is_kept_whole_so_every_surface_shows_what_is_approved(self) -> None:
        details = describe("GMAIL_SEND_EMAIL", {"body": "word " * 100}, "Gmail").details

        assert details[0] == ApprovalDetail(
            label=details[0].label, value=quoted(("word " * 100).strip()), expandable=True
        )

    def test_a_long_recipient_list_is_capped_with_a_count(self) -> None:
        to = [f"p{i}@x.com" for i in range(7)]

        assert headline_of("GMAIL_SEND_EMAIL", {"extra_recipients": to}) == (
            "Email p0@x.com, p1@x.com, p2@x.com, p3@x.com and 3 more"
        )

    def test_a_list_exactly_at_the_cap_is_shown_whole(self) -> None:
        to = [f"p{i}@x.com" for i in range(4)]

        assert headline_of("GMAIL_SEND_EMAIL", {"extra_recipients": to}) == (
            "Email p0@x.com, p1@x.com, p2@x.com, p3@x.com"
        )

    def test_content_split_across_keys_reads_as_one_message(self) -> None:
        details = describe(
            "GMAIL_REPLY_TO_THREAD", {"message_body": "Thanks,", "body": "see you"}, "Gmail"
        ).details

        assert details == [
            ApprovalDetail(label="Message", value=quoted("Thanks, see you"), expandable=True)
        ]

    def test_a_part_whose_slot_is_empty_is_left_out(self) -> None:
        assert headline_of("GMAIL_REPLY_TO_THREAD", {"body": "ok"}) == "Reply"

    def test_the_closing_verb_names_the_action(self) -> None:
        assert describe("GMAIL_SEND_EMAIL", EMAIL_ARGS, "Gmail").confirm == "send it"


class TestTodo:
    def test_the_founders_todo_reads_as_a_question_for_tomorrow(self) -> None:
        described = describe("create_todo", TODO_BEFORE, "todos")

        assert described.question == (
            f"Want me to add {quoted('run5 change-test')} to your todos for tomorrow?"
        )
        assert described.headline == f"Add {quoted('run5 change-test')} to your todos for tomorrow"
        assert described.details == []

    def test_no_raw_timestamp_timezone_or_category_name_reaches_the_user(self) -> None:
        words = every_word(describe("create_todo", TODO_AFTER, "todos"))

        for raw in ("2026", "T00:00", "+05:30", "Asia/Calcutta", "in todos", "wants to"):
            assert raw not in words

    def test_a_fact_the_sentence_does_not_say_is_a_detail(self) -> None:
        assert describe("create_todo", TODO_AFTER, "todos").details == [
            ApprovalDetail(label="Priority", value="high")
        ]

    def test_a_todo_with_no_due_date_drops_the_when(self) -> None:
        assert headline_of("create_todo", {"title": "Pay rent"}) == (
            f"Add {quoted('Pay rent')} to your todos"
        )


class TestCalendar:
    def test_a_new_event_names_its_title_and_local_time(self) -> None:
        args: dict[str, object] = {
            "events": [{"summary": "Standup", "start_datetime": "2026-11-20T15:00:00"}]
        }

        assert describe("GOOGLECALENDAR_CUSTOM_CREATE_EVENT", args, "Google Calendar").question == (
            f"Want me to add {quoted('Standup')} to your calendar for Fri 3 pm?"
        )

    def test_a_delete_shows_no_calendar_id(self) -> None:
        described = describe(
            "GOOGLECALENDAR_DELETE_EVENT", {"event_id": "abc", "calendar_id": "primary"}
        )

        assert described.question == "Can I delete an event from your calendar?"
        assert described.details == []


class TestDescribeAction:
    def test_a_curated_tool_is_named_by_what_it_does_whatever_its_arguments(self) -> None:
        assert describe_action("GMAIL_SEND_EMAIL", "Gmail") == "Send an email"

    def test_an_unmapped_tool_is_named_from_its_slug_and_app(self) -> None:
        assert describe_action("LINEAR_CREATE_LINEAR_ISSUE", "Linear") == (
            "Create linear issue in Linear"
        )


class TestFallback:
    def test_an_unmapped_tool_names_its_title_and_integration(self) -> None:
        described = describe(
            "LINEAR_CREATE_LINEAR_ISSUE", {"title": "Fix login", "priority": 2}, "Linear"
        )

        assert described.question == f"Can I create linear issue {quoted('Fix login')} in Linear?"
        assert described.details == [ApprovalDetail(label="Priority", value="2")]

    def test_ids_timezones_and_false_flags_are_never_shown(self) -> None:
        details = describe(
            "NOTION_ARCHIVE_PAGE",
            {
                "page_id": "p1",
                "id": "x",
                "block_ids": ["b1"],
                "timezone": "UTC",
                "start_tz": "Asia/Kolkata",
                "notify": False,
                "permanent": True,
            },
            "Notion",
        ).details

        assert details == [ApprovalDetail(label="Permanent", value="Yes")]

    def test_a_date_argument_reads_in_the_users_zone(self) -> None:
        details = describe("x_tool", {"send_at": "2026-11-16T09:30:00Z"}).details

        assert details == [ApprovalDetail(label="Send at", value="today at 3 pm")]

    def test_a_long_plain_value_sits_behind_the_toggle(self) -> None:
        [detail] = describe("x_tool", {"text": "w " * 60}).details

        assert detail.expandable is True

    def test_blank_and_nested_values_show_nothing(self) -> None:
        details = describe(
            "NOTION_ARCHIVE_PAGE",
            {"note": "  ", "tags": ["q3", "  ", {"x": 1}, ["y"]], "owner": None},
            "Notion",
        ).details

        assert details == [ApprovalDetail(label="Tags", value="q3")]

    def test_hyphens_in_an_unmapped_slug_read_as_spaces(self) -> None:
        assert headline_of("GMAIL_LIST-ALL_LABELS", {}, "Gmail") == "List all labels in Gmail"

    def test_no_more_than_the_detail_cap_is_shown(self) -> None:
        args: dict[str, object] = {f"field_{i}": f"value_{i}" for i in range(10)}

        assert len(describe("x_tool", args).details) == HIL_DESCRIPTION_MAX_DETAILS

    def test_a_named_account_is_named_in_the_sentence(self) -> None:
        described = describe("GMAIL_DELETE_LABEL", {}, "Gmail", "work@acme.com")

        assert described.question == "Can I delete label in Gmail as work@acme.com?"

    def test_the_fallback_confirm_verb_is_generic(self) -> None:
        assert describe("GMAIL_DELETE_LABEL", {}, "Gmail").confirm == "go ahead"


class TestWhen:
    @pytest.mark.parametrize(
        ("value", "said"),
        [
            ("2026-11-16", "today"),
            ("2026-11-15", "yesterday"),
            ("2026-11-17T00:00:00+05:30", "tomorrow"),
            ("2026-11-17T15:00:00+05:30", "tomorrow at 3 pm"),
            ("2026-11-18", "Wed"),
            ("2026-11-20T09:30:00", "Fri 9:30 am"),
            ("2026-11-22T12:00:00", "Sun 12 pm"),
            ("2026-11-23", "Mon 23 Nov"),
            ("2027-01-05", "5 Jan 2027"),
            # 20:00 UTC is 01:30 the next day in Kolkata.
            ("2026-11-16T20:00:00Z", "tomorrow at 1:30 am"),
        ],
    )
    def test_a_moment_reads_relative_to_now_in_kolkata(self, value: str, said: str) -> None:
        moment = parse_moment(value)

        assert moment is not None
        assert say_moment(moment, CLOCK) == said

    def test_now_and_the_moment_both_read_on_the_users_own_calendar(self) -> None:
        # NOW is still Sunday 23:30 in New York, so Monday 15:00 there is tomorrow.
        moment = parse_moment("2026-11-16T20:00:00Z")

        assert moment is not None
        assert (
            say_moment(moment, UserClock(Timezone.parse("America/New_York"), NOW))
            == "tomorrow at 3 pm"
        )

    @pytest.mark.parametrize("value", ["soon", "2026", "2026-13-01", "12:30"])
    def test_anything_but_an_iso_date_is_not_a_moment(self, value: str) -> None:
        assert parse_moment(value) is None


class TestAmendedCall:
    """Run 4 bug 20: the re-ask after "yes but make it high priority" must lead with the change."""

    def test_the_re_ask_leads_with_the_change(self) -> None:
        described = describe("create_todo", TODO_AFTER, "todos", amended=TODO_BEFORE)

        assert described.changes == [ApprovalDetail(label="Priority", value="high")]
        assert described.change_note == "Updated priority to high"
        assert described.question == "Updated priority to high. Still want me to add it?"

    def test_a_moved_date_is_named_in_words(self) -> None:
        moved = {**TODO_BEFORE, "due_date": "2026-11-20T00:00:00+05:30"}

        described = describe("create_todo", moved, "todos", amended=TODO_BEFORE)

        assert described.change_note == "Updated due date to Fri"

    def test_a_first_ask_names_no_change(self) -> None:
        described = describe("create_todo", TODO_AFTER, "todos")

        assert described.changes == []
        assert described.change_note is None

    def test_a_re_ask_that_changed_nothing_asks_the_plain_question(self) -> None:
        described = describe("create_todo", TODO_BEFORE, "todos", amended=TODO_BEFORE)

        assert described.change_note is None
        assert described.question is not None
        assert described.question.startswith("Want me to add")


class TestCuratedPhrases:
    def test_adding_an_mcp_server_names_the_server_in_the_question(self) -> None:
        described = describe(
            "connect_integration",
            {"integration_ids": ["Manufact"], "server_url": "https://mcp.manufact.com"},
        )

        assert described.question == f"Can I connect {quoted('Manufact')}?"
        assert [(d.label, d.value) for d in described.details] == [
            ("Server URL", "https://mcp.manufact.com")
        ]

    @pytest.mark.parametrize("key", ["markdown_text", "text"])
    def test_a_slack_message_shows_its_text_from_either_field(self, key: str) -> None:
        described = describe("SLACK_SEND_MESSAGE", {"channel": "C1", key: "ship it"})

        assert described.question == "Can I send a Slack message?"
        assert ("Message", quoted("ship it")) in [(d.label, d.value) for d in described.details]

    def test_a_slack_message_built_from_blocks_shows_their_text(self) -> None:
        blocks = [
            {"type": "section", "text": {"type": "mrkdwn", "text": "ship it"}},
            {"type": "divider"},
        ]
        described = describe("SLACK_SEND_MESSAGE", {"channel": "C1", "blocks": blocks})

        assert ("Message", quoted("ship it")) in [(d.label, d.value) for d in described.details]


class TestBrowserSubmit:
    def test_the_approval_names_the_step_the_site_and_what_it_does(self) -> None:
        described = describe(
            "browser_submit",
            {
                "refusal_id": "r1",
                "step": 'Click "Submit application"',
                "site": "jobs.acme.test",
                "kind": "submit",
                "why": "Send the Acme application; city guessed as Pune.",
            },
        )

        assert "Submit application" in (described.question or "")
        assert "jobs.acme.test" in (described.question or "")
        assert "city guessed as Pune" in every_word(described)


def test_a_standing_permission_question_names_what_stops_being_asked() -> None:
    asked = describe(
        "grant_standing_permission",
        {"grant": "stop asking about drafts", "integration": "gmail", "scope": "app"},
    )

    assert asked.question == "Can I stop asking before gmail?"


_DRAFTED_ARGS: Final[dict[str, object]] = {
    "title": "Morning digest",
    "prompt": "Summarize my unread email",
    "trigger_config": {"type": "schedule", "cron_expression": "0 9 * * *"},
    "delivery": "now",
}


class TestDraftedWorkflow:
    def test_the_question_names_the_workflow_it_creates(self) -> None:
        described = describe("create_drafted_workflow", _DRAFTED_ARGS)

        assert described.question == f"Want me to create the workflow {quoted('Morning digest')}?"

    def test_its_trigger_is_read_from_inside_the_trigger_config(self) -> None:
        details = describe("create_drafted_workflow", _DRAFTED_ARGS).details

        assert ApprovalDetail(label="Schedule", value="0 9 * * *") in details
        assert ApprovalDetail(label="Trigger", value="schedule") in details
