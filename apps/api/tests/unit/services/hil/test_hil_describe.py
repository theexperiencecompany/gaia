"""Attacks on the plain-language description of a gated call (app/services/hil/describe.py)."""

from datetime import UTC, datetime

import pytest

from app.constants.hil_descriptions import (
    HIL_DESCRIPTION_MAX_DETAILS,
)
from app.models.hil_models import ApprovalDescription, ApprovalDetail
from app.services.hil.describe import call_titles, describe_action, describe_call, with_words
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
_ASKED: dict[str, object] = {
    "title": "run5 change-test",
    "due": "2026-11-17T00:00:00+05:30",
    "priority": None,
}


def tasks(*fields: dict[str, object]) -> dict[str, object]:
    return {"tasks": list(fields)}


TASK_BEFORE = tasks(_ASKED)
TASK_AFTER = tasks({**_ASKED, "priority": "high"})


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
    def test_a_forward_names_everybody_it_goes_to(self) -> None:
        """Regression: the card read a field the tool does not have, so it never said who gets it."""
        described = describe(
            "GMAIL_FORWARD_MESSAGE",
            {"message_id": "18f0", "recipients": ["bob@x.com", "jane@y.com"], "bcc": ["al@z.com"]},
            "Gmail",
        )
        assert described.headline == "Forward the email to bob@x.com, jane@y.com"
        assert [(each.label, each.value) for each in described.details] == [("Bcc", "al@z.com")]

    def test_a_send_reads_as_one_line_naming_the_recipients_and_subject(self) -> None:
        described = describe("GMAIL_SEND_EMAIL", EMAIL_ARGS, "Gmail")

        assert described.headline == f"Email bob@x.com, jane@y.com about {quoted('Q3 numbers')}"

    def test_only_the_body_is_a_detail_and_it_sits_behind_the_toggle(self) -> None:
        assert describe("GMAIL_SEND_EMAIL", EMAIL_ARGS, "Gmail").details == [
            ApprovalDetail(
                label="Message",
                value=quoted("Hi both, attaching the Q3 numbers before Friday's review."),
                expandable=True,
                written="Hi both, attaching the Q3 numbers before Friday's review.",
            )
        ]

    def test_who_it_goes_to_and_what_about_are_said_apart_for_a_card(self) -> None:
        said = describe("GMAIL_SEND_EMAIL", {**EMAIL_ARGS, "subject": "Q3 numbers"}, "Gmail")
        assert said.to is not None and "@" in said.to
        assert said.about == "Q3 numbers"
        bare = describe("GMAIL_SEND_EMAIL", {"body": "Hi"}, "Gmail")
        assert (bare.to, bare.about) == (None, None)

    def test_a_body_that_looks_like_a_date_is_shown_as_written(self) -> None:
        [detail] = describe("GMAIL_SEND_EMAIL", {"body": "2026-11-17"}, "Gmail").details

        assert detail.value == quoted("2026-11-17")

    def test_long_content_is_kept_whole_so_every_surface_shows_what_is_approved(self) -> None:
        details = describe("GMAIL_SEND_EMAIL", {"body": "word " * 100}, "Gmail").details

        assert details[0] == ApprovalDetail(
            label=details[0].label,
            value=quoted(("word " * 100).strip()),
            expandable=True,
            written=details[0].written,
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


class TestTask:
    def test_the_founders_task_reads_as_due_tomorrow(self) -> None:
        described = describe("create_tasks", TASK_BEFORE, "tasks")

        assert described.headline == f"Add {quoted('run5 change-test')} to your tasks for tomorrow"
        assert described.details == []

    def test_no_raw_timestamp_timezone_or_category_name_reaches_the_user(self) -> None:
        words = every_word(describe("create_tasks", TASK_AFTER, "tasks"))

        for raw in ("2026", "T00:00", "+05:30", "in tasks", "wants to"):
            assert raw not in words

    def test_a_fact_the_sentence_does_not_say_is_a_detail(self) -> None:
        assert describe("create_tasks", TASK_AFTER, "tasks").details == [
            ApprovalDetail(label="Priority", value="high")
        ]

    @pytest.mark.parametrize(("who", "said"), [("user", "You"), ("gaia", "GAIA")])
    def test_who_does_a_task_is_named_as_the_user_would(self, who: str, said: str) -> None:
        described = describe("create_tasks", tasks({"title": "Buy milk", "who": who}))
        assert described.details == [ApprovalDetail(label="Who does it", value=said)]

    def test_a_task_with_no_due_date_drops_the_when(self) -> None:
        assert headline_of("create_tasks", tasks({"title": "Pay rent"})) == (
            f"Add {quoted('Pay rent')} to your tasks"
        )

    def test_every_task_of_a_call_is_named(self) -> None:
        asked = tasks({"title": "Call Ana"}, {"title": "Call Bo"})
        assert headline_of("create_tasks", asked) == (
            f"Add {quoted('Call Ana')}, {quoted('Call Bo')} to your tasks"
        )
        assert call_titles("create_tasks", asked) == ("Call Ana", "Call Bo")

    def test_a_date_only_some_tasks_have_is_not_said_of_them_all(self) -> None:
        asked = tasks({"title": "Call Ana", "due": "2026-11-20"}, {"title": "Call Bo"})
        described = describe("create_tasks", asked)

        assert described.headline == f"Add {quoted('Call Ana')}, {quoted('Call Bo')} to your tasks"
        assert described.details == [ApprovalDetail(label="Due", value="Fri")]

    def test_their_own_words_replace_the_one_text_a_call_holds(self) -> None:
        asked = tasks({"title": "a"}, {"title": "b", "details": "old"})
        assert with_words("create_tasks", asked, "new") == tasks(
            {"title": "a"}, {"title": "b", "details": "new"}
        )
        assert with_words("GMAIL_REPLY_TO_THREAD", {"body": "old"}, "new") == {"body": "new"}

    def test_their_words_have_no_one_place_when_a_call_holds_two_texts(self) -> None:
        two = tasks({"title": "a", "details": "x"}, {"title": "b", "details": "y"})
        assert with_words("create_tasks", two, "new") is None
        assert with_words("create_tasks", tasks({"title": "a"}), "new") is None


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
        described = describe("create_tasks", TASK_AFTER, "tasks", amended=TASK_BEFORE)

        assert described.changes == [ApprovalDetail(label="Priority", value="high")]

    def test_a_moved_date_is_named_in_words(self) -> None:
        moved = tasks({**_ASKED, "due": "2026-11-20T00:00:00+05:30"})

        described = describe("create_tasks", moved, "tasks", amended=TASK_BEFORE)

        assert described.changes == [ApprovalDetail(label="Due", value="Fri")]

    def test_a_first_ask_names_no_change(self) -> None:
        described = describe("create_tasks", TASK_AFTER, "tasks")

        assert described.changes == []

    def test_a_re_ask_that_changed_nothing_carries_no_change(self) -> None:
        described = describe("create_tasks", TASK_BEFORE, "tasks", amended=TASK_BEFORE)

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


def test_a_standing_permission_names_what_stops_being_asked() -> None:
    asked = describe(
        "grant_standing_permission",
        {"grant": "stop asking about drafts", "integration": "gmail", "scope": "app"},
    )

    assert asked.headline == "Stop asking before gmail"


class TestCallTitles:
    def test_a_task_is_named_by_its_title(self) -> None:
        args = tasks({"title": "Saturday run", "details": "Every Saturday at 7:00 AM"})
        assert call_titles("create_tasks", args) == ("Saturday run",)

    def test_every_event_of_a_calendar_call_names_it(self) -> None:
        args = {"events": [{"summary": "Dune 3"}, {"summary": "Doomsday"}]}
        assert call_titles("GOOGLECALENDAR_CUSTOM_CREATE_EVENT", args) == ("Dune 3", "Doomsday")

    def test_an_uncurated_tool_is_named_by_its_title_key(self) -> None:
        assert call_titles("LINEAR_CREATE_ISSUE", {"name": "Fix login", "team": "core"}) == (
            "Fix login",
        )

    def test_a_call_with_no_title_names_nothing(self) -> None:
        assert call_titles("GOOGLECALENDAR_DELETE_EVENT", {"event_id": "e1"}) == ()


@pytest.mark.parametrize(
    ("channel", "headline", "to"),
    [
        ("#team", "Send a Slack message to #team", "#team"),
        ("Jo Lindqvist", "Send a Slack message to Jo Lindqvist", "Jo Lindqvist"),
        ("C08ABCDEF12", "Send a Slack message", None),
    ],
)
def test_a_slack_message_names_who_gets_it_unless_slack_only_numbers_them(
    channel: str, headline: str, to: str | None
) -> None:
    said = describe("SLACK_SEND_MESSAGE", {"channel": channel, "text": "Hi"}, "Slack")
    assert (said.headline, said.to) == (headline, to)
    assert (channel in {detail.value for detail in said.details}) == (to is None)
