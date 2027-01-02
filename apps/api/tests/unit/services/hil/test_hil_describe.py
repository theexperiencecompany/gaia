"""Attacks on the plain-language description of a gated call (app/services/hil/describe.py)."""

from datetime import UTC, datetime
from typing import Final

import pytest

from app.constants.browser import SECRET_MASK
from app.constants.hil_descriptions import (
    HIL_DESCRIPTION_MAX_DETAILS,
)
from app.models.hil_models import ApprovalDescription, ApprovalDetail
from app.models.mail_models import AttachmentReference
from app.services.hil.describe import (
    call_titles,
    describe_action,
    describe_call,
    readable_args,
)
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
FILES: list[dict[str, str]] = [{"workspace_path": "files/deck.pdf", "name": "deck.pdf"}]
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
    return " ".join([described.headline, *(f"{d.label} {d.value}" for d in described.details)])


class TestEmail:
    def test_a_send_reads_as_one_line_naming_the_recipients_and_subject(self) -> None:
        described = describe("GMAIL_SEND_EMAIL", EMAIL_ARGS, "Gmail")

        assert described.headline == f"Email bob@x.com, jane@y.com about {quoted('Q3 numbers')}"

    def test_only_the_body_is_a_detail_and_it_is_marked_as_long_text(self) -> None:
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

    def test_an_email_keeps_its_paragraphs_so_it_is_approved_as_it_will_be_read(self) -> None:
        body = "Hi Priya,\n\nI can't  make Monday.\n\n\n\nBest,\nAryan\n"

        [detail] = describe("GMAIL_SEND_EMAIL", {"body": body}, "Gmail").details

        assert detail.value == quoted("Hi Priya,\n\nI can't make Monday.\n\nBest,\nAryan")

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

    @pytest.mark.parametrize(
        ("tool", "args", "headline"),
        [
            (
                "GMAIL_SEND_EMAIL",
                {"to": "bob@x.com", "cc": ["c@x.com"], "bcc": ["b@x.com"], "attachments": FILES},
                "Email bob@x.com",
            ),
            (
                "GMAIL_REPLY_TO_THREAD",
                {
                    "recipient_email": "bob@x.com",
                    "cc": ["c@x.com"],
                    "bcc": ["b@x.com"],
                    "attachments": FILES,
                },
                "Reply to bob@x.com",
            ),
            (
                "GMAIL_FORWARD_MESSAGE",
                {
                    "recipients": ["bob@x.com"],
                    "cc": ["c@x.com"],
                    "bcc": ["b@x.com"],
                    "original_attachments": ["deck.pdf"],
                },
                "Forward the email to bob@x.com",
            ),
            (
                "GMAIL_SEND_DRAFT",
                {
                    "to": ["bob@x.com"],
                    "cc": ["c@x.com"],
                    "bcc": ["b@x.com"],
                    "attachments": ["deck.pdf"],
                },
                "Send your saved draft to bob@x.com",
            ),
            (
                "OUTLOOK_SEND_EMAIL",
                {
                    "to": "bob@x.com",
                    "cc_emails": ["c@x.com"],
                    "bcc_emails": ["b@x.com"],
                    "attachment": {"name": "deck.pdf", "mimetype": "x", "s3key": "k"},
                },
                "Email bob@x.com",
            ),
            (
                "OUTLOOK_REPLY_EMAIL",
                {
                    "original_sender": ["bob@x.com"],
                    "cc_emails": ["c@x.com"],
                    "bcc_emails": ["b@x.com"],
                    "attachment": FILES,
                },
                "Reply to bob@x.com",
            ),
            (
                "OUTLOOK_FORWARD_MESSAGE",
                {
                    "to_recipients": ["bob@x.com"],
                    "cc": "c@x.com",
                    "bcc": "b@x.com",
                    "original_attachments": ["deck.pdf"],
                },
                "Forward the email to bob@x.com",
            ),
            (
                "OUTLOOK_SEND_DRAFT",
                {
                    "to": ["bob@x.com"],
                    "cc": ["c@x.com"],
                    "bcc": ["b@x.com"],
                    "attachments": ["deck.pdf"],
                },
                "Send your saved draft to bob@x.com",
            ),
        ],
    )
    def test_every_mail_send_names_who_gets_it_and_its_files(
        self, tool: str, args: dict[str, object], headline: str
    ) -> None:
        described = describe(tool, args)

        assert described.headline == headline
        assert described.details == [
            ApprovalDetail(label="Cc", value="c@x.com"),
            ApprovalDetail(label="Bcc", value="b@x.com"),
            ApprovalDetail(label="Attachments", value="deck.pdf"),
        ]

    @pytest.mark.parametrize("key", ["comment", "additional_text"])
    def test_the_words_a_reply_or_forward_adds_are_its_message(self, key: str) -> None:
        [detail] = describe("OUTLOOK_REPLY_EMAIL", {key: "Yes"}).details

        assert (detail.label, detail.value) == ("Message", quoted("Yes"))

    @pytest.mark.regression
    @pytest.mark.parametrize("key", ["bcc", "attachments", "extra_recipients"])
    def test_a_long_list_of_people_or_files_is_named_in_full_and_never_folded(
        self, key: str
    ) -> None:
        names = [f"{'p' * 90}{i}@x.com" for i in range(7)]

        [detail] = describe("GMAIL_SEND_EMAIL", {key: names}).details

        assert detail.value == ", ".join(names)
        assert detail.expandable is False

    @pytest.mark.parametrize(
        ("file", "shown"),
        [
            ("files/deck.pdf", "files/deck.pdf"),
            ("2026-11-17", "2026-11-17"),
            ({"workspace_path": "files/deck.pdf"}, "files/deck.pdf"),
            ({"workspace_path": "files/deck.pdf", "name": "deck.pdf"}, "deck.pdf"),
            ({"workspace_path": "pay.xlsx", "name": "deck.pdf"}, "deck.pdf (pay.xlsx)"),
            ({"url": "https://x.com/a", "name": "a.pdf"}, "a.pdf (https://x.com/a)"),
            (AttachmentReference(url="https://x.com/a.pdf"), "https://x.com/a.pdf"),
            ({"s3key": "k"}, "a file with no name"),
        ],
    )
    def test_a_file_is_named_and_a_renamed_one_says_where_it_comes_from(
        self, file: object, shown: str
    ) -> None:
        for given in (file, [file]):
            [detail] = describe("GMAIL_SEND_EMAIL", {"attachments": given}).details
            assert detail.value == shown


class TestTodo:
    def test_the_founders_todo_reads_as_due_tomorrow(self) -> None:
        described = describe("create_todo", TODO_BEFORE, "todos")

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

        assert describe("GOOGLECALENDAR_CUSTOM_CREATE_EVENT", args, "Google Calendar").headline == (
            f"Add {quoted('Standup')} to your calendar for Fri 3 pm"
        )

    def test_a_delete_shows_no_calendar_id(self) -> None:
        described = describe(
            "GOOGLECALENDAR_DELETE_EVENT", {"event_id": "abc", "calendar_id": "primary"}
        )

        assert described.headline == "Delete an event from your calendar"
        assert described.details == []

    def test_a_change_says_what_will_be_different(self) -> None:
        args: dict[str, object] = {
            "event_id": "e1",
            "calendar_id": "primary",
            "start_datetime": "2026-11-20T15:00:00",
            "attendees": ["ravi@a.example"],
            "send_updates": "none",
        }

        described = describe("GOOGLECALENDAR_CUSTOM_PATCH_EVENT", args, "Google Calendar")

        assert described.headline == "Change an event in your calendar"
        assert {d.label: d.value for d in described.details} == {
            "Starts": "Fri 3 pm",
            "Guests": "ravi@a.example",
            "Mail to guests": "none",
        }

    def test_a_change_to_everything_leaves_nothing_out(self) -> None:
        """A fact cut off the card is one the user approves without seeing it."""
        args: dict[str, object] = {
            "event_id": "e1",
            "summary": "Lunch",
            "start_datetime": "2026-09-25T15:00:00+05:30",
            "end_datetime": "2026-09-25T16:00:00+05:30",
            "location": "Cafe Luna",
            "attendees": ["ravi@a.example"],
            "send_updates": "all",
            "description": "New place",
        }

        described = describe("GOOGLECALENDAR_CUSTOM_PATCH_EVENT", args, "Google Calendar")

        assert described.headline == "Change an event in your calendar to “Lunch” at Cafe Luna"
        labels = [detail.label for detail in described.details]
        assert labels == ["Guests", "Starts", "Ends", "Mail to guests", "Notes"]

    def test_a_repeat_says_its_whole_rule(self) -> None:
        args: dict[str, object] = {
            "event_id": "e1",
            "frequency": "WEEKLY",
            "interval": 2,
            "by_day": ["TU", "TH"],
            "count": 10,
        }

        described = describe("GOOGLECALENDAR_CUSTOM_ADD_RECURRENCE", args, "Google Calendar")

        assert {d.label: d.value for d in described.details} == {
            "How often": "WEEKLY",
            "Every": "2",
            "Days": "TU, TH",
            "Times": "10",
        }


class TestDescribeAction:
    def test_a_curated_tool_is_named_by_what_it_does_whatever_its_arguments(self) -> None:
        assert describe_action("GMAIL_SEND_EMAIL", "Gmail") == "Send an email"

    @pytest.mark.parametrize(
        ("tool", "app", "named"),
        [
            ("LINEAR_CREATE_LINEAR_ISSUE", "Linear", "Create linear issue in Linear"),
            ("GOOGLECALENDAR_EVENTS_MOVE", "Google Calendar", "Events move in Google Calendar"),
            ("MICROSOFT_TEAMS_ARCHIVE_TEAM", "Microsoft Teams", "Archive team in Microsoft Teams"),
            ("GOOGLE_MAPS_GEOCODE", "google_maps", "Geocode in google_maps"),
            # The app is named once, and only its own name is dropped.
            ("SLACK_SLACK_SEND", "Slack", "Slack send in Slack"),
            ("TWITTER_CUSTOM_BATCH_FOLLOW", "X", "Twitter batch follow in X"),
        ],
    )
    def test_an_unmapped_tool_is_named_from_its_slug_and_app(
        self, tool: str, app: str, named: str
    ) -> None:
        assert describe_action(tool, app) == named


class TestFallback:
    def test_an_unmapped_tool_names_its_title_and_integration(self) -> None:
        described = describe(
            "LINEAR_CREATE_LINEAR_ISSUE", {"title": "Fix login", "priority": 2}, "Linear"
        )

        assert described.headline == f"Create linear issue {quoted('Fix login')} in Linear"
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

        assert described.headline == "Delete label in Gmail as work@acme.com"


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
    """Run 4 bug 20: the re-ask after "yes but make it high priority" must carry the change."""

    def test_the_re_ask_carries_the_change(self) -> None:
        described = describe("create_todo", TODO_AFTER, "todos", amended=TODO_BEFORE)

        assert described.changes == [ApprovalDetail(label="Priority", value="high")]

    def test_a_moved_date_is_named_in_words(self) -> None:
        moved = {**TODO_BEFORE, "due_date": "2026-11-20T00:00:00+05:30"}

        described = describe("create_todo", moved, "todos", amended=TODO_BEFORE)

        assert described.changes == [ApprovalDetail(label="Due date", value="Fri")]

    def test_a_first_ask_names_no_change(self) -> None:
        described = describe("create_todo", TODO_AFTER, "todos")

        assert described.changes == []

    def test_a_re_ask_that_changed_nothing_carries_no_change(self) -> None:
        described = describe("create_todo", TODO_BEFORE, "todos", amended=TODO_BEFORE)

        assert described.changes == []


class TestCuratedPhrases:
    def test_adding_an_mcp_server_names_the_server(self) -> None:
        described = describe(
            "connect_integration",
            {"integration_ids": ["Manufact"], "server_url": "https://mcp.manufact.com"},
        )

        assert described.headline == f"Connect {quoted('Manufact')}"
        assert [(d.label, d.value) for d in described.details] == [
            ("Server URL", "https://mcp.manufact.com")
        ]

    @pytest.mark.parametrize("key", ["markdown_text", "text"])
    def test_a_slack_message_shows_its_text_from_either_field(self, key: str) -> None:
        described = describe("SLACK_SEND_MESSAGE", {"channel": "C1", key: "ship it"})

        assert described.headline == "Send a Slack message"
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

        assert "Submit application" in described.headline
        assert "jobs.acme.test" in described.headline
        assert "city guessed as Pune" in every_word(described)

    def test_forms_waiting_on_one_site_are_told_apart_by_their_titles(self) -> None:
        args: dict[str, object] = {
            "step": 'Click "Send"',
            "site": "forms.acme.test",
            "browser": "Pottery workshop",
        }
        described = describe("browser_submit", args)

        step = quoted('Click "Send"')
        assert described.headline == f"Finish {step} for Pottery workshop on forms.acme.test"
        assert call_titles("browser_submit", args) == ("Pottery workshop",)
        assert call_titles("browser_submit", {**args, "browser": None}) == ('Click "Send"',)


def test_a_standing_permission_names_what_stops_being_asked() -> None:
    asked = describe(
        "grant_standing_permission",
        {"grant": "stop asking about drafts", "integration": "gmail", "scope": "app"},
    )

    assert asked.headline == "Stop asking before gmail"


_DRAFTED_ARGS: Final[dict[str, object]] = {
    "title": "Morning digest",
    "prompt": "Summarize my unread email",
    "trigger_config": {"type": "schedule", "cron_expression": "0 9 * * *"},
    "delivery": "now",
}


class TestDraftedWorkflow:
    def test_the_headline_names_the_workflow_it_creates(self) -> None:
        described = describe("create_drafted_workflow", _DRAFTED_ARGS)

        assert described.headline == f"Create the workflow {quoted('Morning digest')}"

    def test_its_trigger_is_read_from_inside_the_trigger_config(self) -> None:
        details = describe("create_drafted_workflow", _DRAFTED_ARGS).details

        assert ApprovalDetail(label="Schedule", value="0 9 * * *") in details
        assert ApprovalDetail(label="Trigger", value="schedule") in details


class TestCallTitles:
    def test_a_drafted_workflow_is_named_by_its_title(self) -> None:
        args = {"title": "Saturday run", "description": "Every Saturday at 7:00 AM"}
        assert call_titles("create_drafted_workflow", args) == ("Saturday run",)

    def test_every_event_of_a_calendar_call_names_it(self) -> None:
        args = {"events": [{"summary": "Dune 3"}, {"summary": "Doomsday"}]}
        assert call_titles("GOOGLECALENDAR_CUSTOM_CREATE_EVENT", args) == ("Dune 3", "Doomsday")

    def test_an_uncurated_tool_is_named_by_its_title_key(self) -> None:
        assert call_titles("LINEAR_CREATE_ISSUE", {"name": "Fix login", "team": "core"}) == (
            "Fix login",
        )

    def test_a_call_with_no_title_names_nothing(self) -> None:
        assert call_titles("GOOGLECALENDAR_DELETE_EVENT", {"event_id": "e1"}) == ()


class TestReadableArgs:
    def test_a_browser_step_s_details_leave_out_the_ids_only_gaia_uses(self) -> None:
        """The card's details listed a "Refusal id" and a "Session" the user cannot use."""
        args: dict[str, object] = {
            "refusal_id": "ncDaPVqqznAf",
            "why": "Order the pizza.",
            "kind": "pay",
            "step": 'Click "Submit order"',
            "site": "httpbin.org",
            "session": "fdc617de",
        }

        assert readable_args("browser_submit", args) == {
            "why": "Order the pizza.",
            "kind": "pay",
            "step": 'Click "Submit order"',
            "site": "httpbin.org",
        }

    @pytest.mark.parametrize("tool", ["GMAIL_SEND_EMAIL", "SOME_TOOL_NOBODY_CURATED"])
    def test_any_other_call_shows_every_argument(self, tool: str) -> None:
        args: dict[str, object] = {"session": "s1", "refusal_id": "r1", "to": "a@x.com"}

        assert readable_args(tool, args) == args


class TestSkillWrites:
    """The user approves what the skill says, so its card carries the skill's own text."""

    def test_a_new_skill_shows_what_it_does_who_follows_it_and_its_instructions(self) -> None:
        described = describe(
            "create_skill",
            {
                "name": "standup-format",
                "description": "Format standups",
                "instructions": "# Standup\nList blockers first.",
                "target": "slack_agent",
            },
            "skills",
        )

        assert described == ApprovalDescription(
            action="Save a new skill",
            headline=f"Save the skill {quoted('standup-format')} for later runs",
            details=[
                ApprovalDetail(label="What it does", value="Format standups"),
                ApprovalDetail(label="Used by", value="slack_agent"),
                ApprovalDetail(
                    label="Instructions",
                    value=quoted("# Standup\nList blockers first."),
                    expandable=True,
                ),
            ],
        )

    def test_a_learned_skill_shows_every_step_it_will_run(self) -> None:
        described = describe(
            "save_learned_skill",
            {
                "spec": {
                    "name": "triage-inbox",
                    "description": "Triage the inbox",
                    "target": "executor",
                    "when_to_use": "When asked to triage",
                    "integrations": ["gmail"],
                    "steps": [
                        {"goal": "Find mail", "tool": "gmail_search", "notes": "Unread only"},
                        {"goal": "Flag it", "tool": "create_todo", "notes": None},
                    ],
                }
            },
            "skills",
        )

        assert described == ApprovalDescription(
            action="Save a skill from this work",
            headline=f"Save the skill {quoted('triage-inbox')} for later runs",
            details=[
                ApprovalDetail(label="What it does", value="Triage the inbox"),
                ApprovalDetail(label="Used by", value="executor"),
                ApprovalDetail(label="When to use it", value="When asked to triage"),
                ApprovalDetail(label="Needs", value="gmail"),
                ApprovalDetail(label="Tools", value="gmail_search, create_todo"),
                ApprovalDetail(label="Steps", value=quoted("Find mail Flag it"), expandable=True),
                ApprovalDetail(label="Step notes", value=quoted("Unread only"), expandable=True),
            ],
        )

    def test_a_revised_skill_shows_its_new_instructions(self) -> None:
        described = describe(
            "update_skill",
            {
                "name": "triage-inbox",
                "instructions": "Skip newsletters.",
                "description": "Triage mail",
                "target": "executor",
            },
            "skills",
        )

        assert described == ApprovalDescription(
            action="Change a saved skill",
            headline=f"Change the skill {quoted('triage-inbox')}",
            details=[
                ApprovalDetail(label="What it does", value="Triage mail"),
                ApprovalDetail(label="Used by", value="executor"),
                ApprovalDetail(
                    label="New instructions", value=quoted("Skip newsletters."), expandable=True
                ),
            ],
        )

    def test_an_install_names_the_repository_and_folder(self) -> None:
        described = describe(
            "install_skill_from_github",
            {"repo_url": "anthropics/skills", "skill_path": "skills/pdf", "target": "executor"},
            "skills",
        )

        assert described == ApprovalDescription(
            action="Install a skill from GitHub",
            headline="Install a skill from anthropics/skills",
            details=[
                ApprovalDetail(label="Folder", value="skills/pdf"),
                ApprovalDetail(label="Used by", value="executor"),
            ],
        )


class TestCredentials:
    """A credential a call carries never reaches what a person reads or a log stores."""

    ARGS: Final[dict[str, object]] = {
        "task": "Sign in with hunter2-Horse",
        "secrets": {"pw": {"value": "hunter2-Horse", "site": "github.com"}},
    }

    def test_a_card_masks_a_password_the_task_repeats(self) -> None:
        described = describe("browser_open", self.ARGS)

        assert described.details == [
            ApprovalDetail(label="Task", value="Sign in with <secret>pw</secret>")
        ]

    def test_a_change_to_the_call_is_read_off_masked_arguments(self) -> None:
        before = {**self.ARGS, "task": "Open the page"}

        assert (
            "hunter2" not in describe("browser_open", self.ARGS, amended=before).model_dump_json()
        )
        assert (
            "hunter2" not in describe("browser_open", before, amended=self.ARGS).model_dump_json()
        )

    def test_the_readable_arguments_mask_the_secret_and_keep_its_site(self) -> None:
        assert readable_args("browser_open", self.ARGS) == {
            "task": "Sign in with <secret>pw</secret>",
            "secrets": {"pw": {"value": SECRET_MASK, "site": "github.com"}},
        }

    def test_a_field_map_that_holds_no_credential_is_shown_for_approval(self) -> None:
        args: dict[str, object] = {"fields": {"priority": {"value": "High"}}}

        assert readable_args("JIRA_EDIT_ISSUE", args) == args

    def test_a_field_map_never_reads_as_a_hidden_credential_on_the_card(self) -> None:
        args: dict[str, object] = {"fields": {"priority": {"value": "High"}}}

        assert describe("JIRA_EDIT_ISSUE", args).details == []

    def test_text_that_replaces_a_field_map_is_a_change_whatever_it_says(self) -> None:
        before: dict[str, object] = {"fields": {"priority": {"value": "Low"}}}

        described = describe("JIRA_EDIT_ISSUE", {"fields": SECRET_MASK}, amended=before)

        assert described.changes == [ApprovalDetail(label="Fields", value=SECRET_MASK)]
